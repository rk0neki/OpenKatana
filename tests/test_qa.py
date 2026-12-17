"""F-STU-005: photosensitive flash counting used by the render receipt QA."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np

from openkatana.qa import flash_rate

HAVE_FFMPEG = bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))


class FlashRateTests(unittest.TestCase):
    def test_strobe_and_calm(self):
        fps = 60
        strobe = np.array([1.0 if (i // 5) % 2 == 0 else .02 for i in range(120)])   # toggles every 5 frames: 6 Hz
        rate, at, _ = flash_rate(strobe, fps)
        self.assertEqual(rate, 6.0)
        self.assertEqual(flash_rate(np.full(120, .4), fps)[0], 0.0)
        two = np.full(120, .05); two[10:13] = 1; two[70:73] = 1                      # two isolated flashes, 1 s apart
        self.assertEqual(flash_rate(two, fps)[0], 1.0)
        bright = np.array([1.0 if (i // 5) % 2 == 0 else .85 for i in range(120)])  # both states above 0.8: not a flash
        self.assertEqual(flash_rate(bright, fps)[0], 0.0)
        noisy = np.clip(.3 + np.random.default_rng(2).normal(0, .03, 600), 0, 1)
        self.assertEqual(flash_rate(noisy, fps)[0], 0.0)

    def test_the_window_count_matches_counting_every_window(self):
        rng = np.random.default_rng(7)
        for _ in range(100):
            luma = rng.random(int(rng.integers(1, 300)))
            rate, at, n = flash_rate(luma, 30)
            transitions = []   # recount the windows the slow way from the same transitions
            ref, state = float(luma[0]), None
            for i, v in enumerate(map(float, luma)):
                if state != 'up' and v - ref >= .1 and min(v, ref) < .8: transitions.append(i); state, ref = 'up', v
                elif state != 'down' and ref - v >= .1 and min(v, ref) < .8: transitions.append(i); state, ref = 'down', v
                elif (state == 'up' and v > ref) or (state == 'down' and v < ref): ref = v
            best = max([sum(1 for u in transitions[i:] if u < t + 30) / 2 for i, t in enumerate(transitions)] or [0.0])
            self.assertEqual((rate, n), (best, len(transitions)))

    def test_no_frames(self):
        self.assertEqual(flash_rate(np.zeros(0), 30), (0.0, None, 0))


@unittest.skipUnless(HAVE_FFMPEG, 'needs ffmpeg')
class IncompleteDecodeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root = Path(self.tmp.name)
        self.movie = self.root / 'v.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc=s=96x54:r=30:d=1', '-pix_fmt', 'yuv420p', str(self.movie)],
                       check=True, stdin=subprocess.DEVNULL)
        self.edit = {'canvas': {'w': 96, 'h': 54, 'fps': 30, 'frames': 30}, 'shots': [{'f0': 0, 'f1': 30}]}

    def test_a_complete_decode_passes(self):
        from openkatana.qa import render_qa
        report = render_qa(self.edit, self.movie, [], False)
        self.assertEqual(report['decoded_frames'], 30)
        self.assertNotIn('qa_incomplete', [w['code'] for w in report['warnings']])

    def test_fewer_frames_than_the_timeline_is_a_warning(self):
        from openkatana.qa import render_qa
        report = render_qa({**self.edit, 'canvas': {**self.edit['canvas'], 'frames': 45}}, self.movie, [], False)
        self.assertEqual(report['status'], 'warn')
        self.assertIn('QA decoded 30 of 45 frames', next(w['message'] for w in report['warnings'] if w['code'] == 'qa_incomplete'))

    def test_an_unreadable_video_is_a_warning_not_a_crash(self):
        from openkatana.qa import render_qa
        broken = self.root / 'broken.mp4'; broken.write_bytes(b'not a video' * 100)
        report = render_qa(self.edit, broken, [], True)
        codes = [w['code'] for w in report['warnings']]
        self.assertEqual(report['decoded_frames'], 0)
        self.assertEqual(codes.count('qa_incomplete'), 2)   # the pictures, and the audio (loudness, sync, clipping) in one
        self.assertIn('loudness', next(w['message'] for w in report['warnings'] if 'audio not fully measured' in w['message']))
        self.assertEqual(report['status'], 'warn')


if __name__ == '__main__':
    unittest.main()
