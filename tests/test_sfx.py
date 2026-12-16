"""F-SFX-001: synthesised sound effects and audio cues."""
import tempfile
import unittest
from pathlib import Path

import numpy as np

from openkatana.contracts import ContractError, validate
from openkatana.sfx import LIBRARY, ensure, generate


class SfxTests(unittest.TestCase):
    def test_deterministic_and_normalised(self):
        for name in LIBRARY:
            a, b = generate(name, 2), generate(name, 2)
            self.assertTrue(np.array_equal(a, b)); self.assertAlmostEqual(float(np.abs(a).max()), .9, places=5)
            self.assertFalse(np.array_equal(generate(name, 1), a) and name not in ('pop', 'ding'))

    def test_cues_validate_and_generate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root / 'f').mkdir()
            from PIL import Image; Image.new('RGB', (32, 18)).save(root / 'f' / '00000.png')
            edit = {'canvas': {'w': 32, 'h': 18, 'fps': 30, 'frames': 60}, 'clips': {'A': {'frames_dir': 'f', 'n': 1, 'fps': 30, 'w': 32, 'h': 18}},
                    'shots': [{'f0': 0, 'f1': 60, 'clip': 'A', 'speed': 0}], 'audio': {'mode': 'mix', 'cues': [{'sfx': 'hit', 'at': .5}, {'sfx': 'whoosh', 'at': 1, 'level_db': -20}]}}
            validate(edit, root)
            self.assertFalse((root / '.openkatana' / 'sfx').exists(), 'checking a timeline writes nothing to the project')
            from openkatana.audio import expanded
            expanded(edit['audio'], root)   # what a render does: the cue sounds are cached in the project
            self.assertTrue((root / '.openkatana' / 'sfx' / 'hit-1-v1.wav').is_file())
            for cue, error in (({'sfx': 'boing', 'at': 0}, 'one of'), ({'sfx': 'hit', 'at': 0, 'variant': 9}, 'variant'), ({'sfx': 'hit'}, 'at')):
                bad = {**edit, 'audio': {'mode': 'mix', 'cues': [cue]}}
                with self.assertRaisesRegex(ContractError, error):
                    validate(bad, root)
            self.assertEqual(ensure(root, 'pop', 3), root / '.openkatana' / 'sfx' / 'pop-3-v1.wav')

    def test_validate_timeline_writes_nothing_to_the_project(self):
        """validate_timeline is a check: cue sounds, the clipping check, comps, fonts and denoise analysis leave every
        project file as it was, and add none."""
        import json
        import os
        import shutil
        import wave
        from PIL import Image
        from openkatana import projects
        from openkatana.agent_api import AgentAPI
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp); root = workspace / 'p'; projects.create(root, 'check')
            (root / 'f').mkdir(); Image.new('RGB', (32, 18), (40, 80, 120)).save(root / 'f' / '00000.png')
            t = np.arange(48000 * 2) / 48000; x = (.2 * np.sin(2 * np.pi * 220 * t) + .01 * np.random.default_rng(1).standard_normal(len(t)))
            with wave.open(str(root / 'voice.wav'), 'wb') as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(48000); w.writeframes((x * 32767).astype('<i2').tobytes())
            font = sorted((Path(__file__).resolve().parents[1] / 'openkatana' / 'fonts').rglob('*.ttf'))[0]
            shutil.copyfile(font, root / 'title.ttf')
            clips = {'A': {'frames_dir': 'f', 'n': 1, 'fps': 30, 'w': 32, 'h': 18}}
            (root / 'comps').mkdir()
            (root / 'comps' / 'c.json').write_text(json.dumps({'canvas': {'w': 32, 'h': 18, 'fps': 30, 'frames': 30}, 'clips': clips,
                                                               'shots': [{'f0': 0, 'f1': 30, 'clip': 'A', 'speed': 0}]}))
            edit = {'canvas': {'w': 32, 'h': 18, 'fps': 30, 'frames': 60}, 'clips': clips,
                    'shots': [{'f0': 0, 'f1': 60, 'clip': 'A', 'speed': 0}],
                    'overlays': [{'type': 'comp', 'timeline': 'comps/c.json', 'f0': 0, 'f1': 30}],
                    'fonts': [{'family': 'Title', 'url': 'title.ttf'}],
                    'text': [{'type': 'font', 'family': 'Title', 'text': 'HI', 'f0': 0, 'f1': 60, 'pos': [.5, .5], 'size': 8,
                              'fill': '#ffffff', 'render_style': 'explicit', 'shadow': False}],
                    'audio': {'mode': 'mix', 'tracks': [{'src': 'voice.wav', 'denoise': 12}],
                              'cues': [{'sfx': 'hit', 'at': .5}, {'sfx': 'whoosh', 'at': 1, 'level_db': -20}]}}
            def tree():
                return {q.relative_to(root).as_posix(): (q.stat().st_size, q.stat().st_mtime_ns) for q in root.rglob('*')}
            before = tree()
            result = AgentAPI(workspace).validate_timeline('p', edit)
            self.assertTrue(result['valid'])
            self.assertEqual(tree(), before)


if __name__ == '__main__':
    unittest.main()
