"""Review comments pinned to a frame of the edit, and optionally to a point in it ("fix the mask edge at frame 412").

Comments live in <project>/comments.json, a list written whole under the project's `comments` lock, so Studio, the CLI
and MCP agents can add and resolve them at the same time. A comment records who wrote it (`human` from Studio,
`agent` from the tool) and is never deleted: resolving it records when, by whom and an optional note."""
import uuid

from .contracts import ContractError, number
from .locks import exclusive, lock_file
from .render import read_json, write_json

FILE = 'comments.json'
MAX_COMMENTS = 2000
MAX_TEXT = 2000
AUTHORS = ('human', 'agent')


def load(root) -> list:
    path = root / FILE
    if not path.is_file():
        return []
    value = read_json(path)
    if not isinstance(value, list):
        raise ContractError(f'{FILE} must hold a list of comments')
    return value


def _text(value, where):
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
        raise ContractError(f'{where}: 1..{MAX_TEXT} characters of text')
    return value.strip()


def _frames(root):
    from . import projects
    timeline = projects.state(root).get('timeline')
    try:
        return int(timeline['canvas']['frames'])
    except (TypeError, KeyError, ValueError):
        return None


def add(root, frame, text, x=None, y=None, author='human') -> dict:
    """Pin a comment to `frame` (0-based, inside the saved edit) and, if given, the point (x, y) in 0..1."""
    from .projects import stamp
    if author not in AUTHORS:
        raise ContractError('author: human or agent')
    number(frame, 'frame', 0, 10 ** 7, integer=True)
    frames = _frames(root)
    if frames is not None and frame >= frames:
        raise ContractError(f'frame: the edit has {frames} frames (0..{frames - 1})')
    if (x is None) != (y is None):
        raise ContractError('x and y go together (a point in 0..1), or neither')
    comment = {'id': uuid.uuid4().hex[:12], 'frame': frame, 'text': _text(text, 'text'), 'author': author,
               'created_at': stamp(), 'resolved': False}
    if x is not None:
        number(x, 'x', 0, 1); number(y, 'y', 0, 1)
        comment.update(x=round(float(x), 4), y=round(float(y), 4))
    with exclusive(lock_file(root, 'comments'), 'Comments are being written by another program; retry in a moment'):
        items = load(root)
        if len(items) >= MAX_COMMENTS:
            raise ContractError(f'At most {MAX_COMMENTS} comments; resolve and archive older ones first')
        items.append(comment)
        write_json(root / FILE, items)
    return comment


def resolve(root, comment_id, note='', author='human') -> dict:
    """Mark a comment resolved, with who resolved it and an optional note. Resolving twice is refused."""
    from .projects import stamp
    if author not in AUTHORS:
        raise ContractError('author: human or agent')
    if note and len(note) > MAX_TEXT:
        raise ContractError(f'note: at most {MAX_TEXT} characters')
    with exclusive(lock_file(root, 'comments'), 'Comments are being written by another program; retry in a moment'):
        items = load(root)
        for comment in items:
            if comment.get('id') == comment_id:
                if comment.get('resolved'):
                    raise ContractError('That comment is already resolved')
                comment.update(resolved=True, resolved_at=stamp(), resolved_by=author)
                if note:
                    comment['resolution'] = note.strip()
                write_json(root / FILE, items)
                return comment
    raise ContractError('Unknown comment id')


def listing(root, include_resolved=False, frame=None) -> list:
    """Comments in frame order, open ones only unless include_resolved; with frame, only that frame's."""
    items = [c for c in load(root) if include_resolved or not c.get('resolved')]
    if frame is not None:
        items = [c for c in items if c.get('frame') == frame]
    return sorted(items, key=lambda c: (c.get('frame', 0), c.get('created_at', '')))
