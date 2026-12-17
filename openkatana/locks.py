"""Cross-process locks for project writes: Studio, the CLI, MCP and job workers are separate processes.

A lock is an operating-system lock on a file under <project>/.openkatana/locks/ that is never deleted, so the system
releases it when its holder exits, crashes included, and no lock is ever left behind or taken over. OpenKatana 0.1.3
marked a timeline or composition save with a file created next to it instead (`timeline.json.lock`). While holding the
operating-system lock, a writer also creates that marker, so a 0.1.3 program running at the same time still sees the
save in progress, and it waits for a 0.1.3 program's marker. A marker that 0.1.3 left behind after a crash is removed
once it is older than STALE_SECONDS; only the holder of the operating-system lock removes markers."""
import errno
import json
import os
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .contracts import ContractError

WAIT_SECONDS = 15        # how long a writer waits for another writer
STALE_SECONDS = 60       # an ownerless 0.1.3 marker older than this was left behind by a crash

_threads = {}            # lock file -> threading.Lock: POSIX flock does not exclude threads sharing one descriptor table
_threads_guard = threading.Lock()


def lock_file(root, name: str) -> Path:
    """The never-deleted file that `exclusive` locks for `name` in a project."""
    return Path(root) / '.openkatana' / 'locks' / f'{name}.lock'


def alive(pid):
    """True if the process runs, False if it is gone, None if that cannot be told (no permission)."""
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]; kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle: return None if ctypes.get_last_error() == 5 else False
        try:
            code = wintypes.DWORD()
            return code.value == 259 if kernel.GetExitCodeProcess(handle, ctypes.byref(code)) else None
        finally: kernel.CloseHandle(handle)
    try: os.kill(pid, 0); return True
    except ProcessLookupError: return False
    except PermissionError: return None


def _read(path: Path):
    """(text, mtime) of a marker, or None while it is missing, being written or being removed."""
    try:
        return path.read_text(encoding='utf-8'), path.stat().st_mtime
    except OSError:
        return None


def abandoned(seen) -> bool:
    """A marker whose owner process has exited, or an ownerless marker (0.1.3 writes an empty one) older than
    STALE_SECONDS."""
    text, mtime = seen
    try:
        pid = json.loads(text)['pid']
    except (ValueError, KeyError, TypeError):
        return time.time() - mtime > STALE_SECONDS
    return isinstance(pid, int) and alive(pid) is False


def _remove(path: Path):
    # Windows refuses to delete a file another process has open; readers hold a marker only for an instant.
    for _ in range(100):
        try:
            path.unlink(); return
        except FileNotFoundError:
            return
        except PermissionError:
            time.sleep(.01)
    path.unlink(missing_ok=True)


# What a non-blocking lock attempt reports when another process holds the lock: EACCES on Windows (and some Unix
# systems), EWOULDBLOCK/EAGAIN on others; Windows can also report EDEADLOCK. Any other error is a real failure.
_BUSY = {errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK} | {getattr(errno, n) for n in ('EDEADLK', 'EDEADLOCK') if hasattr(errno, n)}


def _try_lock(handle) -> bool:
    """Take the lock on handle without waiting: True when taken, False when another holder has it. Other errors (a bad
    handle, no lock support on the file system) are raised rather than read as busy, which would wait out the timeout."""
    try:
        if os.name == 'nt':
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError as e:
        if e.errno in _BUSY:
            return False
        raise


def _unlock(handle):
    if os.name == 'nt':
        import msvcrt
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _take_marker(marker: Path, busy: str, deadline: float) -> str:
    """Create the 0.1.3-compatible marker; called only while holding the operating-system lock."""
    token = uuid.uuid4().hex
    while True:
        try:
            fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            seen = _read(marker)
            if seen is not None and abandoned(seen):
                _remove(marker)   # no other new-version writer can be here, and a 0.1.3 writer cannot create it meanwhile
                continue
            if time.monotonic() >= deadline:
                raise ContractError(busy) from None
            time.sleep(.05)
            continue
        except PermissionError:   # Windows: the previous marker is being deleted right now
            if time.monotonic() >= deadline:
                raise ContractError(busy) from None
            time.sleep(.01)
            continue
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(json.dumps({'pid': os.getpid(), 'at': time.time(), 'token': token}))
        return token


def _drop_marker(marker: Path, token: str):
    seen = _read(marker)
    if seen is not None and token in seen[0]:
        _remove(marker)


@contextmanager
def exclusive(held: Path, busy: str, wait: float | None = None, legacy: Path | None = None):
    """Hold the operating-system lock on `held` for one read-modify-write, and the 0.1.3 marker `legacy` if given.
    Waits for another holder up to WAIT_SECONDS (or `wait`), then raises ContractError(busy). Not reentrant: never
    nest two holds of the same lock, and take different locks in one fixed order."""
    deadline = time.monotonic() + (WAIT_SECONDS if wait is None else wait)
    held = Path(held)
    held.parent.mkdir(parents=True, exist_ok=True)
    with _threads_guard:
        local = _threads.setdefault(str(held.resolve()), threading.Lock())
    if not local.acquire(timeout=max(0.0, deadline - time.monotonic())):
        raise ContractError(busy)
    try:
        with open(held, 'a+b') as handle:
            while not _try_lock(handle):
                if time.monotonic() >= deadline:
                    raise ContractError(busy)
                time.sleep(.05)
            try:
                token = _take_marker(legacy, busy, deadline) if legacy is not None else None
                try:
                    yield
                finally:
                    if token is not None:
                        _drop_marker(legacy, token)
            finally:
                _unlock(handle)
    finally:
        local.release()
