"""The Colour effect pack (web/fx_color.js): local_lift_gamma_gain, local_curves and local_lut (.cube files)."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from openkatana.contracts import ContractError, validate
from openkatana.fx_color import parse_cube, write_cube

W, H = 192, 108


def _chrome():
    try:
        from openkatana.render import chrome_path
        return bool(chrome_path()) and bool(shutil.which('ffmpeg'))
    except Exception:
        return False


class ColorPackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root = Path(self.tmp.name)
        (self.root / 'f').mkdir()
        rng = np.random.default_rng(7)
        a = rng.integers(0, 256, (H, W, 3), dtype=np.uint8)
        a[0, :, 0] = np.arange(W) % 256; a[1, :, :] = 0; a[2, :, :] = 255   # every level, pure black and white
        self.source = a.astype(int)
        Image.fromarray(a).save(self.root / 'f' / '00000.png')

    def edit(self, fx, frames=1):
        return {'canvas': {'w': W, 'h': H, 'fps': 30, 'frames': frames},
                'clips': {'A': {'frames_dir': 'f', 'n': 1, 'fps': 30, 'w': W, 'h': H}},
                'shots': [{'f0': 0, 'f1': frames, 'clip': 'A', 'speed': 0, 'fx': fx}]}

    def render(self, fx, frames=1):
        from openkatana.render import render
        (self.root / 't.json').write_text(json.dumps(self.edit(fx, frames)))
        out = self.root / 'o'
        shutil.rmtree(out, ignore_errors=True)
        render(self.root / 't.json', out)
        return [np.asarray(Image.open(out / 'frames' / f'{i:05d}.png').convert('RGB')).astype(int) for i in range(frames)]

    def cube(self, name, size, transform):
        write_cube(self.root / name, size, transform)
        return name

    def test_validation(self):
        self.cube('look.cube', 5, lambda r, g, b: (r, g, b))
        for fx in ({'local_lift_gamma_gain': {'lift': [.05, 0, -.05], 'gamma': 1.2, 'gain': [1, 1.1, .9], 'saturation': 1.3,
                                              'mix': [[0, 0], [1, 1, 'ease']], 'at': .5}},
                   {'local_curves': {'master': [[0, 0], [.5, .6], [1, 1]], 'red': [[0, .1], [1, 1]], 'mix': .5}},
                   {'local_lut': {'lut': 'look.cube', 'intensity': [[0, 0], [1, 1]]}}):
            with self.subTest(fx):
                validate(self.edit(fx), self.root)
        bad = [({'local_lift_gamma_gain': {'gamma': 0}}, 'gamma'),
               ({'local_lift_gamma_gain': {'lift': [0, 0]}}, r'\[r, g, b\]'),
               ({'local_lift_gamma_gain': {'hue': 3}}, 'hue'),
               ({'local_curves': {'mix': 1}}, 'at least one of master'),
               ({'local_curves': {'master': [[0, 0], [0, 1]]}}, 'must increase'),
               ({'local_curves': {'master': [[0, 0]]}}, 'points'),
               ({'local_lut': {}}, 'lut'),
               ({'local_lut': {'lut': '../x.cube'}}, 'inside the project'),
               ({'local_lut': {'lut': 'look.png'}}, '.cube'),
               ({'local_lut': {'lut': 'missing.cube'}}, 'not in the project'),
               ({'local_lut': {'lut': 'look.cube', 'intensity': 2}}, 'intensity')]
        for fx, error in bad:
            with self.subTest(fx), self.assertRaisesRegex(ContractError, error):
                validate(self.edit(fx), self.root)

    def test_cube_files_are_read_strictly(self):
        good = parse_cube('# comment\nTITLE "x"\nLUT_1D_SIZE 2\nDOMAIN_MIN 0 0 0\nDOMAIN_MAX 1 1 1\n0 0 0\n1 1 1\n')
        self.assertEqual((good['kind'], good['size'], good['data']), ('1d', 2, [0, 0, 0, 1, 1, 1]))
        for text, error in (('0 0 0\n', 'no LUT_3D_SIZE'), ('LUT_3D_SIZE 2\n0 0 0\n', '1 entries for 3D size 2'),
                            ('LUT_3D_SIZE 2\nLUT_1D_SIZE 2\n', 'second LUT size'), ('LUT_3D_SIZE 1\n', 'out of range'),
                            ('LUT_1D_SIZE 2\nLUT_1D_INPUT_RANGE 0 1\n0 0 0\n1 1 1\n', 'unsupported keyword'),
                            ('LUT_1D_SIZE 2\n0 0\n1 1 1\n', 'three numbers'),
                            ('LUT_1D_SIZE 2\nDOMAIN_MIN 1 1 1\nDOMAIN_MAX 0 0 0\n0 0 0\n1 1 1\n', 'DOMAIN_MAX')):
            with self.subTest(text), self.assertRaisesRegex(ContractError, error):
                parse_cube(text)

    @unittest.skipUnless(_chrome(), 'needs Chromium and FFmpeg')
    def test_lift_gamma_gain_matches_the_formula(self):
        L, G, K, sat = np.array([.1, 0, -.05]), np.array([1.4, 1, .8]), np.array([.9, 1.2, 1]), 1.3
        [out] = self.render({'local_lift_gamma_gain': {'lift': list(L), 'gamma': list(G), 'gain': list(K), 'saturation': sat}})
        x = self.source / 255
        y = np.clip(K * (x + L * (1 - x)), 0, None) ** (1 / G)
        luma = (y * [.2126, .7152, .0722]).sum(-1, keepdims=True)
        expected = np.rint(np.clip(luma + (y - luma) * sat, 0, 1) * 255)
        self.assertLessEqual(np.abs(out - expected).max(), 1)

    @unittest.skipUnless(_chrome(), 'needs Chromium and FFmpeg')
    def test_curves(self):
        [ident, inverted, half, shaped] = [self.render({'local_curves': fx})[0] for fx in (
            {'master': [[0, 0], [1, 1]]}, {'red': [[0, 1], [1, 0]]}, {'red': [[0, 1], [1, 0]], 'mix': .5},
            {'master': [[0, 0], [.25, .6], [.6, .62], [1, 1]]})]
        self.assertEqual(np.abs(ident - self.source).max(), 0)
        self.assertLessEqual(np.abs(inverted[..., 0] - (255 - self.source[..., 0])).max(), 1)
        self.assertEqual(np.abs(inverted[..., 1:] - self.source[..., 1:]).max(), 0)
        self.assertLessEqual(np.abs(half[..., 0] - np.rint((self.source[..., 0] + 255 - self.source[..., 0]) / 2)).max(), 1)
        ramp = self.source[0, :, 0]; order = np.argsort(ramp, kind='stable')   # the ramp row holds every level 0..191
        self.assertTrue(np.all(np.diff(shaped[0, order, 0]) >= 0), 'the curve never turns back (monotone)')
        self.assertTrue(np.all(shaped[0, order, 0] <= 255) and shaped[0, order[ramp[order] == 128][0], 0] in range(156, 162))

    @unittest.skipUnless(_chrome(), 'needs Chromium and FFmpeg')
    def test_luts_apply_exactly_for_any_multilinear_look(self):
        """Trilinear interpolation reproduces a multilinear transform exactly, so the output must match it to rounding."""
        look = lambda r, g, b: (1 - r, .5 * g + .25 * b, .2 + .6 * r * b)
        self.cube('look.cube', 9, look)
        [identity] = self.render({'local_lut': {'lut': self.cube('id.cube', 17, lambda r, g, b: (r, g, b))}})
        self.assertLessEqual(np.abs(identity - self.source).max(), 1)
        [out] = self.render({'local_lut': {'lut': 'look.cube'}})
        manifest = json.loads((self.root / 'o' / 'input-manifest.json').read_text())
        from openkatana.render import digest
        self.assertEqual(manifest['look.cube'], digest(self.root / 'look.cube'))   # the receipt pins the LUT's contents
        x = self.source / 255
        expected = np.rint(np.stack(look(x[..., 0], x[..., 1], x[..., 2]), -1) * 255)
        self.assertLessEqual(np.abs(out - expected).max(), 1)
        [mixed] = self.render({'local_lut': {'lut': 'look.cube', 'intensity': .25}})
        self.assertLessEqual(np.abs(mixed - np.rint(self.source + (expected - self.source) * .25)).max(), 1)
        (self.root / 'tone.cube').write_text('LUT_1D_SIZE 3\n0 0 0\n0.25 0.5 0.75\n1 1 1\n')
        [tone] = self.render({'local_lut': {'lut': 'tone.cube'}})
        mid = np.where(x <= .5, x / .5 * [.25, .5, .75], [.25, .5, .75] + (x - .5) / .5 * (1 - np.array([.25, .5, .75])))
        self.assertLessEqual(np.abs(tone - np.rint(mid * 255)).max(), 1)


if __name__ == '__main__':
    unittest.main()
