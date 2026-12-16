"""Object tracking and auto-reframe.

track_object follows a box you draw on one source frame through a clip's frames, forwards and backwards, and writes
the path as a track in the face-track format (one entry per source frame: {"f", "box": [x, y, w, h], "score",
"src"}). Set it as the clip's `faces` and everything that follows a face follows the object: face-anchored text and
decor, the face-locked camera, and the `follow` camera.

The tracker is template matching (normalised cross-correlation) at three scales round the last size, searching a window
round the last place, with the template refreshed slowly from confident matches. A frame whose best match scores below
`min_score` is lost: the whole frame is searched for the first template, and tracking resumes when it is found. It is
plain OpenCV with no learned model, so the same frames always give the same track. Lost frames are filled only inside
short gaps (`fill_gap` frames, linear between the frames either side, marked "interp"); longer gaps stay empty and
are reported, never invented.

auto_reframe turns a saved timeline into a proposal for another aspect ratio (16:9 to 9:16, say): the canvas changes
and every shot whose clip has a track gets a `follow` camera; the others are centred. It is returned, not saved."""
import json
from pathlib import Path

import numpy as np

from .contracts import ContractError, local_path, number

SCALES = (.96, 1.0, 1.04)


def _gray(path, max_side):
    import cv2
    im = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if im is None:
        raise ContractError(f'Cannot read {Path(path).name}')
    k = min(1.0, max_side / max(im.shape))
    return (cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else im), k


def _match(frame, template, box, search):
    """Best (score, box) for `template` near `box` (x, y, w, h in this frame's pixels) at the three scales."""
    import cv2
    H, W = frame.shape
    x, y, w, h = box
    best = (-1.0, box)
    for s in SCALES:
        tw, th = max(8, round(w * s)), max(8, round(h * s))
        if tw >= W or th >= H:
            continue
        t = cv2.resize(template, (tw, th), interpolation=cv2.INTER_AREA)
        cx, cy = x + w / 2, y + h / 2
        if search is None:
            x0, y0, x1, y1 = 0, 0, W, H
        else:
            x0, y0 = max(0, int(cx - search * w)), max(0, int(cy - search * h))
            x1, y1 = min(W, int(cx + search * w)), min(H, int(cy + search * h))
        if x1 - x0 < tw or y1 - y0 < th:
            continue
        r = cv2.matchTemplate(frame[y0:y1, x0:x1], t, cv2.TM_CCOEFF_NORMED)
        _, score, _, (mx, my) = cv2.minMaxLoc(r)
        if score > best[0]:
            best = (float(score), (x0 + mx, y0 + my, tw, th))
    return best


def track(paths, start, box, min_score=.5, search=1.5, fill_gap=6, max_side=640):
    """[entry per frame] for the frames in `paths`, from `box` [x, y, w, h] (source pixels) on frame `start`."""
    n = len(paths)
    first, k = _gray(paths[start], max_side)
    bx = [v * k for v in box]
    x, y, w, h = (round(v) for v in bx)
    if w < 8 or h < 8 or x < 0 or y < 0 or x + w > first.shape[1] or y + h > first.shape[0]:
        raise ContractError('box: inside the frame and at least 8 px a side at the tracking size')
    original = first[y:y + h, x:x + w].astype(np.float32)
    rows = [None] * n
    rows[start] = (1.0, (x, y, w, h))
    for step in (1, -1):
        template, last, lost = original.copy(), (x, y, w, h), False
        for f in range(start + step, n if step > 0 else -1, step):
            frame, _ = _gray(paths[f], max_side)
            score, found = _match(frame, template.astype(np.uint8), last, None if lost else search)
            if lost or score < min_score:
                score, found = _match(frame, original.astype(np.uint8), last, None)   # re-acquire with the first look
            if score < min_score:
                lost = True
                continue
            lost = False; last = found; rows[f] = (score, found)
            fx, fy, fw, fh = found
            patch = frame[fy:fy + fh, fx:fx + fw].astype(np.float32)
            import cv2
            patch = cv2.resize(patch, (template.shape[1], template.shape[0]), interpolation=cv2.INTER_AREA)
            template = .85 * template + .15 * patch if score > .8 else template   # refresh slowly, only when sure
    out = []
    for f, row in enumerate(rows):
        if row is None:
            out.append({'f': f, 'box': None, 'src': 'none'})
        else:
            score, (bx0, by0, bw, bh) = row
            out.append({'f': f, 'box': [round(v / k, 2) for v in (bx0, by0, bw, bh)], 'score': round(min(1, max(0, score)), 4),
                        'src': 'det' if f == start else 'track'})
    lost = _gaps(out)
    for a, b in lost:   # fill short gaps between two tracked frames
        if a > 0 and b < n and b - a <= fill_gap:
            p, q = out[a - 1]['box'], out[b]['box']
            for f in range(a, b):
                u = (f - a + 1) / (b - a + 1)
                out[f] = {'f': f, 'box': [round(p[i] + (q[i] - p[i]) * u, 2) for i in range(4)], 'score': 0, 'src': 'interp'}
    return out, _gaps(out)


def _gaps(rows):
    spans, start = [], None
    for f, row in enumerate(rows + [{'box': [0]}]):
        if row['box'] is None and start is None:
            start = f
        elif row['box'] is not None and start is not None:
            spans.append((start, f)); start = None
    return spans


def track_clip(root, clip, start, box, out_path, min_score=.5, fill_gap=6):
    """Track `box` through a timeline clip's frames and write the track (face-track format) to out_path."""
    number(start, 'start', 0, clip['n'] - 1, integer=True)
    if not isinstance(box, list) or len(box) != 4:
        raise ContractError('box: [x, y, w, h] in source pixels')
    for v in box:
        number(v, 'box')
    number(min_score, 'min_score', .05, .99); number(fill_gap, 'fill_gap', 0, 120, integer=True)
    pattern = clip.get('pattern', '%05d.png')
    paths = [local_path(root, str(Path(clip['frames_dir']) / (pattern % i))) for i in range(clip['n'])]
    rows, lost = track(paths, start, box, min_score, fill_gap=fill_gap)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix('.tmp'); tmp.write_text(json.dumps(rows), encoding='utf-8'); tmp.replace(out_path)
    tracked = sum(1 for r in rows if r['src'] in ('det', 'track'))
    return {'track': out_path.relative_to(root).as_posix(), 'frames': len(rows), 'tracked': tracked,
            'interpolated': sum(1 for r in rows if r['src'] == 'interp'),
            'lost_spans': [[a, b - 1] for a, b in lost], 'size': [clip['w'], clip['h']]}


def reframe(edit, root, width, height, smooth=.5, deadband=.02, ly=.45):
    """A copy of the timeline at width x height with a follow camera on each shot whose clip has a track; a report per
    shot of how much of the subject box stays inside the picture (the engine's cover framing, before other camera
    moves)."""
    from .faces import read_track
    number(width, 'width', 16, 8192, integer=True); number(height, 'height', 16, 8192, integer=True)
    number(smooth, 'smooth', 0, 5); number(deadband, 'deadband', 0, .5); number(ly, 'ly', 0, 1)
    out = json.loads(json.dumps(edit)); out['canvas'] = {**out['canvas'], 'w': width, 'h': height}
    report, tracks = [], {}
    for i, shot in enumerate(out['shots']):
        clip = out['clips'][shot['clip']]
        cam = {**edit.get('cam', {}), **clip.get('cam', {}), **shot.get('cam', {})}
        if cam.get('type') == 'facelock' or cam.get('lock') is True:
            report.append({'shot': i, 'camera': 'face lock kept'}); continue
        if not clip.get('faces'):
            report.append({'shot': i, 'camera': 'centred (the clip has no track)'}); continue
        if shot['clip'] not in tracks:
            tracks[shot['clip']] = read_track(root, clip)
        rows = tracks[shot['clip']]
        fw, fh = clip.get('faces_size', [clip['w'], clip['h']])
        scaled = [None if not r or not r.get('box') else {'box': [r['box'][0] * clip['w'] / fw, r['box'][1] * clip['h'] / fh,
                                                                  r['box'][2] * clip['w'] / fw, r['box'][3] * clip['h'] / fh]} for r in rows]
        path = follow_path(scaled, clip['fps'], smooth, deadband, (clip['w'], clip['h']))
        if path is None:
            report.append({'shot': i, 'camera': 'centred (the track has no boxes)'}); continue
        shot['cam'] = {**shot.get('cam', {}), 'follow': {'lx': .5, 'ly': ly, 'smooth': smooth, 'deadband': deadband}}
        scale = max(width / clip['w'], height / clip['h']) * cam.get('z', 1)
        vw, vh = width / scale, height / scale   # the source area the picture shows
        inside = []
        for r, (px, py) in zip(scaled, path):
            if r is None:
                continue
            left = min(max(px - .5 * vw, 0), clip['w'] - vw); top = min(max(py - ly * vh, 0), clip['h'] - vh)
            x, y, w, h = r['box']
            ix = max(0, min(x + w, left + vw) - max(x, left)); iy = max(0, min(y + h, top + vh) - max(y, top))
            inside.append(ix * iy / (w * h))
        report.append({'shot': i, 'camera': 'follow', 'subject_inside_min': round(min(inside), 3) if inside else None,
                       'subject_inside_mean': round(sum(inside) / len(inside), 3) if inside else None})
    return out, report


def follow_path(rows, fps, smooth=.5, deadband=.02, size=None):
    """The follow camera's point per source frame (the engine computes the same thing; this is for reframe checks):
    box centres, gaps held from the nearest tracked frame, Gaussian-smoothed over `smooth` seconds, then held still
    while the subject stays within `deadband` (a fraction of the frame) of it."""
    n = len(rows)
    centres = [None if not r or not r.get('box') else (r['box'][0] + r['box'][2] / 2, r['box'][1] + r['box'][3] / 2) for r in rows]
    valid = [i for i, c in enumerate(centres) if c is not None]
    if not valid:
        return None
    filled = [centres[i] if centres[i] is not None else centres[min(valid, key=lambda j: (abs(j - i), j))] for i in range(n)]
    sigma = max(1e-6, smooth * fps); reach = int(np.ceil(3 * sigma))
    smoothed = []
    for i in range(n):
        js = range(max(0, i - reach), min(n, i + reach + 1))
        wts = [np.exp(-((j - i) ** 2) / (2 * sigma * sigma)) for j in js]
        t = sum(wts)
        smoothed.append((sum(filled[j][0] * w for j, w in zip(js, wts)) / t, sum(filled[j][1] * w for j, w in zip(js, wts)) / t))
    W, H = size or (1, 1)
    out, p = [], list(smoothed[0])
    for x, y in smoothed:
        for c, (v, span) in enumerate(((x, W), (y, H))):
            d = v - p[c]; band = deadband * span
            if abs(d) > band:
                p[c] += d - np.sign(d) * band
        out.append((p[0], p[1]))
    return out
