"""Text and stickers pinned to an object track (clip `tracks`, text anchor "track", pinned sticker events), checked
against the tracked square in the rendered pictures under a panning follow camera."""
import json
import shutil
import unittest

import numpy as np
from PIL import Image

from openkatana.contracts import ContractError, validate
from tests.test_tracking import N, S, TrackingCase, _chrome, path


def red_square(target):
    Image.new('RGBA', (12, 12), (255, 0, 0, 255)).save(target)


class PinCase(TrackingCase):
    def setUp(self):
        super().setUp()
        from openkatana import projects
        from openkatana.bundled_fonts import FOLDER
        self.track_path = self.track()['track']
        shutil.copyfile(FOLDER / 'Inter[opsz,wght].ttf', self.root / 'Inter.ttf')
        (self.root / 'stickers').mkdir(); red_square(self.root / 'stickers' / 'red.png')
        self.edit = projects.state(self.root)['timeline']
        self.edit['clips']['A']['tracks'] = {'square': self.track_path}
        self.edit['fonts'] = [{'family': 'Inter', 'url': 'Inter.ttf'}]


class PinValidationTests(PinCase):
    def check(self, edit, error):
        with self.assertRaisesRegex(ContractError, error):
            validate(edit, self.root)

    def test_pins_validate(self):
        text = {'type': 'font', 'text': 'BALL', 'family': 'Inter', 'f0': 0, 'f1': N, 'anchor': 'track', 'track': 'square',
                'track_at': [.5, 0], 'o': [0, -.4], 'size_box': .5, 'lost': 'hide'}
        sticker = {'f0': 0, 'f1': N, 'track': 'square', 'slots': [[0, -1]], 'size': [12, 12], 'rot': 0, 'shadow': False}
        edit = {**self.edit, 'text': [text], 'assets': {'stickers': ['stickers/red.png']}, 'stickers': [sticker]}
        validate(edit, self.root)
        self.check({**edit, 'text': [{**text, 'track': 'ball'}]}, "no clip has a track named 'ball'")
        self.check({**edit, 'text': [{**text, 'anchor': 'face'}]}, 'need anchor "track"')
        self.check({**edit, 'text': [{**text, 'size_eu': 1}]}, 'size_eu is for face anchors')
        self.check({**edit, 'text': [{**text, 'track_at': [.5, 2]}]}, 'track_at')
        self.check({**edit, 'text': [{**text, 'lost': 'fade'}]}, 'hold or hide')
        self.check({**edit, 'stickers': [{**sticker, 'avoid': [[0, 0, .1, .1]]}]}, 'avoid boxes do not apply')
        self.check({**edit, 'stickers': [{**sticker, 'slots': [[0, -11]]}]}, 'slots')
        self.check({**edit, 'stickers': [{k: v for k, v in sticker.items() if k != 'track'} | {'lost': 'hide'}]}, 'need a track')
        clip = self.edit['clips']['A']
        self.check({**edit, 'clips': {'A': {**clip, 'tracks': {'bad name': self.track_path}}}}, 'letters, digits')
        rows = json.loads((self.root / self.track_path).read_text())
        (self.root / 'tracks' / 'short.json').write_text(json.dumps(rows[:-1]))
        self.check({**edit, 'clips': {'A': {**clip, 'tracks': {'square': 'tracks/short.json'}}}}, 'one entry per source frame')
        layer = {'type': 'text', 'text': 'X', 'family': 'Inter', 'anchor': 'track', 'track': 'square'}
        other = {**clip}; other.pop('tracks')
        two = {**edit, 'clips': {'A': clip, 'B': other}, 'shots': [{'f0': 0, 'f1': N, 'clip': 'B', 'layers': [layer]}]}
        self.check(two, "no clip has a track named 'square'")   # a layer pins to its own shot's clip


@unittest.skipUnless(_chrome(), 'needs Chrome and FFmpeg')
class PinRenderTests(PinCase):
    hide = tuple(range(40, 50))   # the square leaves for 10 frames: the track loses it

    def render(self, edit, name):
        from openkatana.render import render
        (self.root / f'{name}.json').write_text(json.dumps(edit))
        receipt = render(self.root / f'{name}.json', self.root / name)
        trace = json.loads((self.root / name / 'frame-trace.json').read_text())
        return receipt, {row['frame']: row for row in trace['frames']} if isinstance(trace, dict) else {row['frame']: row for row in trace}

    def test_a_pinned_sticker_and_text_follow_the_square_under_a_follow_camera(self):
        # A 9:16 crop with a follow camera: the camera pans and scales, so the pin has to go through the camera.
        edit = {**self.edit, 'canvas': {**self.edit['canvas'], 'w': 180, 'h': 320},
                'shots': [{'f0': 0, 'f1': N, 'clip': 'A', 'cam': {'follow': {'smooth': .1, 'deadband': .01}}}],
                'assets': {'stickers': ['stickers/red.png']},
                'stickers': [{'f0': 0, 'f1': N, 'track': 'square', 'slots': [[0, -1]], 'size': [12, 12], 'rot': 0, 'shadow': False, 'lost': 'hide'}],
                'text': [{'type': 'font', 'text': 'I', 'family': 'Inter', 'f0': 0, 'f1': N, 'size': 20, 'fill': '#0000ff', 'shadow': False,
                          'anchor': 'track', 'track': 'square', 'track_at': [.5, 1], 'o': [0, .6], 'lost': 'hold'}]}
        edit['clips']['A']['faces'] = self.track_path   # the follow camera reads the clip's faces track
        validate(edit, self.root)
        receipt, trace = self.render(edit, 'pinned')
        self.assertIn(self.track_path, json.loads((self.root / 'pinned' / 'input-manifest.json').read_text()))   # hashed
        scale = 320 / 180   # cover: the 320x180 clip fills a 320-high canvas
        checked = 0
        for f in range(N):
            a = np.asarray(Image.open(self.root / 'pinned' / 'frames' / f'{f:05d}.png').convert('RGB')).astype(int)
            red = (a[..., 0] > 200) & (a[..., 1] < 60) & (a[..., 2] < 60)
            blue = (a[..., 2] > 200) & (a[..., 0] < 60) & (a[..., 1] < 60)
            bright = (a[..., 0] > 200) & (a[..., 1] > 200)
            pins = trace[f].get('pins', [])
            stickers = [p for p in pins if 'sticker' in p]; texts = [p for p in pins if 'text' in p]
            self.assertEqual(len(texts), 1, f'text is held through lost frames ({f})')
            if f in self.hide:
                self.assertEqual(stickers, [], f'lost: hide drops the sticker on frame {f}'); self.assertEqual(red.sum(), 0)
                continue
            if bright.sum() < 200 or not (0 < np.nonzero(bright)[1].min() and np.nonzero(bright)[1].max() < 179):
                continue   # only frames where the whole square is in the picture
            ys, xs = np.nonzero(bright); cx, cy = xs.mean(), ys.mean()
            ry, rx = np.nonzero(red)
            self.assertGreater(len(rx), 60 if f >= 6 else 4, f'the sticker is drawn on frame {f}')   # it pops in over 0.18 s
            # one box height above the square's centre (box units: the square is S source pixels, S * scale on screen)
            self.assertAlmostEqual(rx.mean(), cx, delta=2.5, msg=f'sticker x on frame {f}')
            self.assertAlmostEqual(ry.mean(), cy - S * scale, delta=2.5, msg=f'sticker y on frame {f}')
            # the trace has the event's track point (the square's centre here), before each sticker's slot offset
            self.assertAlmostEqual(stickers[0]['x'], cx, delta=2.5); self.assertAlmostEqual(stickers[0]['y'], cy, delta=2.5)
            # the text sits below the square: its bottom edge plus 0.6 box heights
            by, bx = np.nonzero(blue)
            self.assertGreater(len(bx), 10, f'the text is drawn on frame {f}')
            self.assertAlmostEqual(texts[0]['x'], cx, delta=2.5); self.assertAlmostEqual(texts[0]['y'], cy + 1.1 * S * scale, delta=2.5)
            self.assertAlmostEqual(bx.mean(), texts[0]['x'], delta=3); self.assertAlmostEqual(by.mean(), texts[0]['y'], delta=4)
            checked += 1
        self.assertGreater(checked, 30)
        xs = [trace[f]['pins'][0]['x'] for f in range(N)]
        self.assertGreater(max(xs) - min(xs), 0)   # sanity: the trace has positions on every frame

    def test_pinned_text_hides_on_shots_of_other_clips(self):
        other = {**self.edit['clips']['A']}; other.pop('tracks')
        edit = {**self.edit, 'clips': {'A': self.edit['clips']['A'], 'B': other},
                'shots': [{'f0': 0, 'f1': 20, 'clip': 'A'}, {'f0': 20, 'f1': N, 'clip': 'B', 'src': 20 / 30}],
                'text': [{'type': 'font', 'text': 'I', 'family': 'Inter', 'f0': 0, 'f1': N, 'anchor': 'track', 'track': 'square'}]}
        _receipt, trace = self.render(edit, 'cut')
        self.assertEqual([f for f in range(N) if trace[f].get('pins')], list(range(20)))
        # the pin is the square's top centre plus the default offset of 0.15 box heights up
        x, y = path(10)
        row = json.loads((self.root / self.track_path).read_text())[10]['box']
        self.assertAlmostEqual(trace[10]['pins'][0]['x'], row[0] + row[2] / 2, delta=1.5)
        self.assertAlmostEqual(trace[10]['pins'][0]['y'], row[1] - .15 * row[3], delta=1.5)


class InterpolationTests(PinCase):
    def test_interpolation_carries_object_tracks(self):
        from openkatana.vision import interpolate
        self.edit['clips']['A']['tracks'] = {'square': self.track_path}
        (self.root / 'timeline.json').write_text(json.dumps(self.edit))
        clip = interpolate(self.root / 'timeline.json', 'A', self.root / 'interp')
        self.assertEqual(sorted(clip['tracks']), ['square'])
        rows = json.loads((self.root / clip['tracks']['square']).read_text())
        self.assertEqual(len(rows), clip['n'])
        self.assertEqual([r['f'] for r in rows if r], [i for i, r in enumerate(rows) if r])
        edit = {**self.edit, 'clips': {'A': clip}, 'canvas': {**self.edit['canvas'], 'fps': 60, 'frames': clip['n']},
                'shots': [{'f0': 0, 'f1': clip['n'], 'clip': 'A'}]}
        validate(edit, self.root)


if __name__ == '__main__':
    unittest.main()
