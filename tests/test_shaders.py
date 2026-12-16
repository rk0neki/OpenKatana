"""Shader plugins (openkatana/shaders.py, web/shaders.js): GLSL effects and transitions with declared parameters."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from openkatana.contracts import ContractError, validate

W, H = 96, 64
TINT = """
void main() {
  vec4 c = texture(u_image, v_uv);
  vec3 inverted = p_invert ? 1. - c.rgb : c.rgb;
  fragColor = vec4(mix(inverted, p_tint, p_amount), c.a);
}"""
WIPE = """
void main() {
  float edge = p_reverse ? 1. - u_progress : u_progress;
  fragColor = (v_uv.x < edge) != p_reverse ? texture(u_to, v_uv) : texture(u_from, v_uv);
}"""


def _chrome():
    try:
        from openkatana.render import chrome_path
        return bool(chrome_path()) and bool(shutil.which('ffmpeg'))
    except Exception:
        return False


class ShaderCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root = Path(self.tmp.name)
        for name, colour in (('a', (40, 90, 160)), ('b', (220, 30, 30))):
            (self.root / name).mkdir()
            a = np.zeros((H, W, 3), np.uint8); a[:] = colour
            a[:H // 4, :, :] = (250, 250, 250) if name == 'a' else colour   # a white band at the top of clip a
            Image.fromarray(a).save(self.root / name / '00000.png')
        self.plugin('tint', 'effect', TINT, {'amount': {'type': 'float', 'min': 0, 'max': 1, 'default': 0},
                                              'tint': {'type': 'color', 'default': '#00ff00'},
                                              'invert': {'type': 'bool', 'default': True}})
        self.plugin('wipe', 'transition', WIPE, {'reverse': {'type': 'bool', 'default': False}})

    def plugin(self, name, kind, glsl, params, folder='shaders'):
        (self.root / folder).mkdir(exist_ok=True)
        (self.root / folder / f'{name}.frag').write_text(glsl)
        manifest = {'openkatana_shader': 1, 'name': name, 'kind': kind, 'glsl': f'{name}.frag', 'params': params}
        (self.root / folder / f'{name}.shader.json').write_text(json.dumps(manifest))
        return f'{folder}/{name}.shader.json'

    def edit(self, fx=None, frames=1, transition=None, layers=None):
        clips = {k: {'frames_dir': k.lower(), 'n': 1, 'fps': 30, 'w': W, 'h': H} for k in ('A', 'B')}
        if transition:
            return {'canvas': {'w': W, 'h': H, 'fps': 30, 'frames': 20}, 'clips': clips,
                    'shots': [{'f0': 0, 'f1': 10, 'clip': 'A', 'speed': 0}, {'f0': 10, 'f1': 20, 'clip': 'B', 'speed': 0, 'transition': transition}]}
        shot = {'f0': 0, 'f1': frames, 'clip': 'A', 'speed': 0, 'fx': fx or {}}
        if layers:
            shot['layers'] = layers
        return {'canvas': {'w': W, 'h': H, 'fps': 30, 'frames': frames}, 'clips': clips, 'shots': [shot]}

    def render(self, edit):
        from openkatana.render import render
        (self.root / 't.json').write_text(json.dumps(edit))
        out = self.root / 'o'
        shutil.rmtree(out, ignore_errors=True)
        receipt = render(self.root / 't.json', out)
        n = edit['canvas']['frames']
        return [np.asarray(Image.open(out / 'frames' / f'{i:05d}.png').convert('RGB')).astype(int) for i in range(n)], receipt


class ValidationTests(ShaderCase):
    def test_uses_are_checked_against_the_manifest(self):
        src = 'shaders/tint.shader.json'
        for edit in (self.edit({'local_shader': {'src': src, 'amount': [[0, 0], [1, 1, 'ease']], 'tint': '#ff8800', 'mix': .5}}),
                     self.edit(layers=[{'type': 'local_shader', 'src': src, 'phase': 'over', 'invert': False}]),
                     self.edit(transition={'type': 'shader', 'src': 'shaders/wipe.shader.json', 'd': .3, 'reverse': True})):
            validate(edit, self.root)
        bad = [(self.edit({'local_shader': {'src': src, 'amount': 2}}), 'amount'),
               (self.edit({'local_shader': {'src': src, 'speed': 1}}), 'has no params speed'),
               (self.edit({'local_shader': {'src': src, 'invert': 1}}), 'true or false'),
               (self.edit({'local_shader': {'src': 'shaders/wipe.shader.json'}}), 'is a transition shader'),
               (self.edit({'local_shader': True}), 'shader.json'),
               (self.edit({'local_shader': {'src': '../x.shader.json'}}), 'inside the project'),
               (self.edit({'local_shader': {'src': 'shaders/none.shader.json'}}), 'not in the project'),
               (self.edit(transition={'type': 'shader', 'src': src}), 'is a effect shader'),
               (self.edit(transition={'type': 'shader', 'src': 'shaders/wipe.shader.json', 'speed': 2}), 'has no params speed')]
        for edit, error in bad:
            with self.subTest(error), self.assertRaisesRegex(ContractError, error):
                validate(edit, self.root)

    def test_manifests_and_glsl_are_checked(self):
        cases = [({'kind': 'filter'}, TINT, 'effect or transition'),
                 ({'params': {'Amount': {'type': 'float', 'min': 0, 'max': 1, 'default': 0}}}, TINT, 'lowercase'),
                 ({'params': {'mix': {'type': 'float', 'min': 0, 'max': 1, 'default': 0}}}, TINT, 'lowercase|not one of'),
                 ({'params': {'k': {'type': 'float', 'min': 1, 'max': 0, 'default': 0}}}, TINT, 'min must be below max'),
                 ({'params': {'k': {'type': 'float', 'min': 0, 'max': 1}}}, TINT, 'default is required'),
                 ({'params': {'k': {'type': 'float', 'min': 0, 'max': 1, 'default': 3}}}, TINT, 'default'),
                 ({'params': {'k': {'type': 'mat4', 'default': 0}}}, TINT, 'float, int'),
                 ({}, '#version 300 es\n' + TINT, '#version'),
                 ({}, 'uniform float extra;\n' + TINT, 'uniform'),
                 ({}, '#extension GL_EXT_foo : enable\n' + TINT, '#extension'),
                 ({}, 'vec4 f() { return vec4(1.); }', 'void main')]
        for i, (change, glsl, error) in enumerate(cases):
            manifest = {'openkatana_shader': 1, 'kind': 'effect', 'glsl': f'c{i}.frag', 'params': {}, **change}
            (self.root / 'shaders' / f'c{i}.frag').write_text(glsl)
            (self.root / 'shaders' / f'c{i}.shader.json').write_text(json.dumps(manifest))
            with self.subTest(error), self.assertRaisesRegex(ContractError, error):
                validate(self.edit({'local_shader': {'src': f'shaders/c{i}.shader.json'}}), self.root)
        # A comment that mentions a uniform is fine.
        (self.root / 'shaders' / 'ok.frag').write_text('// uniform values come from the manifest\n' + TINT)
        (self.root / 'shaders' / 'ok.shader.json').write_text(json.dumps({'openkatana_shader': 1, 'kind': 'effect', 'glsl': 'ok.frag',
            'params': {'amount': {'type': 'float', 'min': 0, 'max': 1, 'default': 0}, 'tint': {'type': 'color', 'default': '#000000'},
                       'invert': {'type': 'bool', 'default': False}}}))
        validate(self.edit({'local_shader': {'src': 'shaders/ok.shader.json'}}), self.root)


@unittest.skipUnless(_chrome(), 'needs Chromium and FFmpeg')
class RenderTests(ShaderCase):
    def test_an_effect_shader_draws_with_its_params(self):
        src = 'shaders/tint.shader.json'
        [plain], _ = self.render(self.edit({}))
        [inverted], _ = self.render(self.edit({'local_shader': {'src': src}}))
        self.assertLessEqual(np.abs(inverted - (255 - plain)).max(), 1)   # right way up: the white band stays at the top
        self.assertLessEqual(np.abs(inverted[H - 1, 0] - (215, 165, 95)).max(), 1)
        manifest = json.loads((self.root / 'o' / 'input-manifest.json').read_text())
        self.assertTrue({'shaders/tint.shader.json', 'shaders/tint.frag'} <= set(manifest))
        [half], _ = self.render(self.edit({'local_shader': {'src': src, 'invert': False, 'amount': 1, 'tint': '#ff0000', 'mix': .5}}))
        self.assertLessEqual(np.abs(half[H - 1, 0] - np.round((np.array([40, 90, 160]) + (255, 0, 0)) / 2)).max(), 2)
        frames, _ = self.render(self.edit({'local_shader': {'src': src, 'invert': False, 'tint': '#000000',
                                                            'amount': [[0, 0], [3 / 30, 1]]}}, frames=4))
        levels = [f[H - 1, 0, 2] for f in frames]
        self.assertTrue(levels[0] > levels[1] > levels[2] > levels[3], levels)   # keyframed amount, read each frame
        self.assertLessEqual(levels[3], 1)

    def test_a_transition_shader_gets_both_shots_and_progress(self):
        frames, _ = self.render(self.edit(transition={'type': 'shader', 'src': 'shaders/wipe.shader.json', 'd': 10 / 30}))
        mid = frames[10]   # frames 5..14 form the window; frame 10 is p = .55
        self.assertLessEqual(np.abs(mid[H - 1, 2] - (220, 30, 30)).max(), 1)        # left: B
        self.assertLessEqual(np.abs(mid[H - 1, W - 3] - (40, 90, 160)).max(), 1)    # right: A
        edge = np.argmax(np.abs(mid[H - 1, :, 0] - 220) > 2)
        self.assertAlmostEqual(edge / W, .55, delta=.03)
        self.assertLessEqual(np.abs(frames[4][H - 1, 0] - (40, 90, 160)).max(), 1)
        self.assertLessEqual(np.abs(frames[15][H - 1, W - 1] - (220, 30, 30)).max(), 1)

    def test_a_compile_error_stops_the_render_with_the_compiler_message(self):
        self.plugin('broken', 'effect', 'void main() { fragColor = vec4(undefined_name, 1.); }', {})
        with self.assertRaisesRegex(Exception, r'shaders/broken\.shader\.json.*undefined_name'):
            self.render(self.edit({'local_shader': {'src': 'shaders/broken.shader.json'}}))


if __name__ == '__main__':
    unittest.main()
