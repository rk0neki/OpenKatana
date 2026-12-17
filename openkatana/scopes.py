"""Video scopes for a still or a video frame: luma waveform, RGB parade, vectorscope and histogram, with the numbers
a colourist reads off them (levels, clipping, broadcast range, saturation, colour cast).

Values are computed on the full-resolution 8-bit R'G'B' picture with Rec.709 weights (Y' = .2126 R' + .7152 G' +
.0722 B'; Cb, Cr scaled to -.5..5), full range: 0 is black and 255 white. The broadcast figures say how much of the
picture would fall outside 16..235 if it were delivered in limited range; most web delivery is full range."""
from pathlib import Path

import numpy as np

from .contracts import ContractError, number

KINDS = ('waveform', 'parade', 'vectorscope', 'histogram')
STILLS = ('.png', '.jpg', '.jpeg', '.webp')
PANEL_W, PANEL_H = 512, 256
# 75% colour bars on the vectorscope (R, Mg, B, Cy, G, Yl), the usual graticule targets
BARS = {'R': (.75, 0, 0), 'Mg': (.75, 0, .75), 'B': (0, 0, .75), 'Cy': (0, .75, .75), 'G': (0, .75, 0), 'Yl': (.75, .75, 0)}


def frame(source: Path, t: float, out: Path) -> np.ndarray:
    """The picture of `source` at `t` seconds as an (H, W, 3) uint8 array, full resolution."""
    from PIL import Image, ImageOps
    if source.suffix.lower() in STILLS:
        if t:
            raise ContractError('A still image has only time 0')
        with Image.open(source) as im:
            return np.asarray(ImageOps.exif_transpose(im).convert('RGB'))
    from .render import run
    path = out / f'frame-{t:.3f}.png'
    run(['ffmpeg', '-v', 'error', '-ss', str(t), '-i', str(source), '-frames:v', '1', '-y', str(path)])
    if not path.is_file():
        raise ContractError(f'No picture at {t} seconds')
    with Image.open(path) as im:
        return np.asarray(im.convert('RGB'))


def _ycbcr(a):
    x = a.astype(np.float32) / 255
    y = x @ np.float32([.2126, .7152, .0722])
    cb = (x[..., 2] - y) / 1.8556
    cr = (x[..., 0] - y) / 1.5748
    return y, cb, cr


def measure(a: np.ndarray) -> dict:
    """The scope numbers for one picture."""
    y, cb, cr = _ycbcr(a)
    luma = np.rint(y * 255)
    chroma = np.hypot(cb, cr)
    pct = lambda mask: round(float(mask.mean()) * 100, 3)
    p = np.percentile(luma, [0, 1, 50, 99, 100])
    return {
        'width': int(a.shape[1]), 'height': int(a.shape[0]),
        'luma': {'min': int(p[0]), 'p1': int(p[1]), 'median': int(p[2]), 'p99': int(p[3]), 'max': int(p[4]),
                 'mean': round(float(luma.mean()), 2)},
        'crushed_percent': pct(luma <= 2), 'clipped_percent': pct(luma >= 253),
        'channel_clipped_percent': {c: pct(a[..., k] == 255) for k, c in enumerate('rgb')},
        'channel_crushed_percent': {c: pct(a[..., k] == 0) for k, c in enumerate('rgb')},
        'outside_broadcast_percent': pct((luma < 16) | (luma > 235)),
        'saturation': {'mean': round(float(chroma.mean()), 4), 'p95': round(float(np.percentile(chroma, 95)), 4),
                       'max': round(float(chroma.max()), 4)},
        'channel_mean': {c: round(float(a[..., k].mean()), 2) for k, c in enumerate('rgb')},
        # mean Cb/Cr of the picture: a neutral picture sits at 0; + cb leans blue, + cr leans red
        'cast': {'cb': round(float(cb.mean()), 4), 'cr': round(float(cr.mean()), 4)},
    }


def _density(counts):
    """Counts to 0..255 brightness, log scaled so sparse traces stay visible."""
    return np.clip(np.log1p(counts) / np.log1p(max(1, counts.max())) * 255 * 1.4, 0, 255).astype(np.uint8)


def _columns(values, width):
    """(PANEL_H, width) counts of 8-bit `values` (H, W) per column bin; row 0 is the top (value 255)."""
    h, w = values.shape
    col = (np.arange(w) * width // w)[None, :].repeat(h, 0)
    counts = np.bincount((col * 256 + values).ravel(), minlength=width * 256).reshape(width, 256).T[::-1]
    return counts


def _graticule(draw, w, h, x0=0, labels=True):
    for v in (0, 16, 64, 128, 192, 235, 255):
        yy = round((255 - v) / 255 * (h - 1))
        draw.line([(x0, yy), (x0 + w - 1, yy)], fill=(70, 70, 40) if v in (16, 235) else (45, 45, 45))
        if labels:
            draw.text((x0 + 2, max(0, yy - 11)), str(v), fill=(110, 110, 110))


def _under(trace, marks):
    """The trace over its graticule: each pixel keeps the brighter of the two, so no line hides a value."""
    from PIL import Image
    return Image.fromarray(np.maximum(np.asarray(trace), np.asarray(marks)))


def panels(a: np.ndarray, kinds=KINDS):
    """{kind: PIL image} for the requested scopes."""
    from PIL import Image, ImageDraw
    if a.shape[1] > 1920:   # columns are binned anyway; this keeps 4K and 8K quick without changing the trace
        step = int(np.ceil(a.shape[1] / 1920)); a = a[::step, ::step]
    y, cb, cr = _ycbcr(a)
    luma = np.rint(y * 255).astype(np.int64)
    out = {}
    if 'waveform' in kinds:
        d = _density(_columns(luma, PANEL_W))
        marks = Image.new('RGB', (PANEL_W, PANEL_H)); _graticule(ImageDraw.Draw(marks), PANEL_W, PANEL_H)
        out['waveform'] = _under(np.stack([d // 2, d, d // 2], -1), marks)
    if 'parade' in kinds:
        third = PANEL_W // 3; img = np.zeros((PANEL_H, third * 3, 3), np.uint8)
        for k in range(3):
            d = _density(_columns(a[..., k].astype(np.int64), third))
            img[:, k * third:(k + 1) * third, k] = d
            img[:, k * third:(k + 1) * third, [c for c in range(3) if c != k]] = (d // 5)[..., None]
        marks = Image.new('RGB', (third * 3, PANEL_H)); draw = ImageDraw.Draw(marks)
        for k in range(3):
            _graticule(draw, third, PANEL_H, k * third, labels=k == 0)
        out['parade'] = _under(img, marks)
    if 'vectorscope' in kinds:
        n = PANEL_H; scale = (n / 2 - 8) / .5   # |cb|, |cr| up to .5 reach the edge
        u = np.clip(np.rint(n / 2 + cb * scale), 0, n - 1).astype(np.int64)
        v = np.clip(np.rint(n / 2 - cr * scale), 0, n - 1).astype(np.int64)
        d = _density(np.bincount((v * n + u).ravel(), minlength=n * n).reshape(n, n))
        trace = np.stack([d, d, d], -1); im = Image.new('RGB', (n, n)); draw = ImageDraw.Draw(im); c = n / 2
        draw.ellipse([8, 8, n - 9, n - 9], outline=(60, 60, 60))
        draw.line([(c, 8), (c, n - 9)], fill=(45, 45, 45)); draw.line([(8, c), (n - 9, c)], fill=(45, 45, 45))
        angle = np.deg2rad(123)   # skin-tone line, from the centre towards red-yellow
        draw.line([(c, c), (c + np.cos(angle) * (c - 8), c - np.sin(angle) * (c - 8))], fill=(120, 90, 60))
        for name, rgb in BARS.items():
            _, bb, rr = _ycbcr(np.array([[rgb]], np.float32) * 255)
            x, yy = c + float(bb[0, 0]) * scale, c - float(rr[0, 0]) * scale
            draw.rectangle([x - 5, yy - 5, x + 5, yy + 5], outline=(160, 80, 80)); draw.text((x + 7, yy - 6), name, fill=(150, 150, 150))
        out['vectorscope'] = _under(trace, im)
    if 'histogram' in kinds:
        img = np.zeros((PANEL_H, PANEL_W, 3), np.uint8)
        hists = [np.bincount(a[..., k].ravel(), minlength=256) for k in range(3)] + [np.bincount(luma.ravel(), minlength=256)]
        top = max(1, max(h[1:-1].max() if h[1:-1].size else 1 for h in hists))   # clipped ends would flatten the rest
        cols = np.arange(PANEL_W) * 256 // PANEL_W
        for k, h in enumerate(hists):
            heights = np.minimum(PANEL_H, np.rint(h[cols] / top * (PANEL_H - 4))).astype(int)
            rows = np.arange(PANEL_H)[:, None] >= (PANEL_H - heights)[None, :]
            if k < 3:
                img[..., k] = np.maximum(img[..., k], rows * 200)
            else:
                img[rows] = np.maximum(img[rows], 90)
        out['histogram'] = Image.fromarray(img)
    return out


def sheet(images: dict, title: str):
    """The panels side by side, two to a row, each labelled."""
    from PIL import Image, ImageDraw
    names = [k for k in KINDS if k in images]
    rows = (len(names) + 1) // 2
    canvas = Image.new('RGB', (PANEL_W * 2 + 30, rows * (PANEL_H + 26) + 26), (18, 18, 18))
    draw = ImageDraw.Draw(canvas); draw.text((10, 6), title, fill=(220, 220, 220))
    for k, name in enumerate(names):
        x, y = 10 + (k % 2) * (PANEL_W + 10), 26 + (k // 2) * (PANEL_H + 26)
        draw.text((x, y), name.capitalize(), fill=(180, 180, 180))
        im = images[name]
        canvas.paste(im, (x + (PANEL_W - im.width) // 2, y + 16))
    return canvas


def video_scopes(source: Path, times, out: Path, kinds=None) -> dict:
    kinds = list(KINDS) if kinds is None else kinds
    if not kinds or any(k not in KINDS for k in kinds):
        raise ContractError('scopes: any of ' + ', '.join(KINDS))
    if not isinstance(times, list) or not 1 <= len(times) <= 6:
        raise ContractError('times: 1..6 seconds')
    for t in times:
        number(t, 'times[]', 0, 10 ** 6)
    out.mkdir(parents=True, exist_ok=False)
    results, images = [], []
    for k, t in enumerate(times):
        a = frame(source, t, out)
        path = out / f'scopes-{k:02d}.png'
        sheet(panels(a, kinds), f'{source.name}  t={t:.3f}s  {a.shape[1]}x{a.shape[0]}').save(path)
        results.append({'time': t, 'image': str(path), **measure(a)})
        images.append(str(path))
    return {'source': str(source), 'scopes': results, 'preview_images': images,
            'notes': 'Full-range 8-bit Rec.709 values; outside_broadcast_percent assumes limited-range (16..235) delivery.'}
