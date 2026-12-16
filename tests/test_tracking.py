"""Object tracking (track_object), the follow camera and auto_reframe, on a textured square moving on a known path."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from openkatana.contracts import ContractError, validate

W, H, N, S = 320, 180, 60, 30


def _chrome():
    try:
        from openkatana.render import chrome_path
        return bool(chrome_path()) and bool(shutil.which('ffmpeg'))
    except Exception:
        return False


def path(f):
    return 30 + 230 * f / (N - 1), 70 + 30 * np.sin(2 * np.pi * f / N)


class TrackingCase(unittest.TestCase):
    hide = ()

    def setUp(self):
        from openkatana import projects
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.workspace = Path(self.tmp.name); self.root = self.workspace / 'p'
        projects.create(self.root, 'tracking')
        rng = np.random.default_rng(5)
        background = rng.integers(20, 60, (H, W, 3), dtype=np.uint8)
        cells = (np.indices((S, S)).sum(0) // 6) % 2
        square = np.stack([np.where(cells, 250, 140)] * 3, -1).astype(np.uint8); square[:, :, 2] //= 3   # yellow checks
        (self.root / 'plates').mkdir()
        for f in range(N):
            a = background.copy()
            if f not in self.hide:
                x, y = (round(v) for v in path(f)); a[y:y + S, x:x + S] = square
            Image.fromarray(a).save(self.root / 'plates' / f'{f:05d}.png')
        self.clip = {'frames_dir': 'plates', 'n': N, 'fps': 30, 'w': W, 'h': H}
        timeline = {'canvas': {'w': W, 'h': H, 'fps': 30, 'frames': N}, 'clips': {'A': self.clip},
                    'shots': [{'f0': 0, 'f1': N, 'clip': 'A'}]}
        projects.save(self.root, timeline, None)
        from openkatana.agent_api import AgentAPI
        self.api = AgentAPI(self.workspace)

    def track(self, **kw):
        x, y = path(0)
        return self.api.call('track_object', {'project_id': 'p', 'clip': 'A', 'start': 0, 'box': [round(x), round(y), S, S], **kw})


class TrackTests(TrackingCase):
    def test_the_track_follows_the_square(self):
        result = self.track()
        self.assertEqual((result['frames'], result['tracked'], result['lost_spans']), (N, N, []))
        rows = json.loads((self.root / result['track']).read_text())
        for f, row in enumerate(rows):
            x, y = path(f)
            self.assertLessEqual(abs(row['box'][0] - round(x)), 2, f); self.assertLessEqual(abs(row['box'][1] - round(y)), 2, f)
            self.assertAlmostEqual(row['box'][2], S, delta=2)
        self.assertEqual(rows[0]['src'], 'det'); self.assertEqual({r['src'] for r in rows[1:]}, {'track'})
        from openkatana.faces import read_track   # the face-track format, so every face anchor can use it
        self.assertEqual(len(read_track(self.root, {**self.clip, 'faces': result['track']})), N)
        with self.assertRaisesRegex(ContractError, 'exists'):
            self.track()
        with self.assertRaisesRegex(ContractError, 'inside the frame'):
            self.api.call('track_object', {'project_id': 'p', 'clip': 'A', 'start': 0, 'box': [310, 10, 30, 30], 'name': 'b'})

    def test_the_follow_camera_is_validated(self):
        base = {'canvas': {'w': 90, 'h': 160, 'fps': 30, 'frames': N}, 'clips': {'A': self.clip}, 'shots': [{'f0': 0, 'f1': N, 'clip': 'A'}]}
        for cam, clip, error in (({'follow': True}, {}, 'needs a clip track'), ({'follow': {'lx': 2}}, {'faces': 'x.json'}, 'lx'),
                                 ({'follow': {'speed': 1}}, {'faces': 'x.json'}, 'speed'),
                                 ({'follow': True, 'type': 'facelock'}, {'faces': 'x.json'}, 'not both')):
            e = json.loads(json.dumps(base)); e['shots'][0]['cam'] = cam; e['clips']['A'].update(clip)
            with self.subTest(cam), self.assertRaisesRegex(ContractError, error):
                validate(e)


class OcclusionTests(TrackingCase):
    hide = tuple(range(20, 30)) + (45, 46, 47)

    def test_long_gaps_stay_empty_and_short_gaps_are_interpolated(self):
        result = self.track()
        self.assertEqual(result['lost_spans'], [[20, 29]])
        rows = json.loads((self.root / result['track']).read_text())
        self.assertTrue(all(rows[f]['box'] is None and rows[f]['src'] == 'none' for f in range(20, 30)))
        self.assertEqual([rows[f]['src'] for f in (44, 45, 46, 47, 48)], ['track', 'interp', 'interp', 'interp', 'track'])
        x, _ = path(46); self.assertLessEqual(abs(rows[46]['box'][0] - x), 3)
        x, _ = path(35); self.assertLessEqual(abs(rows[35]['box'][0] - round(x)), 2, 're-acquired after the gap')


@unittest.skipUnless(_chrome(), 'needs Chromium and FFmpeg')
class ReframeTests(TrackingCase):
    def test_a_9_16_reframe_keeps_the_subject_in_the_picture(self):
        from openkatana import projects
        from openkatana.render import render
        track = self.track()['track']
        state = projects.state(self.root); timeline = state['timeline']; timeline['clips']['A']['faces'] = track
        projects.save(self.root, timeline, state['revision'])
        proposal = self.api.call('auto_reframe', {'project_id': 'p', 'width': 90, 'height': 160, 'smooth': .15, 'deadband': .01})
        [shot] = proposal['shots']
        self.assertEqual(shot['camera'], 'follow'); self.assertEqual(shot['subject_inside_min'], 1.0)
        self.assertEqual(projects.state(self.root)['timeline']['canvas']['w'], W)   # proposed, not saved
        (self.root / 'reframed.json').write_text(json.dumps(proposal['timeline']))
        render(self.root / 'reframed.json', self.root / 'out')
        centres = []
        for f in range(N):
            a = np.asarray(Image.open(self.root / 'out' / 'frames' / f'{f:05d}.png').convert('RGB')).astype(int)
            bright = (a[..., 0] > 200) & (a[..., 1] > 200)
            ys, xs = np.nonzero(bright)
            self.assertGreater(len(xs), .3 * (S * .89) ** 2 / 2, f'the square is in frame {f}')   # half its checks are bright
            self.assertTrue(xs.min() > 0 and xs.max() < 89, f'the square is whole in frame {f}')
            centres.append((xs.mean(), ys.mean()))
        jerk = np.abs(np.diff(np.array(centres), 2, axis=0)).max()
        self.assertLess(jerk, 4, 'the camera moves smoothly')
        # without the follow camera, the centred 9:16 crop loses the square
        centred = json.loads(json.dumps(proposal['timeline'])); del centred['shots'][0]['cam']['follow']
        (self.root / 'centred.json').write_text(json.dumps(centred)); render(self.root / 'centred.json', self.root / 'out2')
        first = np.asarray(Image.open(self.root / 'out2' / 'frames' / '00000.png').convert('RGB')).astype(int)
        self.assertEqual(((first[..., 0] > 200) & (first[..., 1] > 200)).sum(), 0)


if __name__ == '__main__':
    unittest.main()
