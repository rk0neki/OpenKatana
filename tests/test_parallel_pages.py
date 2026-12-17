"""Page renders (render_page) and compositions (render_composition) drawn by several browsers: the frames are byte for
byte those of one browser, and a page that differs between browser sessions is refused."""
import hashlib
import tempfile
import unittest
from pathlib import Path

from openkatana.contracts import ContractError
from tests.test_tracking import _chrome

PAGE = """<!doctype html><html><body style="margin:0"><canvas id="c" width="96" height="64"></canvas><script>
window.openkatanaPage = {width: 96, height: 64, fps: 24, frames: 14, render(t, f) {
  const g = document.getElementById('c').getContext('2d');
  g.fillStyle = `hsl(${f * 25}, 70%, 50%)`; g.fillRect(0, 0, 96, 64);
  g.fillStyle = '#fff'; g.fillRect(4 + f * 5, 20 + 10 * Math.sin(t * 6), 12, 12);
  for (let i = 0; i < 20; i++) { g.fillStyle = `rgba(0,0,0,${Math.random() * .5})`; g.fillRect(Math.random() * 96, Math.random() * 64, 3, 3); }
}};
</script></body></html>"""
# The same page, plus a number chosen when the page loads: steady within one browser, different in the next.
DRIFTING = PAGE.replace("<script>", "<script>const born = crypto.getRandomValues(new Uint32Array(1))[0];").replace(
    "g.fillStyle = '#fff';", "g.fillStyle = '#000'; g.font = '10px sans-serif'; g.fillText(String(born), 2, 60); g.fillStyle = '#fff';")


def hashes(folder):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(folder).glob('*.png'))}


class HostedWorkerTests(unittest.TestCase):
    def test_hosted_page_and_composition_renders_keep_one_browser(self):
        import inspect
        from unittest import mock
        from openkatana.hosted.dispatch import HostedAPI, validate_call
        for tool, args in (('render_page', {'project_id': 'p', 'page': 'a.html'}), ('render_composition', {'project_id': 'p', 'path': 'c.json'})):
            self.assertNotIn('workers', inspect.signature(getattr(HostedAPI, tool)).parameters)
            validate_call(tool, args)
            with self.subTest(tool), self.assertRaises(Exception):
                validate_call(tool, {**args, 'workers': 8})
        api = mock.Mock(spec=HostedAPI)
        with mock.patch('openkatana.agent_api.AgentAPI.render_page', return_value={}) as page:
            HostedAPI.render_page(api, 'p', 'a.html')
        self.assertEqual(page.call_args.kwargs['workers'], 1)
        with mock.patch('openkatana.agent_api.AgentAPI.render_composition', return_value={}) as comp:
            HostedAPI.render_composition(api, 'p', 'c.json')
        self.assertEqual(comp.call_args.kwargs['workers'], 1)


@unittest.skipUnless(_chrome(), 'needs Chrome')
class ParallelPageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root = Path(self.tmp.name)

    def test_three_browsers_draw_the_same_page_frames_as_one(self):
        from openkatana.page_render import render_page
        (self.root / 'page.html').write_text(PAGE)
        one = render_page(self.root, 'page.html', self.root / 'one')
        three = render_page(self.root, 'page.html', self.root / 'three', workers=3)
        self.assertNotIn('workers', one); self.assertEqual(three['workers'], 3)
        a, b = hashes(self.root / 'one' / 'frames'), hashes(self.root / 'three' / 'frames')
        self.assertEqual(len(a), 14); self.assertEqual(a, b)
        self.assertEqual(len(set(a.values())), 14)   # every frame differs, so a misplaced frame would show

    def test_a_page_that_differs_in_a_fresh_browser_is_refused(self):
        from openkatana.page_render import render_page
        (self.root / 'drift.html').write_text(DRIFTING)
        render_page(self.root, 'drift.html', self.root / 'alone')   # one browser cannot see it
        with self.assertRaisesRegex(ContractError, 'differs in a fresh browser'):
            render_page(self.root, 'drift.html', self.root / 'two', workers=2)

    def test_workers_are_checked(self):
        from openkatana.page_render import render_page
        (self.root / 'page.html').write_text(PAGE)
        for bad in (0, 17, 2.5, True):
            with self.subTest(bad), self.assertRaisesRegex(ContractError, 'workers'):
                render_page(self.root, 'page.html', self.root / f'bad{bad}', workers=bad)
        result = render_page(self.root, 'page.html', self.root / 'many', frames=2, workers=8)
        self.assertEqual(result['workers'], 2)   # never more browsers than frames


@unittest.skipUnless(_chrome(), 'needs Chrome')
class ParallelCompositionTests(unittest.TestCase):
    def test_three_browsers_capture_the_same_composition_frames_as_one(self):
        from openkatana import composition as c
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); doc = c.starter(320, 180, 12, 9)
            one = c.render_composition(root, doc, root / 'one', video=False)
            three = c.render_composition(root, doc, root / 'three', video=False, workers=3)
            self.assertNotIn('workers', one); self.assertEqual(three['workers'], 3)
            self.assertEqual(hashes(root / 'one' / 'frames'), hashes(root / 'three' / 'frames'))
            self.assertEqual(len(hashes(root / 'one' / 'frames')), 9)
            self.assertEqual(list(three['measurements']), [str(f) for f in three['determinism_sample']])
            self.assertEqual(one['measurements'], three['measurements'])


if __name__ == '__main__':
    unittest.main()
