"""Shot-to-shot colour matching (color_match.py, AgentAPI.match_color)."""
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from openkatana.color_match import apply, lgg_table, match, monotone


def picture(h=180, w=320, seed=1):
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:h, 0:w]
    a = np.zeros((h, w, 3)); a[..., 0] = x / w; a[..., 1] = y / h; a[..., 2] = .5 + .4 * np.sin(x / 20) * np.cos(y / 15)
    a[60:120, 100:200] = (.85, .55, .45)
    return (np.clip(a + rng.normal(0, .02, a.shape), 0, 1) * 255).astype(np.uint8)


class ColorMatchTests(unittest.TestCase):
    def test_a_known_grade_is_undone(self):
        ref = picture()
        src = apply(ref, [lgg_table(.06, 1.25, .85), lgg_table(.02, 1.0, .95), lgg_table(-.03, .85, 1.1)], .8)
        m = match([src], [ref])
        self.assertGreater(max(m['fit']['before']['levels']), 25)
        self.assertLess(max(m['fit']['local_lift_gamma_gain']['levels']), 2)
        self.assertLess(max(m['fit']['local_curves']['levels']), 1)
        before, after = m['fit']['before']['chroma'], m['fit']['local_lift_gamma_gain']['chroma']
        self.assertLess(abs(after[0] - after[1]), .002); self.assertGreater(abs(before[0] - before[1]), .05)
        from openkatana.fx_color import validate
        validate('local_lift_gamma_gain', m['local_lift_gamma_gain'], 'fx')   # paste-ready
        validate('local_curves', m['local_curves'], 'fx')

    def test_matching_a_shot_to_itself_changes_nothing(self):
        a = picture(seed=4)
        m = match([a], [a])
        self.assertEqual(m['local_lift_gamma_gain'], {'lift': [0, 0, 0], 'gamma': [1, 1, 1], 'gain': [1, 1, 1], 'saturation': 1})
        self.assertEqual(m['fit']['local_lift_gamma_gain']['levels'], [0, 0, 0])

    def test_the_python_mirror_matches_the_engine_pixel_for_pixel(self):
        """The preview and the fit use color_match.apply; a render of the same grade must draw the same picture."""
        from openkatana.preview import timeline_frames
        ref = picture(); src = apply(ref, [lgg_table(.05, 1.2, .9), lgg_table(0, 1, 1), lgg_table(-.02, .9, 1.05)], .85)
        m = match([src], [ref])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root / 'f').mkdir(); Image.fromarray(src).save(root / 'f' / '00000.png')
            for name in ('local_lift_gamma_gain', 'local_curves'):
                edit = {'canvas': {'w': 320, 'h': 180, 'fps': 30, 'frames': 1}, 'clips': {'A': {'frames_dir': 'f', 'n': 1, 'fps': 30, 'w': 320, 'h': 180}},
                        'shots': [{'f0': 0, 'f1': 1, 'clip': 'A', 'speed': 0, 'fx': {name: m[name]}}]}
                result = timeline_frames(edit, root, root / f'out-{name}', [0])
                drawn = np.asarray(Image.open(result['preview_images'][0]).convert('RGB'))
                if name == 'local_lift_gamma_gain':
                    p = m[name]; expected = apply(src, [lgg_table(p['lift'][c], p['gamma'][c], p['gain'][c]) for c in range(3)], p['saturation'])
                else:
                    expected = apply(src, [[monotone(m[name][n])(x / 255) for x in range(256)] for n in ('red', 'green', 'blue')])
                diff = np.abs(drawn.astype(int) - expected.astype(int))
                with self.subTest(name):
                    self.assertLessEqual(diff.max(), 1)
                    self.assertLess((diff > 0).mean(), .01)

    def test_the_tool_writes_a_preview_and_refuses_bad_times(self):
        from openkatana.agent_api import AgentAPI
        from openkatana.contracts import ContractError
        from openkatana.projects import create
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp); create(ws / 'p', 'colour match')
            Image.fromarray(picture()).save(ws / 'ref.png')
            Image.fromarray(apply(picture(), [lgg_table(.05, 1.1, .9)] * 3)).save(ws / 'src.png')
            api = AgentAPI(ws)
            result = api.match_color('p', str(ws / 'src.png'), str(ws / 'ref.png'))
            self.assertTrue(Path(result['preview_image']).is_file())
            with Image.open(result['preview_image']) as sheet:
                self.assertEqual(sheet.height, 262)
            self.assertIn('local_curves', result)
            with self.assertRaisesRegex(ContractError, 'source_times'):
                api.match_color('p', str(ws / 'src.png'), str(ws / 'ref.png'), source_times=[])
            with self.assertRaisesRegex(ContractError, 'only time 0'):
                api.match_color('p', str(ws / 'src.png'), str(ws / 'ref.png'), reference_times=[1])


if __name__ == '__main__':
    unittest.main()
