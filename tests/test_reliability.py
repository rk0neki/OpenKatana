"""Render jobs, review checks, sound-effect files, generated-clip records and Studio's project API under the
conditions that used to lose or corrupt data: two starters at once, a crash part-way, a stale read."""
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import wave
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from unittest import mock

from PIL import Image

from openkatana.contracts import ContractError

CLEAN_ENV = {k: '' for k in ('OPENKATANA_RENDER_WORKERS', 'OPENKATANA_RENDER_STREAM', 'OPENKATANA_RENDER_GPU', 'OPENKATANA_ENCODER')}


class ProjectCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        from openkatana import projects
        self.base = Path(self.tmp.name); self.root = self.base / 'p'
        projects.create(self.root, 'reliability')
        Image.new('RGB', (64, 36), (10, 20, 30)).save(self.base / 'a.png')
        self.asset = projects.import_asset(self.root, self.base / 'a.png')
        projects.save(self.root, projects.plan(self.root, [self.asset['id']], seconds=.2, width=64, height=36)['timeline'], None)
        env = mock.patch.dict(os.environ, CLEAN_ENV); env.start(); self.addCleanup(env.stop)

    def popen(self):
        patcher = mock.patch('subprocess.Popen'); popen = patcher.start(); self.addCleanup(patcher.stop)
        popen.return_value.pid = os.getpid()
        return popen


class JobStartTests(ProjectCase):
    def test_two_starts_of_one_request_create_one_job(self):
        from openkatana import jobs
        popen, results, errors = self.popen(), [], []
        def starter():
            try: results.append(jobs.start(self.root, 'same-request', {'workers': 2}))
            except Exception as e: errors.append(e)
        threads = [threading.Thread(target=starter) for _ in range(6)]
        for t in threads: t.start()
        for t in threads: t.join(30)
        self.assertEqual(errors, [])
        self.assertEqual(len({r['id'] for r in results}), 1)
        self.assertEqual(popen.call_count, 1)

    def test_a_job_folder_left_without_job_json_is_started_again(self):
        from openkatana import jobs
        import uuid
        job_id = uuid.uuid5(uuid.NAMESPACE_URL, str(self.root.resolve()) + '/crashed').hex
        (jobs.folder(self.root, job_id)).mkdir(parents=True)   # an older version crashed right after creating it
        self.popen()
        job = jobs.start(self.root, 'crashed')
        self.assertEqual((job['id'], job['state']), (job_id, 'running'))

    def test_a_failed_publish_leaves_no_staging_folder(self):
        from openkatana import jobs
        popen = self.popen()
        real = os.replace
        def failing(src, dst):
            if 'jobs-staging' in str(src):
                raise OSError(28, 'No space left on device')
            return real(src, dst)
        with mock.patch('os.replace', failing), self.assertRaisesRegex(OSError, 'No space'):
            jobs.start(self.root, 'no-space')
        self.assertEqual(list((self.root / '.openkatana' / 'jobs-staging').iterdir()), [])
        self.assertFalse((self.root / '.openkatana' / 'jobs').exists() and any((self.root / '.openkatana' / 'jobs').iterdir()))
        popen.assert_not_called()

    def test_a_reused_request_id_refuses_different_options_and_ignores_a_changed_environment(self):
        from openkatana import jobs
        self.popen()
        first = jobs.start(self.root, 'r', {'workers': 2, 'stream': True})
        self.assertEqual(jobs.start(self.root, 'r', {'workers': '2'})['id'], first['id'])   # the same option, written differently
        self.assertEqual(jobs.start(self.root, 'r')['id'], first['id'])
        with mock.patch.dict(os.environ, {'OPENKATANA_RENDER_WORKERS': '8'}):
            self.assertEqual(jobs.start(self.root, 'r')['id'], first['id'])
        with self.assertRaisesRegex(ContractError, r"different render options \(stream: True recorded, False given\)"):
            jobs.start(self.root, 'r', {'stream': False})

    def test_status_reads_only_and_reports_a_worker_that_never_started(self):
        from openkatana import jobs
        self.popen()
        job = jobs.start(self.root, 'never')
        folder = jobs.folder(self.root, job['id']); (folder / 'process.json').unlink()
        self.assertEqual(jobs.status(self.root, job['id'])['state'], 'running')   # still starting
        record = json.loads((folder / 'job.json').read_text(encoding='utf-8'))
        record['created_at'] = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
        (folder / 'job.json').write_text(json.dumps(record), encoding='utf-8')
        before = (folder / 'job.json').read_bytes()
        self.assertEqual(jobs.status(self.root, job['id'])['state'], 'interrupted')
        self.assertEqual((folder / 'job.json').read_bytes(), before)

    def test_strict_review_blocks_agent_renders(self):
        from openkatana import gates, jobs
        from openkatana.agent_api import AgentAPI
        popen = self.popen()
        gates.set_strict(self.root, True)
        with self.assertRaisesRegex(ContractError, 'Strict review mode'):
            jobs.submit_render(self.root, 'strict', {})
        with self.assertRaisesRegex(ContractError, 'Strict review mode'):
            AgentAPI(self.base).start_render('p', 'strict')
        popen.assert_not_called()
        self.assertFalse((self.root / '.openkatana/jobs').exists() and any((self.root / '.openkatana/jobs').iterdir()))

    def test_a_person_rendering_from_studio_is_not_held_back_and_the_job_records_the_open_checks(self):
        from openkatana import gates, jobs, projects
        popen = self.popen()
        gates.set_strict(self.root, True)
        still_open = gates.missing(self.root, projects.state(self.root))
        self.assertTrue(still_open)
        job = jobs.submit_render(self.root, 'person', {}, review='record')
        popen.assert_called_once()
        self.assertEqual(job['review_checks_open'], still_open)
        self.assertEqual(json.loads((jobs.folder(self.root, job['id']) / 'job.json').read_text(encoding='utf-8'))['review_checks_open'], still_open)
        gates.set_strict(self.root, False)
        self.assertNotIn('review_checks_open', jobs.submit_render(self.root, 'relaxed', {}, review='record'))
        with self.assertRaises(ValueError):
            jobs.submit_render(self.root, 'other', {}, review='skip')

    def test_a_reference_plan_is_checked_on_the_snapshot_that_is_rendered(self):
        from openkatana import jobs, projects
        seen = []
        def audit(root, timeline):
            seen.append(timeline); return {'matches_plan': True, 'issues': []}
        (self.root / 'reference-plan.json').write_text('{}', encoding='utf-8')
        self.popen()
        with mock.patch('openkatana.editor_tools.audit_plan', audit), mock.patch('openkatana.projects.state', wraps=projects.state) as state:
            job = jobs.submit_render(self.root, 'planned', {})
        self.assertEqual(state.call_count, 1)   # one read of the project for the checks and the render
        snapshot = json.loads((self.root / f'timeline-{job["id"]}.json').read_text(encoding='utf-8'))
        self.assertEqual(seen, [snapshot])


class FileRecordTests(ProjectCase):
    def test_a_sound_effect_file_is_never_read_half_written(self):
        from openkatana import sfx
        root, errors, sizes = self.base / 'fresh', [], []
        barrier = threading.Barrier(8)
        def use():
            try:
                barrier.wait(10)
                with wave.open(str(sfx.ensure(root, 'whoosh', 1))) as w:
                    sizes.append(w.getnframes())
            except Exception as e:
                errors.append(e)
        threads = [threading.Thread(target=use) for _ in range(8)]
        for t in threads: t.start()
        for t in threads: t.join(30)
        self.assertEqual(errors, [])
        self.assertEqual(len(set(sizes)), 1)
        self.assertEqual([p.name for p in (root / '.openkatana' / 'sfx').iterdir()], [sfx.path_for(root, 'whoosh', 1).name])

    def test_a_generated_clip_has_its_origin_record_before_it_is_listed(self):
        from openkatana import projects
        origin = {'job_id': 'j1', 'review': 'pending'}
        seen = []
        real = projects.update
        def watching(root):
            seen.append(any((self.root / 'plates').glob('*/comfy-origin.json')))
            return real(root)
        with mock.patch.object(projects, 'update', watching):
            asset = projects.import_asset(self.root, self.base / 'a.png', extra={'provenance': origin}, origin=origin)
        self.assertEqual(seen, [True])   # one project.json update, after comfy-origin.json exists
        listed = next(a for a in projects.state(self.root)['assets'] if a['id'] == asset['id'])
        self.assertEqual(listed['provenance'], origin)
        self.assertEqual(json.loads((self.root / asset['clip']['frames_dir'] / 'comfy-origin.json').read_text()), origin)


class BatchImportTests(ProjectCase):
    EXCERPTS = [{'start': 0, 'duration': .1}, {'start': .1, 'duration': .1}]

    def batch(self, api, request_id='batch'):
        return api.import_media_batch('p', str(self.base / 'a.png'), self.EXCERPTS, request_id)

    def test_a_repeat_made_while_a_batch_imports_waits_for_its_result(self):
        from openkatana.agent_api import AgentAPI
        started, go, calls = threading.Event(), threading.Event(), []
        def slow(api, project_id, source, rights, source_sha256, **excerpt):
            calls.append(excerpt); started.set(); go.wait(10); return {'id': f'asset-{len(calls)}'}
        results = {}
        with mock.patch.object(AgentAPI, '_import_media', slow):
            first = threading.Thread(target=lambda: results.update(first=self.batch(AgentAPI(self.base)))); first.start()
            self.assertTrue(started.wait(10))
            repeat = threading.Thread(target=lambda: results.update(repeat=self.batch(AgentAPI(self.base)))); repeat.start()
            repeat.join(.5); self.assertTrue(repeat.is_alive(), 'the repeat returned while the batch was still importing')
            go.set(); first.join(10); repeat.join(10)
        self.assertEqual(len(calls), 2)   # imported once
        self.assertEqual(results['repeat'], results['first'])
        self.assertEqual((results['repeat']['state'], len(results['repeat']['assets'])), ('succeeded', 2))

    def test_a_batch_whose_importer_stopped_is_reported_interrupted(self):
        from openkatana.agent_api import AgentAPI
        def stops(api, project_id, source, rights, source_sha256, **excerpt):
            raise KeyboardInterrupt   # the program is stopped part-way: its receipt still says running
        with mock.patch.object(AgentAPI, '_import_media', stops), self.assertRaises(KeyboardInterrupt):
            self.batch(AgentAPI(self.base))
        again = self.batch(AgentAPI(self.base))
        self.assertEqual((again['state'], again['assets']), ('interrupted', []))
        self.assertIn('not automatically restarted', again['note'])


class StudioApiTests(ProjectCase):
    def setUp(self):
        super().setUp()
        from openkatana import projects
        from openkatana.http_runtime import LocalHTTPServer
        from openkatana.studio import Studio
        state = projects.state(self.root); timeline = state['timeline']
        shot = timeline['shots'][0]
        native = {**timeline, 'palette': {'brand': '#123456'}, 'canvas': {**timeline['canvas'], 'bg': '$brand'},
                  'shots': [{**{k: v for k, v in shot.items() if k not in ('f0', 'f1')}, 't0': 0, 't1': shot['f1'] / timeline['canvas']['fps'], 'note': 'keep'}]}
        projects.save(self.root, native, state['revision'])
        self.server = LocalHTTPServer(('127.0.0.1', 0), partial(Studio, project=self.root.resolve()))
        self.server.mutation_lock = threading.Lock()
        thread = threading.Thread(target=self.server.serve_forever, daemon=True); thread.start()
        self.addCleanup(lambda: (self.server.shutdown(), self.server.server_close(), thread.join(5)))
        self.url = f'http://127.0.0.1:{self.server.server_port}/api/'

    def call(self, route, body=None):
        request = urllib.request.Request(self.url + route, data=None if body is None else json.dumps(body).encode(),
                                         headers={'Content-Type': 'application/json'}, method='GET' if body is None else 'POST')
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_state_keeps_the_authored_timeline_and_adds_the_canonical_one(self):
        status, value = self.call('state')
        self.assertEqual(status, 200)
        self.assertEqual(value['timeline']['shots'][0]['note'], 'keep')
        self.assertEqual(value['timeline']['canvas']['bg'], '$brand')
        self.assertIn('f1', value['canonical']['shots'][0])
        self.assertNotIn('note', value['canonical']['shots'][0])
        before = (self.root / 'timeline.json').read_bytes()
        status, normal = self.call('normalize', {'timeline': value['timeline']})
        self.assertEqual((status, normal['timeline']), (200, value['canonical']))
        self.assertEqual((self.root / 'timeline.json').read_bytes(), before)

    def test_jobs_are_listed_without_changing_them(self):
        from openkatana import jobs
        with mock.patch('subprocess.Popen') as popen:
            popen.return_value.pid = os.getpid()
            job = jobs.start(self.root, 'listed')
        folder = jobs.folder(self.root, job['id']); (folder / 'process.json').unlink()   # between job.json and the worker
        before = (folder / 'job.json').read_bytes()
        status, listed = self.call('jobs')
        self.assertEqual((status, [j['state'] for j in listed]), (200, ['running']))
        self.assertEqual((folder / 'job.json').read_bytes(), before)

    def test_render_refuses_unknown_options_and_records_open_review_checks(self):
        from openkatana import gates
        status, value = self.call('render', {'workerz': 2})
        self.assertEqual(status, 400); self.assertIn('Unknown render option: workerz', value['error'])
        gates.set_strict(self.root, True)
        with mock.patch('subprocess.Popen') as popen:
            popen.return_value.pid = os.getpid()
            status, job = self.call('render', {})
        self.assertEqual(status, 200); popen.assert_called_once()   # a person sees the result; the job says what was open
        self.assertTrue(job['review_checks_open'])
        self.assertTrue(all(isinstance(text, str) for text in job['review_checks_open']))

    def test_render_settings_reach_the_job_and_progress_is_reported(self):
        from openkatana import jobs
        from openkatana.render import write_json
        with mock.patch('subprocess.Popen') as popen:
            popen.return_value.pid = os.getpid()
            status, job = self.call('render', {'workers': 3, 'stream': True, 'gpu': False, 'encoder': 'h264_qsv'})
        self.assertEqual(status, 200)
        self.assertEqual(job['render'], {'workers': 3, 'stream': True, 'gpu': False, 'encoder': 'h264_qsv'})
        frames = json.loads((self.root / f"timeline-{job['id']}.json").read_text(encoding='utf-8'))['canvas']['frames']
        self.assertEqual((job['rendered_frames'], job['total_frames']), (0, frames))   # before the first progress record
        folder = jobs.folder(self.root, job['id']); (folder / 'render').mkdir(exist_ok=True)
        write_json(folder / 'render/progress.json', {'rendered_frames': 7, 'frames': frames})
        status, listed = self.call('jobs')
        self.assertEqual([(j['rendered_frames'], j['total_frames']) for j in listed], [(7, frames)])

    def test_studio_offers_every_encoder(self):
        from openkatana import render
        html = (Path(__file__).resolve().parents[1] / 'openkatana/web/studio.html').read_text(encoding='utf-8')
        for name in ('auto', *render.ENCODERS):
            self.assertIn(f'<option value="{name}">', html)
        for name in render.UNTESTED_ENCODERS:
            self.assertRegex(html, f'<option value="{name}">[^<]*untested')


if __name__ == '__main__':
    unittest.main()
