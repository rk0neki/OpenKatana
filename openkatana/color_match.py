"""Shot-to-shot colour matching: propose a grade that brings one shot's levels and balance to another's.

From one or more frames of each shot, every channel's distribution is read at fixed percentiles. Two grades are fitted
so that the source's percentiles land on the reference's:

- `local_lift_gamma_gain`: per channel lift, gamma and gain, plus a saturation that matches the mean chroma. A
  simple grade that is easy to adjust by hand.
- `local_curves`: per channel curves through the matched percentiles. A closer match of the whole distribution.

Both use the Colour pack's own formulas (web/fx_color.js), mirrored here to the same rounding, so the preview shows what
a render draws. The grades match statistics of whole frames, not objects: a shot with different content (a red wall in
one, a blue sky in the other) is matched in distribution only, so check the result on the scopes and by eye."""
from pathlib import Path

import numpy as np

from .contracts import ContractError, number

PERCENTILES = (1, 5, 10, 25, 50, 75, 90, 95, 99)
CURVE_PERCENTILES = (.5, 5, 25, 50, 75, 95, 99.5)
LUMA = np.array([.2126, .7152, .0722])
MAX_SIDE = 640


def _pixels(frames):
    """(N, 3) floats in 0..1 from (H, W, 3) uint8 frames, each reduced to at most MAX_SIDE on its long side."""
    out = []
    for a in frames:
        step = max(1, int(np.ceil(max(a.shape[:2]) / MAX_SIDE)))
        out.append(a[::step, ::step].reshape(-1, 3).astype(np.float64) / 255)
    return np.concatenate(out)


def _chroma(px):
    y = px @ LUMA
    return float(np.hypot((px[:, 2] - y) / 1.8556, (px[:, 0] - y) / 1.5748).mean())


def lgg_table(lift, gamma, gain):
    """The engine's 256-entry table: y = (gain * (x + lift * (1 - x))) ^ (1 / gamma), 0 where the base is <= 0."""
    x = np.arange(256) / 255
    base = gain * (x + lift * (1 - x))
    return np.where(base <= 0, 0, np.power(np.maximum(base, 1e-12), 1 / gamma))


def monotone(points):
    """The engine's monotone cubic through [x, y] points (Fritsch-Carlson), flat outside them."""
    xs = np.array([p[0] for p in points], float); ys = np.array([p[1] for p in points], float); n = len(xs)
    dk = np.diff(ys) / np.diff(xs); m = np.empty(n)
    m[0], m[-1] = dk[0], dk[-1]
    for k in range(1, n - 1):
        m[k] = 0 if dk[k - 1] * dk[k] <= 0 else (dk[k - 1] + dk[k]) / 2
    for k in range(n - 1):
        if dk[k] == 0:
            m[k] = m[k + 1] = 0; continue
        a, b = m[k] / dk[k], m[k + 1] / dk[k]; q = a * a + b * b
        if q > 9:
            tau = 3 / np.sqrt(q); m[k], m[k + 1] = tau * a * dk[k], tau * b * dk[k]

    def f(x):
        if x <= xs[0]:
            return ys[0]
        if x >= xs[-1]:
            return ys[-1]
        k = int(np.searchsorted(xs, x, side='left')) - 1
        k = min(max(k, 0), n - 2)
        while x > xs[k + 1]:
            k += 1
        h = xs[k + 1] - xs[k]; u = (x - xs[k]) / h; u2, u3 = u * u, u * u * u
        return ((2 * u3 - 3 * u2 + 1) * ys[k] + (u3 - 2 * u2 + u) * h * m[k] + (-2 * u3 + 3 * u2) * ys[k + 1]
                + (u3 - u2) * h * m[k + 1])
    return f


def apply(a, tables, saturation=1.0):
    """Grade an (H, W, 3) uint8 picture with per-channel 256-entry tables (0..1) and saturation round Rec.709 luma,
    rounded as the engine rounds (half up)."""
    rgb = np.stack([np.asarray(tables[c])[a[..., c]] for c in range(3)], -1)
    if saturation != 1:
        y = (rgb @ LUMA)[..., None]
        rgb = y + (rgb - y) * saturation
    return np.floor(np.clip(rgb, 0, 1) * 255 + .5).astype(np.uint8)


def _fit_lgg(s, r):
    """Lift, gamma and gain for one channel that best map source percentiles s onto reference percentiles r."""
    def search(lifts, gammas):
        L, G = np.meshgrid(lifts, gammas, indexing='ij')
        u = np.maximum(s[None, None, :] + L[..., None] * (1 - s[None, None, :]), 1e-6) ** (1 / G[..., None])
        A = (u * r).sum(-1) / np.maximum((u * u).sum(-1), 1e-12)   # best scale for each lift and gamma
        K = np.clip(A, 1e-6, None) ** G
        K = np.clip(K, 0, 4); A = K ** (1 / G)
        err = ((A[..., None] * u - r) ** 2).sum(-1)
        i, j = np.unravel_index(np.argmin(err), err.shape)
        return L[i, j], G[i, j], K[i, j]
    lift, gamma, _ = search(np.linspace(-.5, .5, 201), np.geomspace(.25, 4, 161))
    lift, gamma, gain = search(np.linspace(max(-1, lift - .01), min(1, lift + .01), 41),
                               np.geomspace(max(.1, gamma / 1.02), min(4, gamma * 1.02), 41))
    return float(lift), float(gamma), float(gain)


def _curve_points(s, r):
    """[x, y] points through matched percentiles, with x strictly increasing (at least .004 apart) and y not falling."""
    points = []
    for x, y in zip(s, r):
        if points and x - points[-1][0] < .004:
            continue
        points.append([round(float(x), 4), round(float(max(y, points[-1][1] if points else 0)), 4)])
    if len(points) < 2:
        points = [[0.0, float(r[0])], [1.0, float(r[-1])]]
    return points


def _error(a_px, b_px):
    """Mean absolute difference of the matched percentiles, per channel, in 8-bit levels; and mean chroma of each."""
    pa = np.percentile(a_px, PERCENTILES, axis=0); pb = np.percentile(b_px, PERCENTILES, axis=0)
    return {'levels': [round(float(v), 2) for v in np.abs(pa - pb).mean(0) * 255],
            'chroma': [round(_chroma(a_px), 4), round(_chroma(b_px), 4)]}


def match(source_frames, reference_frames):
    """The two proposed grades and how close each gets, from lists of (H, W, 3) uint8 frames."""
    src = _pixels(source_frames); ref = _pixels(reference_frames)
    src8 = (src * 255 + .5).astype(np.uint8)[None]
    s = np.percentile(src, PERCENTILES, axis=0); saturation = 1.0
    # Saturation acts after lift/gamma/gain and mixes the channels, so the channels are fitted to the reference with
    # the current saturation undone, then the saturation is measured again; a few rounds settle both.
    for _round in range(4):
        y = (ref @ LUMA)[:, None]
        target = np.clip(y + (ref - y) / saturation, 0, 1)
        r = np.percentile(target, PERCENTILES, axis=0)
        fits = [_fit_lgg(s[:, c], r[:, c]) for c in range(3)]
        lift, gamma, gain = ([round(f[k], 4) for f in fits] for k in range(3))
        tables = [lgg_table(lift[c], gamma[c], gain[c]) for c in range(3)]
        plain = apply(src8, tables)[0].astype(np.float64) / 255
        saturation = round(float(np.clip(_chroma(ref) / max(_chroma(plain), 1e-6), 0, 4)), 4)
    graded = apply(src8, tables, saturation)[0].astype(np.float64) / 255
    sc = np.percentile(src, CURVE_PERCENTILES, axis=0); rc = np.percentile(ref, CURVE_PERCENTILES, axis=0)
    curves = {name: _curve_points(sc[:, c], rc[:, c]) for c, name in enumerate(('red', 'green', 'blue'))}
    curve_tables = [[monotone(curves[n])(x / 255) for x in range(256)] for n in ('red', 'green', 'blue')]
    curved = apply(src8, curve_tables)[0].astype(np.float64) / 255
    return {'local_lift_gamma_gain': {'lift': lift, 'gamma': gamma, 'gain': gain, 'saturation': saturation},
            'local_curves': curves,
            'fit': {'before': _error(src, ref), 'local_lift_gamma_gain': _error(graded, ref),
                    'local_curves': _error(curved, ref)},
            '_tables': (tables, saturation, curve_tables)}


def _sheet(source, reference, tables, saturation, curve_tables, path: Path):
    """One picture: source, source with each grade, reference, side by side and labelled."""
    from PIL import Image, ImageDraw
    tiles = [('source', source), ('lift/gamma/gain', apply(source, tables, saturation)),
             ('curves', apply(source, curve_tables)), ('reference', reference)]
    h = 240
    pictures = [Image.fromarray(a).resize((max(1, round(a.shape[1] * h / a.shape[0])), h)) for _, a in tiles]
    sheet = Image.new('RGB', (sum(p.width for p in pictures) + 8 * (len(pictures) - 1), h + 22), (18, 18, 18))
    draw = ImageDraw.Draw(sheet); x = 0
    for (label, _), p in zip(tiles, pictures):
        sheet.paste(p, (x, 22)); draw.text((x + 4, 5), label, fill=(235, 235, 235)); x += p.width + 8
    sheet.save(path)


def match_color(source: Path, reference: Path, source_times, reference_times, out: Path) -> dict:
    from .scopes import frame
    for name, times in (('source_times', source_times), ('reference_times', reference_times)):
        if not isinstance(times, list) or not 1 <= len(times) <= 6:
            raise ContractError(f'{name}: 1..6 seconds')
        for t in times:
            number(t, f'{name}[]', 0, 10 ** 6)
    out.mkdir(parents=True, exist_ok=False)
    src = [frame(source, t, out) for t in source_times]
    ref = [frame(reference, t, out) for t in reference_times]
    result = match(src, ref)
    tables, saturation, curve_tables = result.pop('_tables')
    preview = out / 'color-match.png'
    _sheet(src[0], ref[0], tables, saturation, curve_tables, preview)
    return {'source': str(source), 'reference': str(reference), **result, 'preview_image': str(preview),
            'notes': ('Put either grade in the source shot\'s fx (or a post) as it is. fit gives the mean difference of '
                      'the matched percentiles per channel in 8-bit levels, and the mean chroma of each picture '
                      '(graded, reference). The match is statistical: check skin and key objects on the scopes.')}
