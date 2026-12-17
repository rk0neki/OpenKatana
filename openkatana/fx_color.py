"""Colour effects (web/fx_color.js): validation of the pack's timeline fields and of .cube LUT files.

local_lift_gamma_gain, local_curves and local_lut grade the picture; each takes `mix` (or `intensity`), keyframable, to
blend with the ungraded picture, and `at` to start later in the shot."""
import math

from .contracts import ContractError, number

SPECS = {
    'local_lift_gamma_gain': 'lift gamma gain saturation mix at',
    'local_curves': 'master red green blue mix at',
    'local_lut': 'lut intensity at',
}
RGB = {'lift': (-1, 1), 'gamma': (.1, 4), 'gain': (0, 4)}
MAX_POINTS = 16
MAX_LUT_BYTES = 64 * 1024 * 1024


def _rgb(v, loc, lo, hi):
    """One value for all three channels, or [r, g, b]."""
    if isinstance(v, list):
        if len(v) != 3:
            raise ContractError(f'{loc}: a number or [r, g, b]')
        for c in v:
            number(c, loc, lo, hi)
    else:
        number(v, loc, lo, hi)


def _curve(v, loc):
    """2..16 points [x, y] in 0..1 with increasing x; the curve passes through them (monotone cubic between)."""
    if not isinstance(v, list) or not 2 <= len(v) <= MAX_POINTS:
        raise ContractError(f'{loc}: 2..{MAX_POINTS} points [x, y] (0..1)')
    last = -1
    for i, point in enumerate(v):
        if not isinstance(point, list) or len(point) != 2:
            raise ContractError(f'{loc}[{i}]: a point [x, y] (0..1)')
        number(point[0], f'{loc}[{i}][0]', 0, 1); number(point[1], f'{loc}[{i}][1]', 0, 1)
        if point[0] <= last:
            raise ContractError(f'{loc}: point x values must increase')
        last = point[0]


def _lut_path(v, loc):
    if not isinstance(v, str) or not v.lower().endswith('.cube') or v.startswith(('/', '\\')) or '..' in v.replace('\\', '/').split('/'):
        raise ContractError(f'{loc}: a .cube file inside the project (a relative path)')


def validate(name, p, where):
    """Check one effect's parameters; raise ContractError with the field path on a bad value."""
    from .local_fx import _keyed
    for k, v in p.items():
        loc = f'{where}.{k}'
        if k in RGB:
            _rgb(v, loc, *RGB[k])
        elif k == 'saturation':
            number(v, loc, 0, 4)
        elif k in ('mix', 'intensity'):
            _keyed(v, loc, 0, 1)
        elif k == 'at':
            number(v, loc, 0, 3600)
        elif k in ('master', 'red', 'green', 'blue'):
            _curve(v, loc)
        elif k == 'lut':
            _lut_path(v, loc)
    if name == 'local_lut' and 'lut' not in p:
        raise ContractError(f'{where}: lut (a .cube file in the project) is required')
    if name == 'local_curves' and not any(k in p for k in ('master', 'red', 'green', 'blue')):
        raise ContractError(f'{where}: give at least one of master, red, green, blue')


def parse_cube(text: str, where='lut') -> dict:
    """A .cube LUT (Adobe/Resolve text format): {'kind': '3d'|'1d', 'size': N, 'domain': [[min r, g, b], [max ...]],
    'data': [r, g, b, ...]} with red changing fastest. Refuses anything it cannot apply exactly as written."""
    kind = size = None
    domain = [[0.0, 0.0, 0.0], [1.0, 1.0, 1.0]]
    data = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.split('#', 1)[0].strip()
        if not line:
            continue
        word = line.split()[0].upper()
        if word == 'TITLE':
            continue
        if word in ('LUT_3D_SIZE', 'LUT_1D_SIZE'):
            if kind:
                raise ContractError(f'{where}: line {n}: a second LUT size')
            try:
                size = int(line.split()[1])
            except (IndexError, ValueError):
                raise ContractError(f'{where}: line {n}: {word} needs a whole number') from None
            kind = '3d' if word == 'LUT_3D_SIZE' else '1d'
            if not (2 <= size <= 256 if kind == '3d' else 2 <= size <= 65536):
                raise ContractError(f'{where}: {word} {size} is out of range')
            continue
        if word in ('DOMAIN_MIN', 'DOMAIN_MAX'):
            try:
                values = [float(x) for x in line.split()[1:]]
            except ValueError:
                raise ContractError(f'{where}: line {n}: {word} needs three numbers') from None
            if len(values) != 3 or not all(math.isfinite(x) for x in values):
                raise ContractError(f'{where}: line {n}: {word} needs three numbers')
            domain[0 if word == 'DOMAIN_MIN' else 1] = values
            continue
        if word.isalpha() or word.startswith('LUT_'):
            raise ContractError(f'{where}: line {n}: unsupported keyword {word}')
        try:
            values = [float(x) for x in line.split()]
        except ValueError:
            raise ContractError(f'{where}: line {n}: expected three numbers') from None
        if len(values) != 3 or not all(math.isfinite(x) for x in values):
            raise ContractError(f'{where}: line {n}: expected three numbers')
        data.extend(values)
    if not kind:
        raise ContractError(f'{where}: no LUT_3D_SIZE or LUT_1D_SIZE line')
    expected = size ** 3 if kind == '3d' else size
    if len(data) != 3 * expected:
        raise ContractError(f'{where}: {len(data) // 3} entries for {kind.upper()} size {size} (needs {expected})')
    if any(domain[1][c] <= domain[0][c] for c in range(3)):
        raise ContractError(f'{where}: DOMAIN_MAX must be above DOMAIN_MIN')
    return {'kind': kind, 'size': size, 'domain': domain, 'data': data}


def check_lut(root, path, where='local_lut.lut') -> dict:
    """Parse the project's .cube file (validate calls this when it knows the project)."""
    from .contracts import local_path
    _lut_path(path, where)
    file = local_path(root, path)
    if not file.is_file():
        raise ContractError(f'{where}: {path} is not in the project')
    if file.stat().st_size > MAX_LUT_BYTES:
        raise ContractError(f'{where}: {path} is larger than 64 MB')
    return parse_cube(file.read_text(encoding='utf-8', errors='strict'), f'{where} ({path})')


def lut_paths(edit) -> list:
    """Every .cube file the timeline's effects read (shots' fx and layers, and post), for the render's input manifest."""
    found = []
    items = [*(edit.get('post') or {}).items()]
    for shot in edit.get('shots', []):
        items += [*(shot.get('fx') or {}).items(), *((l.get('type'), l) for l in shot.get('layers', []))]
    for name, params in items:
        if name == 'local_lut' and isinstance(params, dict) and params.get('lut') not in found:
            found.append(params['lut'])
    return found


def write_cube(path, size, transform, title='OpenKatana'):
    """Write a 3D .cube of `size` whose entry for input (r, g, b) in 0..1 is transform(r, g, b) (clamped to 0..1)."""
    lines = [f'TITLE "{title}"', f'LUT_3D_SIZE {size}']
    for b in range(size):
        for g in range(size):
            for r in range(size):
                out = transform(r / (size - 1), g / (size - 1), b / (size - 1))
                lines.append(' '.join(f'{min(1.0, max(0.0, c)):.6f}' for c in out))
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
