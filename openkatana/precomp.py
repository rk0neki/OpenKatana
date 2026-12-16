"""Nested timelines (pre-comps): an overlay of type "comp" plays another timeline file of the project as a layer.

  {"type": "comp", "timeline": "comps/title.json", "f0", "f1", "src" | "srcf", "speed", "fps", "loop", "blend",
   "opacity", "fit", "transform", "mask", "matte"}

Before a render or preview the comp is rendered on its own, with the same engine, into
.openkatana/cache/comps/<key>/ and the overlay then plays those frames like a clip. The key is the comp's normalized
timeline; the cached frames are used again only while every input listed in the comp render's input manifest, and
OpenKatana's own code, still match. Comps may contain comps, up to DEPTH levels, never themselves. A comp's sound is
not mixed: put sound in the main timeline. A comp's picture is opaque (every timeline covers its frame), so use a
mask, a matte, a blend mode or a transform to let the picture underneath show."""
import contextvars
import hashlib
import json
import shutil
from pathlib import Path

from .contracts import ContractError, local_path

DEPTH = 4
BUILD_WAIT = 1800   # seconds a preview or render waits while another process renders the same comp
_stack = contextvars.ContextVar('openkatana_comp_stack', default=())


def _path(src, where):
    if not isinstance(src, str) or not src.endswith('.json') or src.startswith(('/', '\\')) or '..' in src.replace('\\', '/').split('/'):
        raise ContractError(f'{where}.timeline: a .json timeline file inside the project (a relative path)')


def items(edit):
    return [(i, o) for i, o in enumerate(edit.get('overlays') or []) if isinstance(o, dict) and o.get('type') == 'comp']


def load(root, src, where):
    """The comp's canonical timeline, validated (with its own comps) against the project."""
    from .contracts import validate
    from .native import normalize
    _path(src, where)
    stack = _stack.get()
    key = src.replace('\\', '/')
    if key in stack:
        raise ContractError(f'{where}.timeline: {src} contains itself ({" -> ".join(stack + (key,))})')
    if len(stack) >= DEPTH:
        raise ContractError(f'{where}.timeline: comps nest at most {DEPTH} deep')
    path = local_path(root, src)
    if not path.is_file():
        raise ContractError(f'{where}.timeline: {src} is not in the project')
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except ValueError as e:
        raise ContractError(f'{where}.timeline: {src} is not JSON ({e})') from None
    token = _stack.set(stack + (key,))
    try:
        try:
            return validate(normalize(raw, root), root)
        except ContractError as e:
            raise ContractError(f'{where}.timeline ({src}): {e}') from None
    finally:
        _stack.reset(token)


def check(edit, root):
    for i, o in items(edit):
        where = f'overlays[{i}]'
        _path(o.get('timeline'), where)
        if root is not None:
            load(root, o['timeline'], where)


def _implementation():
    package = Path(__file__).parent
    h = hashlib.sha256()
    for p in sorted(package.rglob('*')):
        if p.suffix in ('.py', '.js', '.html') and p.is_file():
            h.update(p.relative_to(package).as_posix().encode()); h.update(p.read_bytes())
    return h.hexdigest()


def _stats(root, manifest):
    """{input path: [size, modification time in ns]} of a comp's inputs (timeline.json is the cache's own copy)."""
    out = {}
    for rel in manifest:
        if rel != 'timeline.json':
            s = local_path(root, rel).stat(); out[rel] = [s.st_size, s.st_mtime_ns]
    return out


def _fresh(root, folder, implementation, quick=False):
    """Whether the cached comp matches its inputs: every input's SHA-256 against the comp render's input manifest, or,
    with quick (previews), the size and modification time recorded with it, hashing only when those differ."""
    from .render import digest
    try:
        receipt = json.loads((folder / 'comp.json').read_text(encoding='utf-8'))
        manifest = json.loads((folder / 'render' / 'input-manifest.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    if receipt.get('implementation') != implementation:
        return False
    if quick and receipt.get('stats'):
        try:
            if _stats(root, manifest) == receipt['stats']:
                return (folder / 'render' / 'frames').is_dir()
        except (OSError, ContractError):
            return False
    for rel, sha in manifest.items():
        if rel == 'timeline.json':
            continue
        try:
            if digest(local_path(root, rel)) != sha:
                return False
        except (OSError, ContractError):
            return False
    return (folder / 'render' / 'frames').is_dir()


def attach(edit, root, implementation=None, quick=False):
    """A copy of the timeline whose comp overlays are clip overlays over the comps' rendered frames (rendering any
    that are missing or stale), and {comp timeline path: cache folder} for the input manifest. quick (previews only)
    trusts unchanged sizes and modification times instead of hashing every input; renders always hash."""
    found = items(edit)
    if not found:
        return edit, {}
    from .render import render
    out = json.loads(json.dumps(edit)); used = {}
    implementation = implementation or _implementation()
    for i, o in found:
        sub = load(root, o['timeline'], f'overlays[{i}]')
        key = hashlib.sha256(json.dumps(sub, sort_keys=True).encode()).hexdigest()[:20]
        folder = root / '.openkatana' / 'cache' / 'comps' / key
        if not _fresh(root, folder, implementation, quick):
            # One builder per comp across Studio, the CLI and job workers; the others wait, then use its frames.
            # Comps nest without cycles, so these locks are always taken outer comp first.
            from .locks import exclusive, lock_file
            with exclusive(lock_file(root, f'comp-{key}'), f'Composition {o["timeline"]} is still being rendered by '
                           'another OpenKatana process; try again when it finishes', wait=BUILD_WAIT):
                if not _fresh(root, folder, implementation, quick):
                    shutil.rmtree(folder, ignore_errors=True); folder.mkdir(parents=True)
                    sub = {k: v for k, v in sub.items() if k != 'audio'}   # a comp's sound is not mixed
                    (folder / 'timeline.json').write_text(json.dumps(sub), encoding='utf-8')
                    token = _stack.set(_stack.get() + (o['timeline'].replace('\\', '/'),))
                    try:
                        render(folder / 'timeline.json', folder / 'render', stream=False, root=root)
                    finally:
                        _stack.reset(token)
                    manifest = json.loads((folder / 'render' / 'input-manifest.json').read_text(encoding='utf-8'))
                    (folder / 'comp.json').write_text(json.dumps({'timeline': o['timeline'], 'implementation': implementation,
                                                                  'stats': _stats(root, manifest)}), encoding='utf-8')
        c = sub['canvas']; clip_id = f'comp-{key}'
        out['clips'][clip_id] = {'frames_dir': (folder / 'render' / 'frames').relative_to(root).as_posix(), 'n': c['frames'],
                                 'fps': c['fps'], 'w': c['w'], 'h': c['h'], 'pattern': '%05d.png'}
        layer = {k: v for k, v in o.items() if k != 'timeline'}
        out['overlays'][i] = {**layer, 'type': 'clip', 'clip': clip_id, 'blend': o.get('blend', 'normal')}
        used[o['timeline']] = folder
    return out, used
