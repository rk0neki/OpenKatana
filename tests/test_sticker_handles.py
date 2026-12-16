"""What Studio's sticker handles and diagnostic overlays rely on in the engine: freezing a sticker event as drawn
(slots, ids, sizes, angles) changes no pixel, moving one frozen sticker leaves the others alone, and
OpenKatana.diagnostics reports object-track boxes and the matte. Studio's own pointer handling is exercised by
scripts/test_studio_live.py."""
import base64
import io
import json
import tempfile
import threading
import unittest
from functools import partial
from pathlib import Path

import numpy as np
from PIL import Image

from openkatana.contracts import ContractError, validate
from tests.test_tracking import _chrome

W, H, N = 320, 180, 30


class StickerHandleCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for d in ('plates', 'mask', 'st', 'tracks'):
            (self.root / d).mkdir()
        for f in range(N):
            Image.new('RGB', (W, H), (60, 60, 60)).save(self.root / 'plates' / f'{f:05d}.png')
            m = Image.new('RGBA', (W, H), (0, 0, 0, 0)); m.paste((255, 255, 255, 255), (100, 40, 180, 140)); m.save(self.root / 'mask' / f'{f:05d}.png')
        for i, colour in enumerate([(255, 0, 0), (0, 255, 0), (0, 0, 255)]):
            Image.new('RGBA', (24, 24), colour + (255,)).save(self.root / 'st' / f's{i}.png')
        (self.root / 'tracks' / 'box.json').write_text(json.dumps(
            [{'f': f, 'box': [40 + 4 * f, 60, 40, 30], 'score': 1, 'src': 'track'} for f in range(N)]))

    def edit(self, *events):
        return {'canvas': {'w': W, 'h': H, 'fps': 30, 'frames': N},
                'clips': {'A': {'frames_dir': 'plates', 'n': N, 'fps': 30, 'w': W, 'h': H, 'mask_dir': 'mask',
                                'tracks': {'box': 'tracks/box.json'}}},
                'shots': [{'f0': 0, 'f1': N, 'clip': 'A', 'cam': {'z': 1.2}}],
                'assets': {'stickers': ['st/s0.png', 'st/s1.png', 'st/s2.png']}, 'stickers': list(events)}


class ValidationTests(StickerHandleCase):
    def test_sizes_and_angles_are_one_per_sticker(self):
        event = {'f0': 0, 'f1': N, 'n': 2, 'sizes': [20, 30], 'angles': [0, -1.5]}
        validate(self.edit(event), self.root)
        for change, error in (({'sizes': [20]}, 'at least n'), ({'angles': [0, 4]}, 'angles'), ({'sizes': [2, 30]}, 'sizes')):
            with self.subTest(change), self.assertRaisesRegex(ContractError, error):
                validate(self.edit({**event, **change}), self.root)


@unittest.skipUnless(_chrome(), 'needs Chrome')
class EngineTests(StickerHandleCase):
    def setUp(self):
        super().setUp()
        from openkatana.http_runtime import LocalHTTPServer
        from openkatana.render import Handler, chrome_path, guard_page, open_engine, playwright
        server = LocalHTTPServer(('127.0.0.1', 0), partial(Handler, project=self.root))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close()))
        manager = playwright()(); pw = manager.__enter__(); self.addCleanup(manager.__exit__, None, None, None)
        browser = pw.chromium.launch(executable_path=chrome_path(), headless=True, args=['--disable-gpu']); self.addCleanup(browser.close)
        self.page = browser.new_page(); guard_page(self.page, server.server_port); open_engine(self.page, server.server_port)

    def frame(self, edit, f=15):
        self.page.evaluate('(e) => OpenKatana.boot(e)', validate(edit, self.root))
        r = self.page.evaluate('(f) => OpenKatana.render(f)', f)
        layout = self.page.evaluate('(f) => OpenKatanaStickers.layout(f, 30)', f)
        return np.asarray(Image.open(io.BytesIO(base64.b64decode(r['png']))).convert('RGB')).astype(int), layout

    def test_freezing_an_event_changes_no_pixel_and_a_move_changes_only_that_sticker(self):
        event = {'f0': 0, 'f1': N, 'n': 3, 'seed': 4}   # random places, picks, sizes and turns
        before, layout = self.frame(self.edit(event))
        frozen = self.page.evaluate('() => OpenKatanaStickers.freeze(0)')
        self.assertEqual(sorted(frozen), ['angles', 'ids', 'sizes', 'slots']); self.assertEqual(len(frozen['slots']), 3)
        same, layout2 = self.frame(self.edit({**event, **frozen}))
        self.assertTrue(np.array_equal(before, same), 'the frozen event draws exactly what the random one drew')
        self.assertEqual([(p['x'], p['y'], p['rot']) for p in layout], [(p['x'], p['y'], p['rot']) for p in layout2])
        moved = {**event, **frozen, 'slots': [[.5, .5]] + frozen['slots'][1:]}
        after, layout3 = self.frame(self.edit(moved))
        self.assertAlmostEqual(layout3[0]['x'], W / 2); self.assertAlmostEqual(layout3[0]['y'], H / 2)
        changed = np.argwhere((before != after).any(-1))
        reach = lambda p: max(p['w'], p['h']) * .75 + 4   # the turned sticker plus its offset shadow
        for y, x in changed:   # every changed pixel belongs to sticker 0, where it was or where it went
            self.assertTrue(any(abs(x - p['x']) <= reach(p) and abs(y - p['y']) <= reach(p) for p in (layout[0], layout3[0])), (x, y))
        self.assertGreater(len(changed), 100)
        for p in layout[1:]:   # the siblings are untouched
            x, y = round(p['x']), round(p['y'])
            if not any(abs(x - q['x']) <= reach(q) and abs(y - q['y']) <= reach(q) for q in (layout[0], layout3[0])):
                self.assertTrue(np.array_equal(before[y - 5:y + 5, x - 5:x + 5], after[y - 5:y + 5, x - 5:x + 5]))

    def test_a_pinned_event_freezes_to_box_offsets(self):
        event = {'f0': 0, 'f1': N, 'n': 2, 'track': 'box', 'size': [16, 22]}
        before, layout = self.frame(self.edit(event))
        frozen = self.page.evaluate('() => OpenKatanaStickers.freeze(0)')
        self.assertEqual([[round(v, 6) for v in s] for s in frozen['slots']], [[0, -.6], [0, .6]])   # the ring of two
        same, _ = self.frame(self.edit({**event, **frozen}))
        self.assertTrue(np.array_equal(before, same))

    def test_diagnostics_report_track_boxes_and_the_matte(self):
        self.page.evaluate('(e) => OpenKatana.boot(e)', validate(self.edit(), self.root))
        d = self.page.evaluate('''async (f) => { const d = await OpenKatana.diagnostics(f); let n = 0;
            if (d.matte) { const a = d.matte.getContext('2d').getImageData(0, 0, d.matte.width, d.matte.height).data;
              for (let i = 3; i < a.length; i += 4) n += a[i] > 128; }
            return {tracks: d.tracks, face: d.face, matte: d.matte ? n : null}; }''', 10)
        [box] = d['tracks']
        self.assertEqual(box['name'], 'box'); self.assertFalse(box['lost']); self.assertIsNone(d['face'])
        # z 1.2 about the centre: the box (centre 100, 75 at frame 10; 40 x 30) scales by 1.2 around (160, 90)
        self.assertAlmostEqual(box['x'], 160 + 1.2 * (100 - 160), delta=.6); self.assertAlmostEqual(box['y'], 90 + 1.2 * (75 - 90), delta=.6)
        self.assertAlmostEqual(box['w'], 48, delta=.1); self.assertAlmostEqual(box['h'], 36, delta=.1)
        self.assertAlmostEqual(d['matte'], 80 * 100 * 1.44, delta=80 * 100 * 1.44 * .05)   # the 80 x 100 matte, scaled 1.2


if __name__ == '__main__':
    unittest.main()
