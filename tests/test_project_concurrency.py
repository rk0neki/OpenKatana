"""Several writers on one project: Studio, the CLI, MCP and job workers each run in their own process."""
import json
import multiprocessing as mp
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image


def _import_many(project, images, barrier):
    from openkatana import projects
    barrier.wait()
    for image in images:
        projects.import_asset(Path(project), Path(image))


def _dead_pid():
    process = subprocess.Popen([sys.executable, '-c', 'pass'])
    process.wait()
    return process.pid


def _count_under_lock(root, rounds, barrier):
    """Read-modify-write a counter under the timeline lock (with its 0.1.3 marker), `rounds` times."""
    from openkatana import locks
    root = Path(root); counter = root / 'counter.txt'
    barrier.wait()
    for _ in range(rounds):
        with locks.exclusive(locks.lock_file(root, 'timeline.json'), 'busy', wait=60, legacy=root / 'timeline.json.lock'):
            value = int(counter.read_text()) if counter.exists() else 0
            time.sleep(.002)
            counter.write_text(str(value + 1))


def _hold_and_crash(root, ready):
    from openkatana import locks
    root = Path(root)
    with locks.exclusive(locks.lock_file(root, 'timeline.json'), 'busy', legacy=root / 'timeline.json.lock'):
        ready.set()
        time.sleep(.5)
        os._exit(3)   # a crash: no finally, no clean-up


def _record_previews(root, start, barrier):
    from openkatana import gates
    barrier.wait()
    for i in range(start, start + 10):
        gates.record_preview(Path(root), f'rev{i}', [0])


class ProjectConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        from openkatana import projects
        self.root = self.base / 'project'
        projects.create(self.root, 'concurrency')

    def image(self, name, colour=(200, 30, 30)):
        path = self.base / name
        Image.new('RGB', (64, 36), colour).save(path)
        return path

    def test_two_processes_importing_at_once_keep_every_asset(self):
        images = [str(self.image(f'img{i}.png', (i * 20, 40, 90))) for i in range(12)]
        barrier = mp.Barrier(2)
        workers = [mp.Process(target=_import_many, args=(str(self.root), part, barrier)) for part in (images[:6], images[6:])]
        for w in workers: w.start()
        for w in workers: w.join(120)
        self.assertEqual([w.exitcode for w in workers], [0, 0])
        assets = json.loads((self.root / 'project.json').read_text(encoding='utf-8'))['assets']
        self.assertEqual(len(assets), 12)
        self.assertEqual(len({a['id'] for a in assets}), 12)

    def test_threads_writing_one_json_file_never_collide_on_the_temporary_file(self):
        from openkatana.render import write_json
        target = self.base / 'shared.json'
        errors = []
        def writer(k):
            try:
                for i in range(40): write_json(target, {'writer': k, 'i': i})
            except Exception as e:   # PermissionError/FileNotFoundError from a shared temporary name
                errors.append(e)
        threads = [threading.Thread(target=writer, args=(k,)) for k in range(4)]
        for t in threads: t.start()
        for t in threads: t.join()
        self.assertEqual(errors, [])
        self.assertIn(json.loads(target.read_text(encoding='utf-8'))['writer'], range(4))

    def test_reading_a_json_file_while_it_is_replaced_never_fails(self):
        # On Windows a plain open fails with PermissionError while another thread renames a new copy over the file.
        from openkatana.render import read_json, write_json
        target = self.base / 'project.json'; write_json(target, {'n': 0})
        stop, errors, reads = time.monotonic() + 2, [], [0]
        def writer():
            i = 0
            while time.monotonic() < stop:
                i += 1; write_json(target, {'n': i, 'pad': 'x' * 2000})
        def reader():
            while time.monotonic() < stop:
                try:
                    read_json(target); reads[0] += 1
                except Exception as e:
                    errors.append(e)
        threads = [threading.Thread(target=writer)] + [threading.Thread(target=reader) for _ in range(2)]
        for th in threads: th.start()
        for th in threads: th.join(30)
        self.assertEqual(errors, [])
        self.assertGreater(reads[0], 100)

    def planned(self):
        from openkatana import projects
        asset = projects.import_asset(self.root, self.image('still.png'))
        return projects.plan(self.root, [asset['id']], seconds=.5, width=64, height=36)['timeline']

    def test_a_save_lock_left_by_a_dead_process_is_recovered(self):
        from openkatana import projects
        edit = self.planned()
        (self.root / 'timeline.json.lock').write_text(json.dumps({'pid': _dead_pid(), 'at': time.time()}), encoding='utf-8')
        result = projects.save(self.root, edit, None)
        self.assertEqual(result['revision'], projects.fingerprint(edit))
        self.assertFalse((self.root / 'timeline.json.lock').exists())

    def test_an_old_empty_save_lock_from_an_earlier_version_is_recovered(self):
        from openkatana import projects
        edit = self.planned()
        lock = self.root / 'timeline.json.lock'
        lock.write_text('', encoding='utf-8')
        old = time.time() - 3600
        os.utime(lock, (old, old))
        projects.save(self.root, edit, None)
        self.assertTrue((self.root / 'timeline.json').is_file())

    def test_a_save_lock_held_by_a_live_process_still_refuses(self):
        from openkatana import locks, projects
        from openkatana.contracts import ContractError
        edit = self.planned()
        (self.root / 'timeline.json.lock').write_text(json.dumps({'pid': os.getpid(), 'at': time.time()}), encoding='utf-8')
        with mock.patch.object(locks, 'WAIT_SECONDS', .3):
            with self.assertRaisesRegex(ContractError, 'in progress'):
                projects.save(self.root, edit, None)
        self.assertFalse((self.root / 'timeline.json').exists())

    def test_two_waiters_taking_over_one_abandoned_lock_never_both_hold_it(self):
        # The race the review reproduced: both waiters find the same abandoned marker at the same moment.
        from openkatana import locks
        marker = self.root / 'timeline.json.lock'
        marker.write_text(json.dumps({'pid': _dead_pid(), 'at': 0}), encoding='utf-8')
        real_remove, barrier = locks._remove, threading.Barrier(2)
        def racing_remove(path):
            try:
                barrier.wait(1)   # only reached by both waiters if both are past the marker check at once
            except threading.BrokenBarrierError:
                pass
            if threading.current_thread().name == 'B':
                time.sleep(.05)
            real_remove(path)
        holders, peak, count = [0], [0], threading.Lock()
        def waiter():
            with locks.exclusive(locks.lock_file(self.root, 'timeline.json'), 'busy', wait=10, legacy=marker):
                with count:
                    holders[0] += 1; peak[0] = max(peak[0], holders[0])
                time.sleep(.3)
                with count:
                    holders[0] -= 1
        with mock.patch.object(locks, '_remove', racing_remove):
            threads = [threading.Thread(target=waiter, name=n) for n in 'AB']
            for th in threads: th.start()
            for th in threads: th.join(30)
        self.assertEqual(peak[0], 1)
        self.assertFalse(marker.exists())

    def test_two_processes_never_lose_an_update_and_recover_an_abandoned_marker(self):
        (self.root / 'timeline.json.lock').write_text(json.dumps({'pid': _dead_pid(), 'at': 0}), encoding='utf-8')
        barrier = mp.Barrier(2)
        workers = [mp.Process(target=_count_under_lock, args=(str(self.root), 40, barrier)) for _ in range(2)]
        for w in workers: w.start()
        for w in workers: w.join(120)
        self.assertEqual([w.exitcode for w in workers], [0, 0])
        self.assertEqual((self.root / 'counter.txt').read_text(), '80')
        self.assertFalse((self.root / 'timeline.json.lock').exists())

    def test_a_writer_that_crashes_releases_the_lock_at_once(self):
        from openkatana import locks
        ready = mp.Event()
        crasher = mp.Process(target=_hold_and_crash, args=(str(self.root), ready))
        crasher.start()
        self.assertTrue(ready.wait(60))
        crasher.join(60)
        self.assertEqual(crasher.exitcode, 3)
        # The 0.1.3 marker it left names a dead process, and the operating-system lock went with the process.
        started = time.monotonic()
        with locks.exclusive(locks.lock_file(self.root, 'timeline.json'), 'busy', wait=5, legacy=self.root / 'timeline.json.lock'):
            pass
        self.assertLess(time.monotonic() - started, 3)

    def test_every_timeout_is_the_busy_error(self):
        from openkatana import locks
        from openkatana.contracts import ContractError
        held, release = threading.Event(), threading.Event()
        def holder():
            with locks.exclusive(locks.lock_file(self.root, 'x'), 'busy'):
                held.set(); release.wait(10)
        th = threading.Thread(target=holder); th.start(); held.wait(10)
        try:
            with self.assertRaisesRegex(ContractError, '^busy$'):
                with locks.exclusive(locks.lock_file(self.root, 'x'), 'busy', wait=.2):
                    pass
        finally:
            release.set(); th.join(10)
        # Windows refusing to create the marker while the previous one is deleted, until the wait ends
        with mock.patch('os.open', side_effect=PermissionError(13, 'denied')):
            with self.assertRaisesRegex(ContractError, '^busy$'):
                with locks.exclusive(locks.lock_file(self.root, 'y'), 'busy', wait=.2, legacy=self.root / 'y.lock'):
                    pass

    def test_only_a_held_lock_reads_as_busy(self):
        """Contention errors mean another holder; any other lock error (a bad handle, a file system without locks) is
        raised instead of being waited out as busy."""
        import errno
        from openkatana import locks
        target = 'msvcrt.locking' if os.name == 'nt' else 'fcntl.flock'
        with open(self.root / 'probe.lock', 'a+b') as handle:
            for code in (errno.EACCES, errno.EAGAIN):
                with self.subTest(errno=code), mock.patch(target, side_effect=OSError(code, 'held')):
                    self.assertFalse(locks._try_lock(handle))
            with mock.patch(target, side_effect=OSError(errno.EIO, 'input/output error')), self.assertRaises(OSError):
                locks._try_lock(handle)
            self.assertTrue(locks._try_lock(handle)); locks._unlock(handle)

    def test_review_records_from_two_processes_are_all_kept(self):
        from openkatana import gates
        barrier = mp.Barrier(2)
        workers = [mp.Process(target=_record_previews, args=(str(self.root), start, barrier)) for start in (0, 100)]
        for w in workers: w.start()
        for w in workers: w.join(120)
        self.assertEqual([w.exitcode for w in workers], [0, 0])
        self.assertEqual(len(gates.load(self.root)['previewed']), 20)

    def test_composition_saves_use_the_shared_lock_and_honour_an_old_marker(self):
        from openkatana import composition, locks
        from openkatana.contracts import ContractError
        document = composition.starter(64, 36, 30, 3)
        marker = self.root / 'comp.json.lock'
        marker.write_text('', encoding='utf-8')   # a 0.1.3 save in progress (fresh, ownerless)
        with mock.patch.object(locks, 'WAIT_SECONDS', .3), self.assertRaisesRegex(ContractError, 'in progress'):
            composition.save_composition(self.root, 'comp.json', document, None)
        old = time.time() - 3600
        os.utime(marker, (old, old))   # left behind by a crash an hour ago
        saved = composition.save_composition(self.root, 'comp.json', document, None)
        self.assertEqual(saved['path'], 'comp.json')
        self.assertFalse(marker.exists())


@unittest.skipUnless(__import__('importlib').util.find_spec('mcp'), 'needs the mcp extra')
class McpReaderTests(unittest.TestCase):
    def test_read_only_tools_answer_while_a_long_tool_runs(self):
        import asyncio
        from openkatana import agent_api, mcp_server
        original = agent_api.AgentAPI.render_scene3d
        release = threading.Event()
        def slow(self, project_id: str, scene: str, preview_frames: list[int] | None = None, video: bool = True,
                 start: int | None = None, end: int | None = None, trusted_script: bool = False) -> dict:
            release.wait(30)   # runs until the reader has answered (or the test gives up)
            return {'ok': True}
        slow.__doc__ = original.__doc__
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(agent_api.AgentAPI, 'render_scene3d', slow):
            server = mcp_server.create_server(Path(tmp))
            async def main():
                long_call = asyncio.create_task(server.call_tool('render_scene3d', {'project_id': 'p', 'scene': 's.json'}))
                await asyncio.sleep(.2)
                try:
                    await asyncio.wait_for(server.call_tool('read_guide', {'topic': 'agent'}), 20)
                    answered = not long_call.done()
                except asyncio.TimeoutError:
                    answered = False
                finally:
                    release.set()
                await long_call
                return answered
            answered = asyncio.run(main())
        self.assertTrue(answered, 'a read-only tool waited for the long-running tool to finish')


if __name__ == '__main__':
    unittest.main()
