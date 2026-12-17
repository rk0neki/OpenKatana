"""Overlay tracks as compositing layers: transforms, feathered Bezier masks, track mattes, masked adjustment layers,
nested timelines (comps) and the keyframed camera (cam.keys)."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from openkatana.contracts import ContractError, validate

W, H = 96, 64
BLUE, RED, GREEN = (30, 60, 200), (220, 30, 30), (40, 200, 60)


def _chrome():
    try:
        from openkatana.render import chrome_path
        return bool(chrome_path()) and bool(shutil.which('ffmpeg'))
    except Exception:
        return False


class CompositingCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root = Path(self.tmp.name)
        self.still('blue', np.full((H, W, 3), BLUE, np.uint8))
        self.still('red', np.full((H, W, 3), RED, np.uint8))
        half = np.zeros((H, W, 3), np.uint8); half[:, :W // 2] = 255
        self.still('half', half)
        self.clips = {k: {'frames_dir': k, 'n': 1, 'fps': 30, 'w': W, 'h': H} for k in ('blue', 'red', 'half')}

    def still(self, name, a):
        (self.root / name).mkdir(exist_ok=True)
        Image.fromarray(a).save(self.root / name / '00000.png')

    def edit(self, overlays=(), frames=1, cam=None, base='blue'):
        shot = {'f0': 0, 'f1': frames, 'clip': base, 'speed': 0}
        if cam:
            shot['cam'] = cam
        return {'canvas': {'w': W, 'h': H, 'fps': 30, 'frames': frames}, 'clips': json.loads(json.dumps(self.clips)),
                'shots': [shot], 'overlays': list(overlays)}

    def layer(self, **kw):
        return {'type': 'clip', 'clip': 'red', 'f0': 0, 'f1': kw.pop('f1', 1), 'blend': 'normal', **kw}

    def render(self, edit, name='o'):
        from openkatana.render import render
        (self.root / f'{name}.json').write_text(json.dumps(edit))
        shutil.rmtree(self.root / name, ignore_errors=True)
        receipt = render(self.root / f'{name}.json', self.root / name)
        return [np.asarray(Image.open(self.root / name / 'frames' / f'{i:05d}.png').convert('RGB')).astype(int)
                for i in range(edit['canvas']['frames'])], receipt

    def near(self, px, colour, tol=6):
        self.assertLessEqual(np.abs(np.asarray(px) - colour).max(), tol, f'{px} is not {colour}')


class ValidationTests(CompositingCase):
    def test_good_and_bad_fields(self):
        good = [self.layer(transform={'pos': [[0, [.2, .3]], [1, [.8, .3], 'ease']], 'scale': .5, 'rot': [[0, 0], [1, 90]], 'anchor': [0, 0]}),
                self.layer(mask={'shape': 'ellipse', 'box': [.1, .1, .9, .9], 'feather': [[0, 0], [1, 20]], 'invert': True}),
                self.layer(mask={'shape': 'path', 'path': [[0, [[.1, .1], [.9, .1, .8, 0, 1, .2], [.5, .9]]], [1, [[.2, .1], [.9, .2, .8, 0, 1, .2], [.5, .8]]]]}),
                self.layer(matte={'clip': 'half', 'mode': 'luma_inverted', 'fit': 'stretch'}),
                {'type': 'adjust', 'f0': 0, 'f1': 1, 'look': {'type': 'studio', 'grade': {'sat': 0}}, 'mask': {'shape': 'rect', 'box': [0, 0, .5, 1]}}]
        validate(self.edit(good))
        validate(self.edit(cam={'keys': {'x': [[0, 0], [1, .2, 'outback']], 'z': 1.2, 'roll_deg': [[0, 0], [.5, 5]]}}))
        bad = [(self.layer(transform={'pos': [.5]}), '2 numbers'),
               (self.layer(transform={'skew': 1}), 'skew'),
               (self.layer(transform={'scale': [[1, 1], [0, 2]]}), 'must increase'),
               (self.layer(transform={'rot': [[0, 0, 'wobbly'], [1, 2]]}), 'cubic-bezier'),
               (self.layer(mask={'shape': 'star'}), 'shape'),
               (self.layer(mask={'shape': 'rect', 'box': [.5, 0, .2, 1]}), 'greater than'),
               (self.layer(mask={'shape': 'rect', 'path': [[0, 0], [1, 0], [1, 1]]}), 'takes box'),
               (self.layer(mask={'shape': 'path', 'path': [[0, 0], [1, 1]]}), '3..256 points'),
               (self.layer(mask={'shape': 'path', 'path': [[0, [[0, 0], [1, 0], [1, 1]]], [1, [[0, 0], [1, 0], [1, 1], [0, 1]]]]}), 'same number'),
               (self.layer(matte={'clip': 'nope'}), 'clip id'),
               (self.layer(matte={'clip': 'half', 'mode': 'luminance'}), 'mode'),
               ({'type': 'adjust', 'f0': 0, 'f1': 1, 'look': {'type': 'studio', 'grade': {'sat': 0}}, 'transform': {'scale': 2}}, 'transform')]
        for layer, error in bad:
            with self.subTest(error), self.assertRaisesRegex(ContractError, error):
                validate(self.edit([layer]))
        for cam, error in (({'keys': {}}, 'at least one'), ({'keys': {'pan': 1}}, 'pan'), ({'keys': {'z': 0}}, 'z')):
            with self.subTest(cam), self.assertRaisesRegex(ContractError, error):
                validate(self.edit(cam=cam))

    def test_comps_are_checked_and_never_contain_themselves(self):
        (self.root / 'comps').mkdir()
        inner = self.edit()
        (self.root / 'comps' / 'a.json').write_text(json.dumps(inner))
        comp = {'type': 'comp', 'timeline': 'comps/a.json', 'f0': 0, 'f1': 1}
        validate(self.edit([comp]), self.root)
        for src, error in (('../a.json', 'inside the project'), ('comps/none.json', 'not in the project')):
            with self.subTest(src), self.assertRaisesRegex(ContractError, error):
                validate(self.edit([{**comp, 'timeline': src}]), self.root)
        (self.root / 'comps' / 'a.json').write_text(json.dumps(self.edit([{**comp, 'timeline': 'comps/b.json'}])))
        (self.root / 'comps' / 'b.json').write_text(json.dumps(self.edit([comp])))
        with self.assertRaisesRegex(ContractError, 'contains itself'):
            validate(self.edit([comp]), self.root)
        (self.root / 'comps' / 'b.json').write_text(json.dumps({'canvas': {}}))
        with self.assertRaisesRegex(ContractError, r'comps/b\.json'):
            validate(self.edit([comp]), self.root)

    def test_a_comp_needed_by_two_callers_at_once_is_rendered_once(self):
        """Studio previews, the CLI and job workers share the comp cache: one renders a stale comp, the others wait
        for it and use its frames instead of deleting the folder under it."""
        import threading
        import time
        from unittest import mock
        from openkatana.precomp import attach
        (self.root / 'comps').mkdir()
        (self.root / 'comps' / 'a.json').write_text(json.dumps(self.edit()))
        calls = []
        def fake(timeline, out, **_):
            calls.append(out); time.sleep(.3)
            (out / 'frames').mkdir(parents=True); (out / 'input-manifest.json').write_text(json.dumps({'timeline.json': ''}))
        edit = validate(self.edit([{'type': 'comp', 'timeline': 'comps/a.json', 'f0': 0, 'f1': 1}]), self.root)
        results, errors = [], []
        def run():
            try: results.append(attach(json.loads(json.dumps(edit)), self.root)[0])
            except Exception as e: errors.append(e)
        with mock.patch('openkatana.render.render', side_effect=fake):
            threads = [threading.Thread(target=run) for _ in range(3)]
            for t in threads: t.start()
            for t in threads: t.join(20)
        self.assertEqual(errors, []); self.assertEqual(len(calls), 1)
        self.assertEqual(len({json.dumps(r, sort_keys=True) for r in results}), 1)

    def test_a_stale_comp_is_rebuilt_beside_the_frames_a_reader_may_still_play(self):
        """A process that found the comp fresh before its inputs changed may still be playing its frames: the rebuild
        writes to a staging folder and swaps it in, so the old frames stay until the new ones are complete."""
        from unittest import mock
        from openkatana.precomp import attach
        (self.root / 'comps').mkdir()
        (self.root / 'comps' / 'a.json').write_text(json.dumps(self.edit()))
        seen = []
        def fake(timeline, out, **_):
            frames = self.root / '.openkatana' / 'cache' / 'comps'
            seen.append(sorted(p.name for p in frames.glob('*/render/frames/00000.png')))
            (out / 'frames').mkdir(parents=True); (out / 'frames' / '00000.png').write_bytes(b'frame of ' + out.parent.name.encode())
            (out / 'input-manifest.json').write_text(json.dumps({'timeline.json': ''}))
        edit = validate(self.edit([{'type': 'comp', 'timeline': 'comps/a.json', 'f0': 0, 'f1': 1}]), self.root)
        with mock.patch('openkatana.render.render', side_effect=fake):
            first = attach(json.loads(json.dumps(edit)), self.root, implementation='one')[0]
            frames = self.root / next(c['frames_dir'] for k, c in first['clips'].items() if k.startswith('comp-'))
            attach(json.loads(json.dumps(edit)), self.root, implementation='two')   # stale: rebuilt
        self.assertEqual(seen[1], ['00000.png'], 'the old frames were removed before the new ones were ready')
        key = frames.parents[1].name
        self.assertTrue((frames / '00000.png').read_bytes().startswith(f'frame of {key}.part-'.encode()))   # the new build
        self.assertEqual([p.name for p in frames.parents[2].iterdir()], [key])   # no staging or old folder left


@unittest.skipUnless(_chrome(), 'needs Chromium and FFmpeg')
class RenderTests(CompositingCase):
    def test_transform_places_a_picture_in_picture(self):
        [f], _ = self.render(self.edit([self.layer(transform={'pos': [.25, .25], 'scale': .5})]))
        self.near(f[16, 24], RED); self.near(f[48, 72], BLUE); self.near(f[16, 72], BLUE)
        [g], _ = self.render(self.edit([self.layer(transform={'pos': [0, 0], 'scale': .5, 'anchor': [0, 0]})]))
        self.near(g[8, 8], RED); self.near(g[40, 60], BLUE)
        frames, _ = self.render(self.edit([self.layer(f1=3, transform={'pos': [[0, [.25, .5]], [2, [.75, .5]]], 'scale': .5})], frames=3))
        self.near(frames[0][32, 20], RED); self.near(frames[0][32, 76], BLUE)
        self.near(frames[2][32, 20], BLUE); self.near(frames[2][32, 76], RED)

    def test_masks(self):
        [f], _ = self.render(self.edit([self.layer(mask={'shape': 'rect', 'box': [0, 0, .5, 1]})]))
        self.near(f[32, 10], RED); self.near(f[32, 86], BLUE)
        [f], _ = self.render(self.edit([self.layer(mask={'shape': 'rect', 'box': [0, 0, .5, 1], 'invert': True})]))
        self.near(f[32, 10], BLUE); self.near(f[32, 86], RED)
        [f], _ = self.render(self.edit([self.layer(mask={'shape': 'ellipse', 'box': [0, 0, 1, 1]})]))
        self.near(f[32, 48], RED); self.near(f[1, 1], BLUE)
        # a Bezier path: the curve between the two top points bulges down to about y = .75 in the middle
        tri = [[.1, .1, .1, .1, .3, .9], [.9, .1, .7, .9, .9, .1], [.5, .02]]
        [f], _ = self.render(self.edit([self.layer(mask={'shape': 'path', 'path': tri})]))
        self.near(f[round(.5 * H), 48], RED); self.near(f[round(.9 * H), 48], BLUE)
        # a box past the frame edges has its only edge at x = .5, so only that edge is soft
        [f], _ = self.render(self.edit([self.layer(mask={'shape': 'rect', 'box': [-.5, -.5, .5, 1.5], 'feather': 16})]))
        row = f[32, :, 0]
        self.near(f[32, 4], RED, 10); self.near(f[32, 92], BLUE, 10)
        self.assertTrue(all(row[i] >= row[i + 1] - 1 for i in range(W - 1)), 'a soft edge falls off steadily')
        self.assertTrue(60 < row[48] < 190, f'the edge is half and half: {row[44:53]}')
        frames, _ = self.render(self.edit([self.layer(f1=3, mask={'shape': 'rect', 'box': [[0, [0, 0, .25, 1]], [2, [0, 0, .75, 1]]]})], frames=3))
        self.near(frames[0][32, 36], BLUE); self.near(frames[2][32, 36], RED)

    def test_track_mattes_and_masked_adjustment_layers(self):
        [f], _ = self.render(self.edit([self.layer(matte={'clip': 'half', 'mode': 'luma'})]))
        self.near(f[32, 10], RED); self.near(f[32, 86], BLUE)
        [f], _ = self.render(self.edit([self.layer(matte={'clip': 'half', 'mode': 'luma_inverted'})]))
        self.near(f[32, 10], BLUE); self.near(f[32, 86], RED)
        [f], _ = self.render(self.edit([self.layer(matte={'clip': 'half', 'mode': 'alpha'})]))   # opaque: all of it
        self.near(f[32, 86], RED)
        mono = {'type': 'adjust', 'f0': 0, 'f1': 1, 'look': {'type': 'studio', 'grade': {'sat': 0}}, 'mask': {'shape': 'rect', 'box': [.5, 0, 1, 1]}}
        [f], _ = self.render(self.edit([mono]))
        self.near(f[32, 10], BLUE)
        self.assertLessEqual(np.ptp(f[32, 86]), 3, 'grey where the mask is')
        [g], _ = self.render(self.edit([{**mono, 'amt': .5}]))
        self.assertTrue(np.ptp(f[32, 86]) < np.ptp(g[32, 86]) < np.ptp(np.array(BLUE)), 'half the look at amt 0.5')

    def test_a_comp_renders_once_and_plays_as_a_layer(self):
        (self.root / 'comps').mkdir(); self.still('green', np.full((32, 48, 3), GREEN, np.uint8))
        inner = {'canvas': {'w': 48, 'h': 32, 'fps': 30, 'frames': 2}, 'clips': {'g': {'frames_dir': 'green', 'n': 1, 'fps': 30, 'w': 48, 'h': 32}},
                 'shots': [{'f0': 0, 'f1': 2, 'clip': 'g', 'speed': 0}]}
        (self.root / 'comps' / 'inner.json').write_text(json.dumps(inner))
        comp = {'type': 'comp', 'timeline': 'comps/inner.json', 'f0': 0, 'f1': 2, 'transform': {'pos': [.75, .75], 'scale': .5}}
        [f, _g], _ = self.render(self.edit([comp], frames=2))
        self.near(f[48, 72], GREEN); self.near(f[16, 24], BLUE)
        manifest = {k.replace('\\', '/') for k in json.loads((self.root / 'o' / 'input-manifest.json').read_text())}
        self.assertIn('comps/inner.json', manifest); self.assertIn('green/00000.png', manifest)
        [cache] = list((self.root / '.openkatana' / 'cache' / 'comps').iterdir())
        stamp = (cache / 'comp.json').stat().st_mtime_ns
        self.render(self.edit([comp], frames=2), 'o2')
        self.assertEqual((cache / 'comp.json').stat().st_mtime_ns, stamp, 'the cached comp is used again')
        import os
        from openkatana.precomp import _fresh, _implementation
        impl = _implementation(); plate = self.root / 'green' / '00000.png'
        self.assertTrue(_fresh(self.root, cache, impl, quick=True))
        os.utime(plate, ns=(1, 1))   # touched, same bytes: the quick check falls back to hashing and keeps the cache
        self.assertTrue(_fresh(self.root, cache, impl, quick=True))
        self.still('green', np.full((32, 48, 3), RED, np.uint8))   # an input of the comp changes: render it again
        [f, _g], _ = self.render(self.edit([comp], frames=2), 'o3')
        self.near(f[48, 72], RED)

    def test_camera_keys_move_the_picture(self):
        frames, _ = self.render(self.edit(frames=3, base='half', cam={'keys': {'x': [[0, 0], [2 / 30, .25]]}}))
        # x is eased in over 2 frames' time from the frame's middle: the edge is 6 px right in frame 0, 24 px from frame 2
        self.near(frames[0][32, 52], (255, 255, 255)); self.near(frames[0][32, 60], (0, 0, 0)); self.near(frames[2][32, 60], (255, 255, 255))
        frames, _ = self.render(self.edit(frames=1, base='half', cam={'keys': {'z': 2}}))
        self.near(frames[0][32, 30], (255, 255, 255)); self.near(frames[0][32, 66], (0, 0, 0))


if __name__ == '__main__':
    unittest.main()
