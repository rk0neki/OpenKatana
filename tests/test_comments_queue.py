"""Frame comments (comments.py, frame_comments, Studio routes) and the render queue (render_queue.py, jobs)."""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

from openkatana.contracts import ContractError

ROOT = Path(__file__).resolve().parents[1]
CLEAN_ENV = {k: '' for k in ('OPENKATANA_RENDER_WORKERS', 'OPENKATANA_RENDER_STREAM', 'OPENKATANA_RENDER_GPU', 'OPENKATANA_ENCODER',
                             'OPENKATANA_MAX_RENDERS', 'OPENKATANA_QUEUE_DIR', 'OPENKATANA_RENDER_MEMORY_GB')}


class ProjectCase(unittest.TestCase):
    def setUp(self):
        from openkatana import projects
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.workspace = Path(self.tmp.name); self.root = self.workspace / 'p'
        projects.create(self.root, 'comments')
        Image.new('RGB', (64, 36), (10, 20, 30)).save(self.workspace / 'a.png')
        asset = projects.import_asset(self.root, self.workspace / 'a.png')
        projects.save(self.root, projects.plan(self.root, [asset['id']], seconds=1, width=64, height=36)['timeline'], None)
        env = mock.patch.dict(os.environ, CLEAN_ENV); env.start(); self.addCleanup(env.stop)


class CommentTests(ProjectCase):
    def test_add_list_and_resolve(self):
        from openkatana import comments
        a = comments.add(self.root, 12, '  fix the mask edge  ', .25, .5)
        b = comments.add(self.root, 3, 'tighten this cut')
        self.assertEqual((a['text'], a['author'], a['x'], a['y'], a['resolved']), ('fix the mask edge', 'human', .25, .5, False))
        self.assertEqual([c['id'] for c in comments.listing(self.root)], [b['id'], a['id']])   # frame order
        done = comments.resolve(self.root, a['id'], 'feathered 4 px', author='agent')
        self.assertEqual((done['resolved'], done['resolved_by'], done['resolution']), (True, 'agent', 'feathered 4 px'))
        self.assertEqual([c['id'] for c in comments.listing(self.root)], [b['id']])
        self.assertEqual(len(comments.listing(self.root, include_resolved=True)), 2)   # never deleted
        with self.assertRaisesRegex(ContractError, 'already resolved'):
            comments.resolve(self.root, a['id'])

    def test_bad_comments_are_refused(self):
        from openkatana import comments
        for args, error in (((30, 'x'), 'the edit has 30 frames'), ((-1, 'x'), 'frame'), ((1, '   '), 'text'),
                            ((1, 'x', .5, None), 'x and y go together'), ((1, 'x', 2, .5), 'x'), ((1.5, 'x'), 'frame')):
            with self.subTest(args), self.assertRaisesRegex(ContractError, error):
                comments.add(self.root, *args)
        with self.assertRaisesRegex(ContractError, 'Unknown comment'):
            comments.resolve(self.root, 'nope')

    def test_two_processes_adding_comments_lose_none(self):
        script = textwrap.dedent(f"""
            import sys; sys.path.insert(0, {str(ROOT)!r})
            from pathlib import Path
            from openkatana import comments
            for i in range(20):
                comments.add(Path({str(self.root)!r}), i, sys.argv[1] + str(i))
        """)
        procs = [subprocess.Popen([sys.executable, '-c', script, name]) for name in ('a', 'b')]
        self.assertEqual([p.wait(120) for p in procs], [0, 0])
        from openkatana import comments
        self.assertEqual(len(comments.listing(self.root)), 40)

    def test_the_agent_tool_marks_its_comments(self):
        from openkatana.agent_api import AgentAPI
        api = AgentAPI(self.workspace)
        added = api.call('frame_comments', {'project_id': 'p', 'action': 'add', 'frame': 5, 'text': 'flash too long'})['comment']
        self.assertEqual(added['author'], 'agent')
        self.assertEqual(api.call('frame_comments', {'project_id': 'p', 'action': 'list', 'frame': 5})['comments'], [added])
        api.call('frame_comments', {'project_id': 'p', 'action': 'resolve', 'comment_id': added['id'], 'note': 'shortened'})
        self.assertEqual(api.call('frame_comments', {'project_id': 'p', 'action': 'list'})['comments'], [])
        with self.assertRaisesRegex(ContractError, 'add needs frame and text'):
            api.call('frame_comments', {'project_id': 'p', 'action': 'add', 'frame': 1})


WAITER = textwrap.dedent("""
    import json, sys, time
    sys.path.insert(0, sys.argv[1])
    from pathlib import Path
    from openkatana.render_queue import turn
    root, name, priority, limit, hold, created = Path(sys.argv[2]), sys.argv[3], int(sys.argv[4]), int(sys.argv[5]), float(sys.argv[6]), sys.argv[7]
    log = root / 'log.jsonl'
    queue = {'priority': priority, 'max_parallel': limit}
    if len(sys.argv) > 8:
        queue.update(max_memory_gb=float(sys.argv[8]), memory_gb=float(sys.argv[9]))
    with turn(root, name, created, queue, poll=.05):
        with open(log, 'a') as f: f.write(json.dumps({'job': name, 'event': 'start', 't': time.time()}) + '\\n')
        if hold < 0:   # until the test lets it go, however slowly the other waiters start
            while not (root / ('release-' + name)).exists(): time.sleep(.02)
        else:
            time.sleep(hold)
        with open(log, 'a') as f: f.write(json.dumps({'job': name, 'event': 'end', 't': time.time()}) + '\\n')
""")


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root = Path(self.tmp.name)
        env = mock.patch.dict(os.environ, CLEAN_ENV); env.start(); self.addCleanup(env.stop)

    def waiter(self, name, priority=0, limit=1, hold=.6, created='2026-12-15T10:00:00', budget=None, need=None):
        memory = [] if budget is None else [str(budget), str(need)]
        proc = subprocess.Popen([sys.executable, '-c', WAITER, str(ROOT), str(self.root), name, str(priority), str(limit), str(hold), created, *memory])
        self.addCleanup(self.stop, proc)   # a failed test must not leave waiters running into the next one's queue
        return proc

    @staticmethod
    def stop(proc):
        if proc.poll() is None:
            proc.kill()
        proc.wait(30)

    def log(self):
        return [json.loads(line) for line in (self.root / 'log.jsonl').read_text().splitlines()]

    def wait_started(self, name):
        end = time.monotonic() + 30
        while not (self.root / 'log.jsonl').is_file() or not any(e['job'] == name and e['event'] == 'start' for e in self.log()):
            self.assertLess(time.monotonic(), end); time.sleep(.05)

    def release(self, name):
        (self.root / ('release-' + name)).touch()

    def wait_for(self, pattern, count):
        end = time.monotonic() + 30
        while len(list((self.root / '.openkatana/queue').glob(pattern))) < count:
            self.assertLess(time.monotonic(), end); time.sleep(.05)

    def test_options(self):
        from openkatana.render_queue import options
        self.assertEqual(options(), {})
        self.assertEqual(options(max_parallel=2), {'priority': 0, 'max_parallel': 2})
        with mock.patch.dict(os.environ, {'OPENKATANA_MAX_RENDERS': '3'}):
            self.assertEqual(options(priority=5), {'priority': 5, 'max_parallel': 3})
        for kw, error in (({'priority': 5}, 'give max_parallel'), ({'max_parallel': 0}, 'max_parallel'),
                          ({'max_parallel': True}, 'max_parallel'), ({'max_parallel': 1, 'priority': 101}, 'priority')):
            with self.subTest(kw), self.assertRaisesRegex(ContractError, error):
                options(**kw)
        with mock.patch.dict(os.environ, {'OPENKATANA_MAX_RENDERS': 'two'}), self.assertRaisesRegex(ContractError, 'OPENKATANA_MAX_RENDERS'):
            options()

    def test_one_at_a_time_highest_priority_first_then_oldest(self):
        holder = self.waiter('holder', hold=-1)
        self.wait_started('holder')
        low = self.waiter('low', priority=-5, created='2026-12-15T09:00:00')
        old = self.waiter('old', priority=5, created='2026-12-15T09:00:00')
        new = self.waiter('new', priority=5, created='2026-12-15T11:00:00')
        self.wait_for('*.ticket', 3); self.release('holder')
        self.assertEqual([p.wait(60) for p in (holder, low, old, new)], [0, 0, 0, 0])
        starts = [e['job'] for e in self.log() if e['event'] == 'start']
        self.assertEqual(starts, ['holder', 'old', 'new', 'low'])
        events = sorted(self.log(), key=lambda e: e['t']); running = 0
        for e in events:
            running += 1 if e['event'] == 'start' else -1
            self.assertLessEqual(running, 1)

    def test_two_at_a_time(self):
        procs = [self.waiter(n, limit=2, hold=1) for n in 'abcd']
        self.assertEqual([p.wait(60) for p in procs], [0] * 4)
        events = sorted(self.log(), key=lambda e: e['t']); running = peak = 0
        for e in events:
            running += 1 if e['event'] == 'start' else -1; peak = max(peak, running)
        self.assertEqual(peak, 2)

    def test_the_memory_budget_holds_a_job_until_the_others_leave_room(self):
        needs = {'big': 3, 'mid': 2, 'small': 1}
        big = self.waiter('big', limit=32, hold=-1, budget=4, need=3)
        self.wait_for('slot-*.json', 1)
        mid = self.waiter('mid', limit=32, hold=2.5, budget=4, need=2, created='2026-12-15T10:00:01')
        self.wait_for('*.ticket', 1)   # mid waits first: started together, small could reach the queue before mid does
        small = self.waiter('small', limit=32, hold=1.0, budget=4, need=1, created='2026-12-15T10:00:02')
        self.wait_for('*.ticket', 2); self.release('big')
        self.assertEqual([p.wait(60) for p in (big, mid, small)], [0, 0, 0])
        events = sorted(self.log(), key=lambda e: e['t']); running = {}
        for e in events:
            if e['event'] == 'start':
                running[e['job']] = needs[e['job']]
            else:
                running.pop(e['job'])
            self.assertLessEqual(sum(running.values()), 4, events)
        starts = [e['job'] for e in events if e['event'] == 'start']
        self.assertEqual(starts, ['big', 'mid', 'small'])   # small would fit beside big, but does not jump the queue
        t = {(e['job'], e['event']): e['t'] for e in events}
        self.assertGreaterEqual(t['mid', 'start'], t['big', 'end'])
        self.assertLess(t['small', 'start'], t['mid', 'end'])   # mid and small fit together
        self.assertEqual(list((self.root / '.openkatana/queue').glob('slot-*.json')), [])

    def test_a_job_over_the_budget_still_runs_when_alone(self):
        self.assertEqual(self.waiter('huge', limit=32, hold=.1, budget=2, need=10).wait(30), 0)
        self.assertEqual([e['event'] for e in self.log()], ['start', 'end'])

    def test_memory_options(self):
        from openkatana.render_queue import memory_estimate_gb, options
        self.assertEqual(options(max_memory_gb=8), {'priority': 0, 'max_parallel': 32, 'max_memory_gb': 8.0})
        with mock.patch.dict(os.environ, {'OPENKATANA_RENDER_MEMORY_GB': '12.5'}):
            self.assertEqual(options(max_parallel=2)['max_memory_gb'], 12.5)
        for value in (0, .1, 5000, True, 'lots'):
            with self.subTest(value), self.assertRaisesRegex(ContractError, 'max_memory_gb'):
                options(max_memory_gb=value)
        with mock.patch.dict(os.environ, {'OPENKATANA_RENDER_MEMORY_GB': 'lots'}), self.assertRaisesRegex(ContractError, 'OPENKATANA_RENDER_MEMORY_GB'):
            options()
        # Peak private memory of the render process tree measured on Windows 11 with Chrome (GB): the estimate stays
        # within 0.6 GB above and never more than 0.1 GB below each measurement.
        measured = {((1280, 720), 1): 1.889, ((1280, 720), 2): 2.427, ((1920, 1080), 1): 2.915, ((1920, 1080), 2): 3.415,
                    ((1080, 1920), 1): 2.842, ((1080, 1920), 3): 4.937}
        for ((w, h), workers), gb in measured.items():
            with self.subTest(w=w, h=h, workers=workers):
                self.assertLess(abs(memory_estimate_gb({'w': w, 'h': h}, workers) - gb - .25), .35)

    def test_a_ticket_left_by_a_crashed_worker_does_not_block_the_queue(self):
        queue = self.root / '.openkatana/queue'; queue.mkdir(parents=True)
        dead = subprocess.Popen([sys.executable, '-c', 'pass']); dead.wait()
        (queue / '000-00000000000000000000-dead.ticket').write_text(json.dumps({'pid': dead.pid, 'job': 'dead'}))
        self.assertEqual(self.waiter('alive', hold=.1).wait(30), 0)
        self.assertEqual([e['job'] for e in self.log()], ['alive', 'alive'])
        self.assertEqual(list(queue.glob('*.ticket')), [])


class QueuedJobTests(ProjectCase):
    def test_a_job_records_its_queue_and_reports_its_place(self):
        from openkatana import jobs
        from openkatana.render import write_json
        with mock.patch('subprocess.Popen') as popen:
            popen.return_value.pid = os.getpid()
            job = jobs.start(self.root, 'queued', {'max_parallel': 1, 'priority': 3})
            self.assertEqual(job['queue'], {'priority': 3, 'max_parallel': 1})
            write_json(jobs.folder(self.root, job['id']) / 'queued.json', {'position': 2})
            self.assertEqual((jobs.status(self.root, job['id'])['state'], jobs.status(self.root, job['id'])['queue_position']), ('queued', 2))
            self.assertEqual(jobs.start(self.root, 'queued', {'max_parallel': 1})['id'], job['id'])
            with self.assertRaisesRegex(ContractError, 'priority: 3 recorded, 4 given'):
                jobs.start(self.root, 'queued', {'priority': 4, 'max_parallel': 1})
            with mock.patch.dict(os.environ, {'OPENKATANA_MAX_RENDERS': '2'}):
                self.assertEqual(jobs.start(self.root, 'from-env')['queue'], {'priority': 0, 'max_parallel': 2})
            self.assertNotIn('queue', jobs.start(self.root, 'not-queued'))
            from openkatana.render_queue import memory_estimate_gb
            budget = jobs.start(self.root, 'budget', {'max_memory_gb': 6, 'workers': 2})
            canvas = json.loads((self.root / f"timeline-{budget['id']}.json").read_text())['canvas']
            self.assertEqual(budget['queue'], {'priority': 0, 'max_parallel': 32, 'max_memory_gb': 6.0,
                                               'memory_gb': memory_estimate_gb(canvas, min(2, canvas['frames']))})
            write_json(jobs.folder(self.root, budget['id']) / 'queued.json', {'position': 1, 'reason': 'memory'})
            self.assertEqual(jobs.status(self.root, budget['id'])['queue_reason'], 'memory')
        # a worker that died while it waited leaves queued.json behind: the job is interrupted, not queued forever
        dead = subprocess.Popen([sys.executable, '-c', 'pass']); dead.wait()
        write_json(jobs.folder(self.root, job['id']) / 'process.json', {'pid': dead.pid})
        self.assertEqual(jobs.status(self.root, job['id'])['state'], 'interrupted')


if __name__ == '__main__':
    unittest.main()
