"""Preview proxies: smaller JPEG copies of a clip's frames for Studio's preview. Renders never use them.

A proxy folder is .openkatana/proxies/<key>/ with one %05d.jpg per source frame, at most MAX_SIDE pixels on the long
side. The key covers the clip's folder, pattern, frame count and every frame file's size and modification time, so a
changed or replaced frame gets a new proxy instead of a stale one. The engine draws a clip's frames at the clip's own
size (clip w and h), so a smaller picture is scaled up in place; masks keep their full frames."""
import hashlib
import json
from pathlib import Path

from .contracts import ContractError, local_path

MAX_SIDE = 540
QUALITY = 85


def _frames(root, clip):
    pattern = clip.get('pattern', '%05d.png')
    return [local_path(root, str(Path(clip['frames_dir']) / (pattern % i))) for i in range(clip['n'])]


def key(root, clip, max_side=MAX_SIDE):
    h = hashlib.sha256(json.dumps([clip['frames_dir'], clip.get('pattern', '%05d.png'), clip['n'], max_side]).encode())
    for p in _frames(root, clip):
        try:
            s = p.stat(); h.update(f'{s.st_size}:{s.st_mtime_ns};'.encode())
        except OSError:
            h.update(b'missing;')
    return h.hexdigest()[:20]


def needed(clip, max_side=MAX_SIDE):
    return max(clip['w'], clip['h']) > max_side * 1.25


def folder(root, clip, max_side=MAX_SIDE):
    return root / '.openkatana' / 'proxies' / key(root, clip, max_side)


def make(root, clip, max_side=MAX_SIDE):
    """Write the clip's proxy frames (if missing) and return the folder."""
    from PIL import Image
    out = folder(root, clip, max_side)
    if (out / 'done.json').is_file():
        return out
    out.mkdir(parents=True, exist_ok=True)
    scale = max_side / max(clip['w'], clip['h'])
    size = (max(1, round(clip['w'] * scale)), max(1, round(clip['h'] * scale)))
    for i, src in enumerate(_frames(root, clip)):
        if not src.is_file():
            raise ContractError(f'Proxy: missing frame {src.name} in {clip["frames_dir"]}')
        with Image.open(src) as im:
            im.convert('RGB').resize(size, Image.BILINEAR, reducing_gap=2.0).save(out / f'{i:05d}.jpg', quality=QUALITY)
    (out / 'done.json').write_text(json.dumps({'frames_dir': clip['frames_dir'], 'n': clip['n'], 'size': size}), encoding='utf-8')
    return out


def apply(edit, root, build=False, max_side=MAX_SIDE):
    """A copy of the timeline whose large clips read their proxy frames (built first when `build`), and the clip ids
    still without a proxy. Clips with a matte keep their full frames, so plate and matte stay pixel for pixel."""
    out = json.loads(json.dumps(edit)); missing = []
    for cid, clip in out.get('clips', {}).items():
        if not needed(clip, max_side) or clip.get('mask_dir') or not isinstance(clip.get('n'), int):
            continue
        target = make(root, clip, max_side) if build else folder(root, clip, max_side)
        if not (target / 'done.json').is_file():
            missing.append(cid); continue
        clip['frames_dir'] = target.relative_to(root).as_posix(); clip['pattern'] = '%05d.jpg'
    return out, missing
