"""Compositing controls for overlay tracks (docs/TIMELINE.md "Overlays"): a layer transform, shape masks (rectangle,
ellipse or a Bezier path, feathered, animated) and track mattes (another clip's alpha or luma).

Animated values are keyframes in absolute output frames, like overlay opacity: [[frame, value], ...] or
[[frame, value, ease], ...], where the ease shapes the move to the next key (the effect eases: lin, in2, in3, out2,
out3, inout, inout3, outback, ease, hold, or a cubic-bezier [x1, y1, x2, y2]). Positions are fractions of the
canvas (0..1, from the top left; values outside 0..1 place things past the edge)."""
from .contracts import ContractError, fields, number

SHAPES = ('rect', 'ellipse', 'path')
MATTES = ('alpha', 'alpha_inverted', 'luma', 'luma_inverted')
MAX_KEYS = 256
MAX_POINTS = 256


def _ease(e, at):
    from .local_fx import _ease as check
    check(e, at)


def animated(v, where, frames, check, is_static):
    """A static value (is_static(v)) or keyframes [[frame, value(, ease)], ...] with increasing frames."""
    if is_static(v):
        return check(v, where)
    if not isinstance(v, list) or not 1 <= len(v) <= MAX_KEYS:
        raise ContractError(f'{where}: a value or 1..{MAX_KEYS} keyframes [frame, value(, ease)]')
    last = None
    for i, key in enumerate(v):
        at = f'{where}[{i}]'
        if not isinstance(key, list) or len(key) not in (2, 3):
            raise ContractError(f'{at}: a keyframe is [frame, value] or [frame, value, ease]')
        number(key[0], f'{at}[0]', 0, frames, integer=True)
        check(key[1], f'{at}[1]')
        if len(key) == 3:
            _ease(key[2], f'{at}[2]')
        if last is not None and key[0] <= last:
            raise ContractError(f'{where}: keyframe frames must increase')
        last = key[0]
    return v


def _scalar(lo, hi):
    def check(v, at):
        number(v, at, lo, hi)
    return check, lambda v: not isinstance(v, list)


def _vec(n, lo, hi):
    def check(v, at):
        if not isinstance(v, list) or len(v) != n:
            raise ContractError(f'{at}: {n} numbers')
        for x in v:
            number(x, at, lo, hi)
    return check, lambda v: isinstance(v, list) and bool(v) and not isinstance(v[0], list)


def _points(v, at):
    if not isinstance(v, list) or not 3 <= len(v) <= MAX_POINTS:
        raise ContractError(f'{at}: 3..{MAX_POINTS} points, each [x, y] or [x, y, in_x, in_y, out_x, out_y]')
    for i, p in enumerate(v):
        if not isinstance(p, list) or len(p) not in (2, 6):
            raise ContractError(f'{at}[{i}]: [x, y] or [x, y, in_x, in_y, out_x, out_y] (Bezier handles, canvas fractions)')
        for x in p:
            number(x, f'{at}[{i}]', -4, 5)


PATH = (_points, lambda v: isinstance(v, list) and bool(v) and isinstance(v[0], list) and not isinstance(v[0][1], list))


def transform(t, where, frames):
    if not isinstance(t, dict):
        raise ContractError(f'{where}: {{pos, scale, rot, anchor}}')
    fields(t, 'pos scale rot anchor', where)
    if 'pos' in t:
        animated(t['pos'], where + '.pos', frames, *_vec(2, -4, 5))
    if 'scale' in t:
        animated(t['scale'], where + '.scale', frames, *_scalar(.001, 50))
    if 'rot' in t:
        animated(t['rot'], where + '.rot', frames, *_scalar(-36000, 36000))
    if 'anchor' in t:
        _vec(2, 0, 1)[0](t['anchor'], where + '.anchor')


def mask(m, where, frames):
    if not isinstance(m, dict) or m.get('shape') not in SHAPES:
        raise ContractError(f'{where}: {{shape: {", ".join(SHAPES)}, ...}}')
    fields(m, 'shape box path feather invert', where)
    if m['shape'] == 'path':
        if 'path' not in m or 'box' in m:
            raise ContractError(f'{where}: a path mask takes path (points), not box')
        animated(m['path'], where + '.path', frames, *PATH)
        if isinstance(m['path'], list) and m['path'] and isinstance(m['path'][0], list) and isinstance(m['path'][0][1], list):
            counts = {len(k[1]) for k in m['path']}
            if len(counts) != 1:
                raise ContractError(f'{where}.path: every keyframe needs the same number of points')
            kinds = {tuple(len(p) for p in k[1]) for k in m['path']}
            if len(kinds) != 1:
                raise ContractError(f'{where}.path: a point keeps its handles (or none) in every keyframe')
    else:
        if 'box' not in m or 'path' in m:
            raise ContractError(f'{where}: a {m["shape"]} mask takes box [x0, y0, x1, y1], not path')
        def box(v, at):
            _vec(4, -4, 5)[0](v, at)
            if v[2] <= v[0] or v[3] <= v[1]:
                raise ContractError(f'{at}: x1 and y1 must be greater than x0 and y0')
        animated(m['box'], where + '.box', frames, box, _vec(4, -4, 5)[1])
    if 'feather' in m:
        animated(m['feather'], where + '.feather', frames, *_scalar(0, 1000))
    if 'invert' in m and not isinstance(m['invert'], bool):
        raise ContractError(f'{where}.invert: true or false')


def matte(m, where, clips):
    if not isinstance(m, dict):
        raise ContractError(f'{where}: {{clip, mode, src | srcf, speed, loop, fit}}')
    fields(m, 'clip mode src srcf speed loop fit', where)
    if m.get('clip') not in clips:
        raise ContractError(f'{where}.clip: a clip id from clips')
    if m.get('mode', 'alpha') not in MATTES:
        raise ContractError(f'{where}.mode: {", ".join(MATTES)}')
    if 'src' in m and 'srcf' in m:
        raise ContractError(f'{where}: use src or srcf, not both')
    if 'src' in m:
        number(m['src'], where + '.src', 0, 86400)
    if 'srcf' in m:
        number(m['srcf'], where + '.srcf', 0, 10 ** 7)
    if 'speed' in m:
        number(m['speed'], where + '.speed', 0, 100)
    from .overlays import FITS, LOOPS
    if m.get('loop', 'loop') not in LOOPS:
        raise ContractError(f'{where}.loop: {", ".join(LOOPS)}')
    if m.get('fit', 'cover') not in FITS:
        raise ContractError(f'{where}.fit: {", ".join(FITS)}')


def camera_keys(k, where):
    """cam.keys: {x, y, z, roll_deg}, each a value or keyframes [[seconds, value(, ease)], ...] from the shot start."""
    from .local_fx import _keyed
    if not isinstance(k, dict) or not k:
        raise ContractError(f'{where}: {{x, y, z, roll_deg}}, at least one')
    fields(k, 'x y z roll_deg', where)
    for name, (lo, hi) in {'x': (-4, 4), 'y': (-4, 4), 'z': (.01, 50), 'roll_deg': (-3600, 3600)}.items():
        if name in k:
            if isinstance(k[name], dict):
                raise ContractError(f'{where}.{name}: a value or keyframes')
            _keyed(k[name], f'{where}.{name}', lo, hi)
