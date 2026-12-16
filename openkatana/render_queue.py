"""A render queue for jobs that ask for one: such a job renders only while fewer than `max_parallel` queued jobs are
rendering, waiting its turn by priority (higher first), then by start time (older first).

The queue is a folder: <project>/.openkatana/queue, or the folder OPENKATANA_QUEUE_DIR names (one folder shared by
several projects makes the limit machine-wide). A waiting job leaves a ticket file there; a rendering job holds an
operating-system lock on one of the slot files, which the system releases when the worker exits, crash included.
Only the first ticket in order may take a slot, so jobs start in order. Tickets of workers that are gone are removed.
Jobs without max_parallel do not use the queue and start at once, as before.

A memory budget (max_memory_gb, or OPENKATANA_RENDER_MEMORY_GB) also holds a job back while the jobs rendering from
the same queue folder are estimated to need more than the budget with it. Each job's estimate (memory_estimate_gb, from
its canvas size and worker count) is written beside the slot it holds. A job always starts when nothing else renders,
even if its estimate alone is over the budget, so nothing waits forever. The estimate is not a measurement of the
running job: the budget limits what starts, it does not stop a render that grows past it."""
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

from .contracts import ContractError
from .locks import _try_lock, _unlock, alive

SLOTS = 32
PRIORITIES = (-100, 100)
MEMORY_GB = (.5, 4096)
# Calibration for memory_estimate_gb, fitted to peak private memory of the whole render process tree (worker, Chrome
# browsers, FFmpeg) measured on Windows 11 with Chrome: 720p and 1080p plates with two effects at 1 and 2 workers, and
# the 1080x1920 bench timeline at 1 and 3 workers (docs/RENDERING.md, "Render queue"). The worker and encoder take a
# fixed part and a part per megapixel of canvas; so does each browser.
BASE_GB, BASE_PER_MP = .57, .62
BROWSER_GB, BROWSER_PER_MP = .5, .27


def memory_estimate_gb(canvas: dict, workers: int) -> float:
    """Estimated peak memory of one render, in GB: the worker and encoder, plus each browser at this canvas size."""
    mp = canvas['w'] * canvas['h'] / 1e6
    return round(BASE_GB + BASE_PER_MP * mp + workers * (BROWSER_GB + BROWSER_PER_MP * mp), 2)


def folder(root) -> Path:
    shared = os.environ.get('OPENKATANA_QUEUE_DIR', '').strip()
    return Path(shared) if shared else Path(root) / '.openkatana' / 'queue'


def options(priority=None, max_parallel=None, queue_dir=None, max_memory_gb=None) -> dict:
    """Validate the queue options a job records ({} when the job does not queue). OPENKATANA_MAX_RENDERS fills
    max_parallel and OPENKATANA_RENDER_MEMORY_GB fills max_memory_gb when they are not given; a memory budget without
    max_parallel queues with up to 32 renders at once."""
    if max_memory_gb is None and os.environ.get('OPENKATANA_RENDER_MEMORY_GB', '').strip():
        text = os.environ['OPENKATANA_RENDER_MEMORY_GB'].strip()
        try:
            max_memory_gb = float(text)
        except ValueError:
            raise ContractError('OPENKATANA_RENDER_MEMORY_GB must be a number of gigabytes from 0.5 to 4096') from None
    if max_memory_gb is not None:
        if isinstance(max_memory_gb, bool) or not isinstance(max_memory_gb, (int, float)) or not MEMORY_GB[0] <= max_memory_gb <= MEMORY_GB[1]:
            raise ContractError('max_memory_gb must be a number of gigabytes from 0.5 to 4096')
    if max_parallel is None and os.environ.get('OPENKATANA_MAX_RENDERS', '').strip():
        text = os.environ['OPENKATANA_MAX_RENDERS'].strip()
        if not text.isdigit():
            raise ContractError('OPENKATANA_MAX_RENDERS must be a whole number from 1 to 32')
        max_parallel = int(text)
    if max_parallel is None and max_memory_gb is not None:
        max_parallel = SLOTS
    if max_parallel is None:
        if priority is not None:
            raise ContractError('priority orders the render queue; give max_parallel (or OPENKATANA_MAX_RENDERS) too')
        return {}
    if isinstance(max_parallel, bool) or not isinstance(max_parallel, int) or not 1 <= max_parallel <= SLOTS:
        raise ContractError(f'max_parallel must be a whole number from 1 to {SLOTS}')
    priority = 0 if priority is None else priority
    if isinstance(priority, bool) or not isinstance(priority, int) or not PRIORITIES[0] <= priority <= PRIORITIES[1]:
        raise ContractError('priority must be a whole number from -100 to 100 (higher renders first)')
    out = {'priority': priority, 'max_parallel': max_parallel}
    if max_memory_gb is not None:
        out['max_memory_gb'] = float(max_memory_gb)
    if queue_dir is not None:   # set by render_batch so a batch's projects share one queue
        if not isinstance(queue_dir, str) or not Path(queue_dir).is_absolute():
            raise ContractError('queue_dir must be an absolute folder')
        out['queue_dir'] = queue_dir
    return out


def _ticket_name(priority, created_at, job_id):
    order = ''.join(ch for ch in created_at if ch.isdigit())[:20].ljust(20, '0')
    return f'{PRIORITIES[1] - priority:03d}-{order}-{job_id}.ticket'


def _tickets(queue: Path) -> list:
    """Tickets in queue order, without those whose worker has exited."""
    live = []
    for path in sorted(queue.glob('*.ticket')):
        try:
            pid = json.loads(path.read_text(encoding='utf-8'))['pid']
        except (OSError, ValueError, KeyError):
            continue   # being written, or already removed
        if alive(pid) is False:
            path.unlink(missing_ok=True)
        else:
            live.append(path)
    return live


def _held_memory(queue: Path, k: int, unknown: float) -> float:
    """The estimate a rendering job wrote beside slot k; `unknown` when it has not written one yet."""
    try:
        return float(json.loads((queue / f'slot-{k:02d}.json').read_text(encoding='utf-8'))['memory_gb'])
    except (OSError, ValueError, KeyError, TypeError):
        return unknown


def _free_slot(queue: Path, limit: int, need: float = 0, budget=None):
    """(open handle locked on a free slot or None, its index, slots held by rendering jobs, why it waits or None).
    None when `limit` slots are held, or when the held jobs' estimates plus `need` exceed `budget` (unless none is held)."""
    held, free, index, memory = 0, None, None, 0.0
    for k in range(SLOTS):
        handle = open(queue / f'slot-{k:02d}.lock', 'a+b')
        if _try_lock(handle):
            if free is None:
                free, index = handle, k
                continue
            _unlock(handle)
        else:
            held += 1
            if budget is not None:
                memory += _held_memory(queue, k, need)
        handle.close()
    reason = None
    if held >= limit:
        reason = 'slots'
    elif budget is not None and held and memory + need > budget:
        reason = 'memory'
    if reason and free is not None:
        _unlock(free); free.close(); free = None
    return free, index, held, reason


@contextmanager
def turn(root, job_id, created_at, queue_options, waiting=None, poll=.25):
    """Hold a render slot for the body. `waiting(position, reason)` is called while the job waits (1 = next; reason
    'order' behind other tickets, 'slots' at max_parallel, 'memory' over the memory budget)."""
    if not queue_options:
        yield
        return
    queue = Path(queue_options['queue_dir']) if queue_options.get('queue_dir') else folder(root)
    queue.mkdir(parents=True, exist_ok=True)
    ticket = queue / _ticket_name(queue_options['priority'], created_at, job_id)
    temp = ticket.with_suffix('.tmp')
    temp.write_text(json.dumps({'pid': os.getpid(), 'job': job_id, 'project': str(root)}), encoding='utf-8')
    os.replace(temp, ticket)
    slot = index = told = None
    need = queue_options.get('memory_gb', 0); budget = queue_options.get('max_memory_gb')
    try:
        while True:
            tickets = _tickets(queue)
            position = tickets.index(ticket) + 1 if ticket in tickets else 1
            reason = 'order'
            if position == 1:
                slot, index, _held, reason = _free_slot(queue, queue_options['max_parallel'], need, budget)
                if slot is not None:
                    break
            if waiting and (position, reason) != told:
                waiting(position, reason); told = (position, reason)
            time.sleep(poll)
        if budget is not None:
            note = queue / f'slot-{index:02d}.json'
            note.with_suffix('.tmp').write_text(json.dumps({'memory_gb': need, 'job': job_id, 'pid': os.getpid()}), encoding='utf-8')
            os.replace(note.with_suffix('.tmp'), note)
        ticket.unlink(missing_ok=True)
        yield
    finally:
        ticket.unlink(missing_ok=True)
        if slot is not None:
            if budget is not None:
                (queue / f'slot-{index:02d}.json').unlink(missing_ok=True)
            _unlock(slot); slot.close()
