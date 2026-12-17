"""Preview proxies (openkatana/proxies.py): smaller JPEG copies of large clips for Studio's preview."""
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.request
from functools import partial
from pathlib import Path

import numpy as np
from PIL import Image

W, H, N = 1280, 720, 3


def _chrome():
    try:
        from openkatana.render import chrome_path
        return bool(chrome_path())
    except Exception:
        return False


class ProxyTests(unittest.TestCase):
    def setUp(self):
        from openkatana import projects
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'p'; projects.create(self.root, 'proxies')
        (self.root / 'plates').mkdir()
        y, x = np.mgrid[0:H, 0:W]
        for i in range(N):
            a = np.stack([(x * 255 // W), (y * 255 // H), np.full_like(x, 60 * i)], -1).astype(np.uint8)
            Image.fromarray(a).save(self.root / 'plates' / f'{i:05d}.png')
        self.timeline = {'canvas': {'w': 640, 'h': 360, 'fps': 30, 'frames': N},
                         'clips': {'A': {'frames_dir': 'plates', 'n': N, 'fps': 30, 'w': W, 'h': H},
                                   'small': {'frames_dir': 'plates', 'n': N, 'fps': 30, 'w': 400, 'h': 225}},
                         'shots': [{'f0': 0, 'f1': N, 'clip': 'A'}]}

    def test_proxies_are_small_keyed_to_their_frames_and_never_touch_renders(self):
        from openkatana.proxies import apply, folder
        clip = self.timeline['clips']['A']
        out, missing = apply(self.timeline, self.root)
        self.assertEqual((missing, out['clips']['A']['frames_dir']), (['A'], 'plates'), 'nothing is made unless asked')
        out, missing = apply(self.timeline, self.root, build=True)
        self.assertEqual(missing, [])
        a = out['clips']['A']
        self.assertTrue(a['frames_dir'].startswith('.openkatana/proxies/')); self.assertEqual(a['pattern'], '%05d.jpg')
        self.assertEqual((a['w'], a['h']), (W, H), 'the clip keeps its size; the engine scales the picture')
        self.assertEqual(out['clips']['small']['frames_dir'], 'plates', 'a small clip needs no proxy')
        with Image.open(self.root / a['frames_dir'] / '00000.jpg') as im:
            self.assertEqual(im.size, (540, 304))
        self.assertEqual(self.timeline['clips']['A']['frames_dir'], 'plates', 'the timeline itself is unchanged')
        before = folder(self.root, clip)
        os.utime(self.root / 'plates' / '00001.png', ns=(1, 1))
        self.assertNotEqual(folder(self.root, clip), before, 'a changed frame gets a new proxy')

    def test_one_process_makes_a_proxy_while_others_wait(self):
        """Studio and other processes share proxies: the frames are made once and appear complete or not at all."""
        import time
        from unittest import mock
        from openkatana.proxies import make
        clip = self.timeline['clips']['A']; original = Image.Image.save; saves = []
        def slow(image, path, *a, **k):
            saves.append(Path(path)); time.sleep(.05); return original(image, path, *a, **k)
        results, errors = [], []
        def run():
            try: results.append(make(self.root, clip))
            except Exception as e: errors.append(e)
        with mock.patch.object(Image.Image, 'save', autospec=True, side_effect=slow):
            threads = [threading.Thread(target=run) for _ in range(3)]
            for t in threads: t.start()
            for t in threads: t.join(20)
        self.assertEqual(errors, []); self.assertEqual(len(set(results)), 1)
        self.assertEqual(len(saves), N, 'each proxy frame is written once')
        self.assertTrue(all('.part-' in p.parent.name for p in saves), 'frames are written to a temporary folder')
        self.assertEqual(sorted(p.name for p in results[0].iterdir()), [f'{i:05d}.jpg' for i in range(N)] + ['done.json'])
        self.assertEqual([p.name for p in results[0].parent.iterdir()], [results[0].name], 'no temporary folder is left')

    @unittest.skipUnless(_chrome(), 'needs Chromium')
    def test_studio_previews_from_proxies_close_to_the_full_frames(self):
        from openkatana import projects
        from openkatana.http_runtime import LocalHTTPServer
        from openkatana.preview import timeline_frames
        from openkatana.studio import Studio
        projects.save(self.root, self.timeline, None)
        server = LocalHTTPServer(('127.0.0.1', 0), partial(Studio, project=self.root.resolve())); server.mutation_lock = threading.Lock()
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(5)))
        def post(route, body):
            request = urllib.request.Request(f'http://127.0.0.1:{server.server_port}{route}', json.dumps(body).encode(),
                                             {'Content-Type': 'application/json'})
            with urllib.request.urlopen(request, timeout=60) as r:
                return json.loads(r.read())
        first = post('/api/normalize', {'timeline': self.timeline, 'proxies': True})
        self.assertEqual(first['proxies_missing'], ['A'])
        self.assertEqual(post('/api/proxies', {'timeline': self.timeline}), {'clips': 1, 'missing': []})
        drawn = post('/api/normalize', {'timeline': self.timeline, 'proxies': True})['timeline']
        self.assertTrue(drawn['clips']['A']['frames_dir'].startswith('.openkatana/proxies/'))
        self.assertEqual(post('/api/normalize', {'timeline': self.timeline})['timeline']['clips']['A']['frames_dir'], 'plates')
        full = timeline_frames(self.timeline, self.root, self.root / 'full', [2])['preview_images'][0]
        proxy = timeline_frames(drawn, self.root, self.root / 'proxy', [2])['preview_images'][0]
        a, b = (np.asarray(Image.open(p).convert('RGB')).astype(float) for p in (full, proxy))
        psnr = 10 * np.log10(255 ** 2 / np.mean((a - b) ** 2))
        self.assertGreater(psnr, 35, f'proxy preview PSNR {psnr:.1f} dB')


if __name__ == '__main__':
    unittest.main()
