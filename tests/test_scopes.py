"""Video scopes (scopes.py, video_scopes): the numbers on known pictures, the picture sheet and video frames."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from openkatana.contracts import ContractError
from openkatana.scopes import measure, panels


class ScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root = Path(self.tmp.name)

    def test_levels_clipping_and_broadcast_range(self):
        a = np.zeros((100, 200, 3), np.uint8); a[:, 100:] = 255; a[:10, :] = 128   # 45% black, 45% white, 10% grey
        m = measure(a)
        self.assertEqual((m['luma']['min'], m['luma']['median'], m['luma']['max']), (0, 128, 255))
        self.assertAlmostEqual(m['crushed_percent'], 45); self.assertAlmostEqual(m['clipped_percent'], 45)
        self.assertAlmostEqual(m['outside_broadcast_percent'], 90)
        self.assertAlmostEqual(m['channel_clipped_percent']['g'], 45)
        self.assertAlmostEqual(m['saturation']['max'], 0, places=4)
        self.assertEqual((m['cast']['cb'], m['cast']['cr']), (0, 0))

    def test_cast_and_saturation_follow_the_colour(self):
        blue = measure(np.full((8, 8, 3), (40, 60, 200), np.uint8)); red = measure(np.full((8, 8, 3), (200, 60, 40), np.uint8))
        self.assertGreater(blue['cast']['cb'], .2); self.assertLess(blue['cast']['cr'], 0)
        self.assertGreater(red['cast']['cr'], .2); self.assertLess(red['cast']['cb'], 0)
        self.assertAlmostEqual(blue['saturation']['mean'], red['saturation']['mean'], delta=.05)

    def test_panels_put_the_trace_where_the_values_are(self):
        a = np.zeros((64, 256, 3), np.uint8); a[..., 1] = np.arange(256)[None, :]   # a green ramp left to right
        p = {k: np.asarray(v) for k, v in panels(a).items()}
        grey = np.repeat(np.arange(256, dtype=np.uint8)[None, :, None], 64, 0).repeat(3, 2)
        wf = np.asarray(panels(grey, ['waveform'])['waveform'])[..., 1].astype(int)   # a grey ramp rises bottom-left to top-right
        self.assertGreater(wf[250:, :20].max(), 100); self.assertGreater(wf[:8, -20:].max(), 100)
        self.assertLess(wf[:60, 30:60].max(), 80)   # clear of the graticule labels at the left edge
        parade = p['parade']; third = parade.shape[1] // 3   # red and blue sit at 0 all across, green ramps
        self.assertGreater(parade[-3:, :third, 0].max(), 100); self.assertLess(parade[:-12, 30:third, 0].max(), 80)
        vs = p['vectorscope'][..., 1].astype(int); c = vs.shape[0] // 2
        ys, xs = np.nonzero(vs > 150)
        self.assertTrue(np.all(xs <= c + 1) and np.all(ys >= c - 1), 'green sits left of and below the centre')

    def test_the_tool_reads_stills_and_video_frames(self):
        from openkatana import projects
        from openkatana.agent_api import AgentAPI
        projects.create(self.root / 'p', 'scopes')
        Image.fromarray(np.full((90, 160, 3), (250, 250, 250), np.uint8)).save(self.root / 'still.png')
        api = AgentAPI(self.root)
        result = api.call('video_scopes', {'project_id': 'p', 'source': str(self.root / 'still.png')})
        [s] = result['scopes']
        self.assertEqual((s['width'], s['height'], s['luma']['median']), (160, 90, 250))
        self.assertTrue(Path(s['image']).is_file()); self.assertEqual(result['preview_images'], [s['image']])
        with self.assertRaisesRegex(ContractError, 'only time 0'):
            api.call('video_scopes', {'project_id': 'p', 'source': str(self.root / 'still.png'), 'times': [1]})
        with self.assertRaisesRegex(ContractError, 'scopes'):
            api.call('video_scopes', {'project_id': 'p', 'source': str(self.root / 'still.png'), 'scopes': []})
        if not shutil.which('ffmpeg'):
            self.skipTest('needs FFmpeg')
        video = self.root / 'v.mp4'   # 1 s black then 1 s white
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=black:s=160x90:r=30:d=1', '-f', 'lavfi',
                        '-i', 'color=white:s=160x90:r=30:d=1', '-filter_complex', '[0][1]concat=n=2:v=1', '-pix_fmt', 'yuv444p',
                        '-c:v', 'libx264', '-qp', '0', str(video)], check=True)
        dark, light = api.call('video_scopes', {'project_id': 'p', 'source': str(video), 'times': [.5, 1.5],
                                                'scopes': ['waveform', 'histogram']})['scopes']
        self.assertLessEqual(dark['luma']['max'], 20); self.assertGreaterEqual(light['luma']['min'], 235)


if __name__ == '__main__':
    unittest.main()
