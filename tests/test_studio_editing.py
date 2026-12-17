"""Studio editing aids: live updates, saved versions, undo/redo, safe-zone guides and moving titles on the preview."""
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.request
from functools import partial
from pathlib import Path
from unittest import mock

from PIL import Image

CLEAN_ENV = {k: '' for k in ('OPENKATANA_RENDER_WORKERS', 'OPENKATANA_RENDER_STREAM', 'OPENKATANA_RENDER_GPU', 'OPENKATANA_ENCODER')}


def _browser():
    try:
        from openkatana.render import chrome_path
        return bool(chrome_path())
    except Exception:
        return False


class StudioCase(unittest.TestCase):
    def setUp(self):
        from openkatana import projects
        from openkatana.studio import StudioServer
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name); self.root = base / 'p'
        projects.create(self.root, 'editing')
        Image.new('RGB', (64, 36), (10, 20, 30)).save(base / 'a.png')
        asset = projects.import_asset(self.root, base / 'a.png')
        timeline = projects.plan(self.root, [asset['id']], seconds=.5, width=640, height=360)['timeline']
        font = sorted((Path(__file__).resolve().parents[1] / 'openkatana/fonts').glob('*.ttf'))[0]
        shutil.copyfile(font, self.root / 'title.ttf'); timeline['fonts'] = [{'family': 'Title', 'url': 'title.ttf'}]
        timeline['text'] = [{'type': 'font', 'family': 'Title', 'text': 'TITLE', 'f0': 0, 'f1': timeline['canvas']['frames'],
                             'pos': [.5, .5], 'size': 60, 'fill': '#ffffff', 'render_style': 'explicit', 'shadow': False}]
        self.first = projects.save(self.root, timeline, None)['revision']
        env = mock.patch.dict(os.environ, CLEAN_ENV); env.start(); self.addCleanup(env.stop)
        self.server = StudioServer(('127.0.0.1', 0), self.root.resolve())
        thread = threading.Thread(target=self.server.serve_forever, daemon=True); thread.start()
        self.addCleanup(lambda: (self.server.shutdown(), self.server.server_close(), thread.join(5)))
        self.address = f'http://127.0.0.1:{self.server.server_port}'

    def get(self, route):
        with urllib.request.urlopen(self.address + route, timeout=10) as r:
            return json.loads(r.read())

    def post(self, route, body, timeout=60):
        request = urllib.request.Request(self.address + route, json.dumps(body).encode(), {'Content-Type': 'application/json'})
        with urllib.request.urlopen(request, timeout=timeout) as r:
            return json.loads(r.read())


class StudioServerTests(StudioCase):
    def test_the_event_stream_reports_saves_jobs_and_comments(self):
        from openkatana import projects
        response = urllib.request.urlopen(self.address + '/api/events', timeout=10)
        self.addCleanup(response.close)
        self.assertEqual(response.headers['Content-Type'], 'text/event-stream')
        def event():
            lines = []
            while True:
                line = response.readline().decode().rstrip('\n')
                if line.startswith(':'):
                    continue
                if not line and lines:
                    return json.loads(lines[-1][6:])
                if line:
                    lines.append(line)
        self.assertEqual(event(), {'project': True, 'jobs': True, 'comments': True})   # the first event names everything
        state = projects.state(self.root)
        projects.save(self.root, state['timeline'] | {'text': []}, state['revision'])
        self.assertEqual(event(), {'project': True, 'jobs': False, 'comments': False})
        (self.root / 'comments.json').write_text('[]')
        self.assertEqual(event(), {'project': False, 'jobs': False, 'comments': True})

    def test_closing_the_server_ends_an_open_event_stream(self):
        """Handler threads are daemon threads, which server_close() does not wait for: without a stop signal an open
        stream would keep polling the project and hold the browser's connection open for up to 10 minutes after
        Studio stopped."""
        from openkatana.studio import Studio
        ended, real = threading.Event(), Studio.events
        def events(handler):
            try:
                return real(handler)
            finally:
                ended.set()
        with mock.patch.object(Studio, 'events', events):
            response = urllib.request.urlopen(self.address + '/api/events', timeout=10); self.addCleanup(response.close)
            response.readline()   # the stream is open
            started = time.monotonic(); self.server.shutdown(); self.server.server_close()
            self.assertTrue(ended.wait(3), 'the stream is still running after the server closed')
            response.read()   # and the browser sees the response end
            self.assertLess(time.monotonic() - started, 3)

    def test_a_save_is_not_held_up_by_a_proxy_build(self):
        """Making proxies (or rendering comps for a preview) can take minutes and saves nothing, so it runs beside
        Studio's save lock, guarded by its own cache lock."""
        from openkatana import projects
        building, finish = threading.Event(), threading.Event()
        def slow(edit, root, build=False, **_):
            building.set(); finish.wait(10); return edit, []
        post = lambda route, body: self.post(route, body, timeout=10)
        state = projects.state(self.root)
        with mock.patch('openkatana.proxies.apply', side_effect=slow):
            worker = threading.Thread(target=post, args=('/api/proxies', {'timeline': state['timeline']})); worker.start()
            self.addCleanup(lambda: (finish.set(), worker.join(10)))
            self.assertTrue(building.wait(10))
            saved = post('/api/save', {'timeline': state['timeline'] | {'text': []}, 'revision': state['revision']})
            self.assertNotEqual(saved['revision'], state['revision'])
            finish.set(); worker.join(10)

    def test_review_checks_are_listed_and_run_never_skipped(self):
        """Studio shows strict review mode's open checks and runs the source and preview checks with the agent tools,
        so they are recorded the same way. It cannot mark a check done without making its frames, or turn strict off."""
        import urllib.error
        from openkatana import gates, projects
        self.assertEqual(self.get('/api/review-checks'), {'strict': False, 'missing': []})
        gates.set_strict(self.root, True)
        checks = self.get('/api/review-checks')
        self.assertTrue(checks['strict']); self.assertEqual([c['kind'] for c in checks['missing']], ['inspect', 'preview'])
        asset = projects.state(self.root)['assets'][0]['id']; self.assertEqual(checks['missing'][0]['asset'], asset)
        for bad in ({'kind': 'skip'}, {'kind': 'inspect', 'asset': 'nope'}, {'kind': 'strict', 'strict': False}):
            with self.subTest(bad=bad), self.assertRaises(urllib.error.HTTPError) as caught:
                self.post('/api/review-check', bad)
            self.assertEqual(caught.exception.code, 400)
        self.assertEqual(len(gates.missing(self.root, projects.state(self.root))), 2, 'a refused request marks nothing done')
        done = self.post('/api/review-check', {'kind': 'inspect', 'asset': asset})
        self.assertEqual([c['kind'] for c in done['missing']], ['preview'])
        self.assertEqual(len(done['images']), 1)
        with urllib.request.urlopen(self.address + done['images'][0], timeout=10) as r:
            self.assertEqual(r.headers['Content-Type'], 'image/png'); self.assertGreater(len(r.read()), 100)
        self.assertTrue(gates.load(self.root)['strict'], 'Studio never turns strict review mode off')

    def test_saved_versions_are_listed_and_read_but_never_written(self):
        from openkatana import projects
        self.assertEqual(self.get('/api/history'), [])
        state = projects.state(self.root)
        projects.save(self.root, state['timeline'] | {'text': []}, state['revision'])
        listed = self.get('/api/history')
        self.assertEqual([v['revision'] for v in listed], [self.first])
        self.assertEqual(self.get('/api/history?revision=' + self.first)['timeline']['text'][0]['text'], 'TITLE')
        for bad in ('../project', 'missing', '..%2F..%2Fproject'):
            with self.subTest(bad), self.assertRaises(urllib.error.HTTPError) as e:
                self.get('/api/history?revision=' + bad)
            self.assertEqual(e.exception.code, 404)


@unittest.skipUnless(_browser(), 'needs Chrome')
class StudioBrowserTests(StudioCase):
    def setUp(self):
        super().setUp()
        from openkatana.render import chrome_path, playwright
        self.pw = playwright()().start(); self.addCleanup(self.pw.stop)
        self.browser = self.pw.chromium.launch(executable_path=chrome_path(), headless=True, args=['--disable-gpu'])
        self.addCleanup(self.browser.close)
        self.page = self.browser.new_page(viewport={'width': 1400, 'height': 1000})
        self.errors = []
        self.page.on('pageerror', lambda e: self.errors.append(str(e)))
        self.page.goto(self.address + '/')
        end = time.monotonic() + 30
        while not self.page.evaluate("typeof canon !== 'undefined' && canon !== null && document.getElementById('output').style.display === 'block'"):
            self.assertLess(time.monotonic(), end, 'Studio did not load'); time.sleep(.05)
        self.page.evaluate("showView('studio')")

    def js(self, script):
        return self.page.evaluate(script)

    def preview_box(self):
        """Where the preview picture is on the page. Studio shows the overlay over it once the first frame is drawn,
        which a slow machine may not have done yet when the page reports it loaded."""
        self.until("!document.getElementById('guides').hidden && document.getElementById('guides').getBoundingClientRect().width > 0", 30)
        box = self.page.locator('#guides').bounding_box()
        self.assertIsNotNone(box)
        return box

    def until(self, expression, timeout=10):
        """Poll an expression (page.wait_for_function would evaluate it as a string, which Studio's CSP forbids)."""
        end = time.monotonic() + timeout
        while not self.page.evaluate(expression):
            if time.monotonic() > end:
                self.fail(f'timed out waiting for {expression}; page errors: {self.errors}')
            time.sleep(.05)

    def test_render_goes_ahead_with_open_review_checks_and_the_panel_runs_them(self):
        from openkatana import gates, projects
        gates.set_strict(self.root, True)
        with mock.patch('subprocess.Popen') as popen:   # no real render: only what Studio does with the job
            popen.return_value.pid = os.getpid()
            self.js("document.getElementById('render').click()")
            self.until("document.getElementById('status').textContent.includes('2 review checks are still open')")
            self.until("document.getElementById('jobs').textContent.includes('Rendered with 2 review checks still open')")
        popen.assert_called_once()
        self.js("showView('studio'); document.getElementById('reviewChecks').open = true")
        self.until("document.querySelectorAll('#reviewList li').length === 2")
        self.js("document.querySelector('#reviewList button').click()")   # look at the source
        self.until("document.querySelectorAll('#reviewList li').length === 1 && document.querySelectorAll('#reviewFrames img').length === 1", 30)
        self.js("document.querySelector('#reviewList button').click()")   # preview the saved version
        self.until("document.getElementById('reviewCount').textContent === 'all done'", 90)
        self.until("[...document.querySelectorAll('#reviewFrames img')].every(i => i.complete && i.naturalWidth === 640)")
        self.assertEqual(self.js("document.querySelectorAll('#reviewFrames img').length"), 6)
        self.assertEqual(gates.missing(self.root, projects.state(self.root)), [])
        self.assertTrue(gates.load(self.root)['strict']); self.assertEqual(self.errors, [])

    def test_undo_and_redo_follow_a_shot_change(self):
        self.assertTrue(self.js("document.getElementById('undo').disabled"))
        before = self.js('JSON.stringify(edit)')
        self.js("document.getElementById('speed').value = '0.5'")
        self.js("document.getElementById('update').click()")
        self.until('dirty === true')
        changed = self.js('JSON.stringify(edit)')
        self.assertNotEqual(changed, before)
        self.page.keyboard.press('Control+z')
        self.until(f'JSON.stringify(edit) === {json.dumps(before)}')
        self.until("!document.getElementById('redo').disabled")   # both buttons wait while a step finishes
        self.js("document.getElementById('redo').click()")
        self.until(f'JSON.stringify(edit) === {json.dumps(changed)}')
        self.assertEqual(self.errors, [])

    def test_dragging_a_title_moves_it_and_undo_puts_it_back(self):
        box = self.preview_box()
        x, y = box['x'] + box['width'] / 2, box['y'] + box['height'] / 2
        self.page.mouse.move(x, y); self.page.mouse.down()
        self.page.mouse.move(x + box['width'] * .2, y - box['height'] * .1, steps=4); self.page.mouse.up()
        self.until('dirty === true && edit.text[0].pos[0] > 0.6')
        pos = self.js('edit.text[0].pos')
        self.assertAlmostEqual(pos[0], .7, delta=.02); self.assertAlmostEqual(pos[1], .4, delta=.02)
        self.assertEqual(self.js('canon.text[0].pos'), pos)
        self.page.keyboard.press('Control+z')
        self.until('edit.text[0].pos[0] === 0.5')
        self.assertEqual(self.errors, [])

    def test_safe_zone_guides_draw_over_the_preview_only(self):
        self.page.select_option('#safeZone', 'tiktok')
        top = self.js("(() => { const c = document.getElementById('guides'); return [...c.getContext('2d').getImageData(c.width / 2, 2, 1, 1).data]; })()")
        middle = self.js("(() => { const c = document.getElementById('guides'); return [...c.getContext('2d').getImageData(c.width / 2, c.height / 2, 1, 1).data]; })()")
        self.assertGreater(top[3], 0); self.assertEqual(middle[3], 0)
        rendered = self.js("(async () => (await OpenKatana.render(0)).png)()")
        self.page.select_option('#safeZone', '')
        self.assertEqual(rendered, self.js("(async () => (await OpenKatana.render(0)).png)()"))   # guides never reach a render
        self.assertEqual(self.errors, [])

    def test_a_saved_version_loads_as_an_unsaved_edit(self):
        from openkatana import projects
        state = projects.state(self.root)
        projects.save(self.root, state['timeline'] | {'text': []}, state['revision'])
        self.until("project.revision !== null && (canon.text ?? []).length === 0", 15)
        self.page.locator('#versions > summary').click()
        self.page.wait_for_selector('#versionList button')
        self.page.locator('#versionList button').first.click()
        self.until("dirty === true && edit.text?.[0]?.text === 'TITLE'")
        self.assertFalse(self.js("document.getElementById('undo').disabled"))
        self.assertEqual(self.errors, [])

    def test_a_pinned_comment_reaches_the_agent_and_its_answer_comes_back(self):
        from openkatana import comments
        self.until("document.getElementById('liveState').textContent === 'LIVE'")
        self.page.once('dialog', lambda d: d.accept('soften this edge'))
        box = self.preview_box()
        self.page.keyboard.down('Alt'); self.page.mouse.click(box['x'] + box['width'] * .25, box['y'] + box['height'] * .75); self.page.keyboard.up('Alt')
        self.until("document.getElementById('commentList').textContent.includes('soften this edge')")
        [pinned] = comments.listing(self.root)
        self.assertEqual((pinned['frame'], pinned['author']), (0, 'human'))
        self.assertAlmostEqual(pinned['x'], .25, delta=.01); self.assertAlmostEqual(pinned['y'], .75, delta=.01)
        comments.resolve(self.root, pinned['id'], 'softened', author='agent')   # as frame_comments would
        self.until("document.getElementById('commentList').textContent.includes('resolved: softened')", 5)
        self.assertEqual(self.errors, [])

    def test_scopes_read_the_previewed_frame(self):
        self.page.click('#scopesPanel summary')
        self.until("document.getElementById('scopeStats').textContent.includes('clipped')")
        for kind in ('waveform', 'parade', 'vectorscope', 'histogram'):
            self.page.select_option('#scopeKind', kind)
            lit = self.page.evaluate("""() => { const c = document.getElementById('scope'), d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
                let n = 0; for (let i = 0; i < d.length; i += 4) if (d[i] + d[i + 1] + d[i + 2] > 60) n++; return n; }""")
            self.assertGreater(lit, 0 if kind == 'vectorscope' else 50, kind)   # a flat picture is one dot on the vectorscope
        self.assertEqual(self.errors, [])

    def test_live_updates_arrive_without_polling(self):
        from openkatana import projects
        self.until("document.getElementById('liveState').textContent === 'LIVE'", 10)
        state = projects.state(self.root)
        saved = projects.save(self.root, state['timeline'] | {'text': []}, state['revision'])['revision']
        start = time.monotonic()
        self.until(f"project.revision === {json.dumps(saved)}", 3)   # polling would take 4 s
        self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(self.errors, [])


if __name__ == '__main__':
    unittest.main()
