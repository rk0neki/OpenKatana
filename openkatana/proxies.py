"""Preview proxies: smaller JPEG copies of a clip's frames for Studio's preview. Renders never use them.

A proxy folder is .openkatana/proxies/<key>/ with one %05d.jpg per source frame, at most MAX_SIDE pixels on the long
side. The key covers the clip's folder, pattern, frame count and every frame file's size and modification time, so a
changed or replaced frame gets a new proxy instead of a stale one. The engine draws a clip's frames at the clip's own
size (clip w and h), so a smaller picture is scaled up in place; masks keep their full frames."""
import hashlib
import json
import shutil
import uuid
from pathlib import Path

from .contracts import ContractError, local_path

MAX_SIDE = 540
QUALITY = 85
BUILD_WAIT = 600   # seconds a request waits while another process makes the same proxy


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
    """Write the clip's proxy frames (if missing) and return the folder. One process makes a proxy while any other
    waits for it; the frames are written to a temporary folder that is renamed into place when complete, so a reader
    never sees a half-made proxy."""
    from PIL import Image
    from .locks import exclusive, lock_file
    out = folder(root, clip, max_side)
    if (out / 'done.json').is_file():
        return out
    with exclusive(lock_file(root, f'proxy-{out.name}'), f'A preview proxy for {clip["frames_dir"]} is still being made '
                   'by another OpenKatana process; try again when it finishes', wait=BUILD_WAIT):
        if (out / 'done.json').is_file():
            return out
        scale = max_side / max(clip['w'], clip['h'])
        size = (max(1, round(clip['w'] * scale)), max(1, round(clip['h'] * scale)))
        part = out.with_name(f'{out.name}.part-{uuid.uuid4().hex[:8]}'); part.mkdir(parents=True)
        try:
            for i, src in enumerate(_frames(root, clip)):
                if not src.is_file():
                    raise ContractError(f'Proxy: missing frame {src.name} in {clip["frames_dir"]}')
                with Image.open(src) as im:
                    im.convert('RGB').resize(size, Image.BILINEAR, reducing_gap=2.0).save(part / f'{i:05d}.jpg', quality=QUALITY)
            (part / 'done.json').write_text(json.dumps({'frames_dir': clip['frames_dir'], 'n': clip['n'], 'size': size}),
                                            encoding='utf-8')
            shutil.rmtree(out, ignore_errors=True)   # an unfinished folder left by an older version
            part.rename(out)
        finally:
            shutil.rmtree(part, ignore_errors=True)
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
