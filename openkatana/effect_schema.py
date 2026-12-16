"""The fields of every local effect (shot `fx`), as Studio's effect inspector shows them.

Each field gets one control type, taken from the same tables and in the same order as the effect's validator
(local_fx.local_effect and the fx_* packs), so a value the inspector writes passes the timeline contract. The types:

    number       {min, max, integer?}
    keyed        a number or keyframes [[seconds, value, ease?], ...] {min, max}
    point        [x, y] {min, max}
    keyed_point  [x, y] or keyframes of points {min, max}
    choice       {choices}
    bool
    color        "#rrggbb" and the other colour forms {none?: "none" is allowed too}
    text
    json         anything else (regions, curves, per-frame arrays, a scalar-or-point...): edited as JSON {hint}

Fields that only make sense together (a map clip and its source time, say) are left to the validator, which runs on
every edit. tests/test_effect_schema.py feeds the validator values built from this schema for every field.
"""
from . import fx_blur, fx_color, fx_distort, fx_generate, fx_light, fx_stylize, fx_time, local_fx

TIME = 3600   # `at` and keyframe times: seconds, 0..3600


def _choice(values):
    return {'type': 'choice', 'choices': list(values)}


def _num(lo, hi, integer=False):
    return {'type': 'number', 'min': lo, 'max': hi, **({'integer': True} if integer else {})}


def _keyed(lo, hi):
    return {'type': 'keyed', 'min': lo, 'max': hi}


def _point(lo, hi, keyed=True):
    return {'type': 'keyed_point' if keyed else 'point', 'min': lo, 'max': hi}


def _json(hint):
    return {'type': 'json', 'hint': hint}


_EASE = _choice(e for e in local_fx.KEY_EASES if e != 'hold')   # a cubic-bezier [x1, y1, x2, y2] is shown as JSON
_BOOL = {'type': 'bool'}
_REGION = _json('[x0, y0, x1, y1] (fractions of the frame, x1 > x0, y1 > y0)')


def _displacement(k):
    """local_fx._displacement, or None where it does not take the field."""
    if k in local_fx.CHOICES:
        return _choice(local_fx.CHOICES[k])
    if k in local_fx.KEYED:
        return _point(*local_fx.KEYED[k]) if k == 'offset' else _keyed(*local_fx.KEYED[k])
    if k in ('x', 'y'):
        return _choice(local_fx.CHANNELS)
    if k == 'clip':
        return {'type': 'text', 'from': 'clips', 'hint': 'the id of a clip in clips'}
    if k == 'neutral':
        return _json('a level 0..255, or "mean"')
    if k == 'drift':
        return _point(-1e5, 1e5, keyed=False)
    if k == 'region':
        return _REGION
    if k in local_fx.TURBULENT:
        return _num(*local_fx.TURBULENT[k])
    return None


def _distort(name, k):
    m = fx_distort
    if (name, k) in m.CHOICES:
        return _choice(m.CHOICES[name, k])
    if k in m.KEYED:
        return _keyed(*m.KEYED[k])
    if k in m.POINTS:
        return _point(0, 1)
    if k == 'ease':
        return _EASE
    if k == 'pin':
        return _BOOL
    if k in m.RANGES:
        return _num(*m.RANGES[k], integer=k == 'segments')
    if k == 'at':
        return _num(0, TIME)
    return _displacement(k)


def _light(name, k):
    m = fx_light
    if k in m.CHOICES:
        return _choice(m.CHOICES[k])
    if k == 'position' and name == 'local_light_sweep':
        return _keyed(-1, 2)
    if k in m.POINTS:
        return _point(*m.POINTS[k])
    if k in m.KEYED:
        return _keyed(*m.KEYED[k])
    if k == 'tint':
        return {'type': 'color', 'none': True}
    if k == 'color':
        return {'type': 'color'}
    if k == 'ease':
        return _EASE
    return _num(*m.PLAIN[k], integer=k in m.INTEGER)


def _time(name, k):
    m = fx_time
    if k == 'operator':
        return _choice(m.OPERATORS)
    if k == 'map':
        return _choice(m.MAPS)
    if k == 'max_displacement':
        return _keyed(0, 60)
    if k == 'invert':
        return _BOOL
    if k == 'center':
        return _point(0, 1, keyed=False)
    if k in ('clip', 'src', 'speed', 'loop'):
        return _displacement(k)
    return _num(*m.RANGES[k], integer=k in m.INTEGER)


def _blur(name, k):
    m = fx_blur
    if k in m.CHOICES:
        return _choice(m.CHOICES[k])
    if (name, k) in m.KEYED_BY_EFFECT:
        return _keyed(*m.KEYED_BY_EFFECT[name, k])
    if k in m.KEYED:
        return _keyed(*m.KEYED[k])
    if k == 'center':
        return _json('a y fraction (0..1) or [x, y], either keyframed') if name == 'local_tilt_shift' else _point(0, 1)
    if k in m.BOOLS:
        return _BOOL
    if k in m.RANGES:
        return _num(*m.RANGES[k])
    if k == 'feather' and name == 'local_tilt_shift':
        return _num(0, 1)
    return _displacement(k)


def _stylize(name, k):
    m = fx_stylize
    if k in m.CHOICES:
        return _choice(m.CHOICES[k])
    if k in m.KEYED:
        return _keyed(*m.KEYED[k])
    if k in m.POINTS:
        return _point(*m.POINTS[k])
    if k in m.BOOLS:
        return _BOOL
    if k == 'seed':
        return _num(-1e9, 1e9, integer=True)
    if k == 'at':
        return _num(0, TIME)
    return _displacement(k)


def _generate(name, k):
    m = fx_generate
    choices = m.CHOICES.get((name, k), m.CHOICES.get(k))
    if choices:
        return _choice(choices)
    if k in m.POINTS:
        return _point(-1, 2)
    if k == 'offset':
        return _point(-1e5, 1e5)
    if k in m.KEYED:
        return _keyed(*m.KEYED[k])
    if k in m.COLOURS:
        return {'type': 'color', **({'none': True} if k == 'tint' else {})}
    if k == 'invert':
        return _BOOL
    return _num(*m.PLAIN[k], integer=k in m.INTEGER)


def _color(name, k):
    m = fx_color
    if k in m.RGB:
        return {**_num(*m.RGB[k]), 'or': '[r, g, b]'}
    if k == 'saturation':
        return _num(0, 4)
    if k in ('mix', 'intensity'):
        return _keyed(0, 1)
    if k == 'at':
        return _num(0, TIME)
    if k in ('master', 'red', 'green', 'blue'):
        return _json(f'2..{m.MAX_POINTS} points [x, y] (0..1) with increasing x')
    if k == 'lut':
        return {'type': 'text', 'hint': 'a .cube file inside the project (a relative path)'}
    return None


def _base(name, k):
    """local_fx.local_effect's own loop, for the effects outside the packs."""
    if name in ('local_turbulent_displace', 'local_displacement_map'):
        spec = _displacement(k)
        if spec:
            return spec
    if k in ('ink', 'paper', 'color', 'fill'):
        return {'type': 'color'}
    if k in local_fx.CURVES:
        lo, hi = local_fx.CURVES[k]
        return _json(f'per-frame values from the shot start, 1..{local_fx.MAX_CURVE} numbers in {lo}..{hi}')
    if k in ('mirror', 'continuous'):
        return _BOOL
    if k == 'glow_mode':
        return _choice(('screen', 'add'))
    if k == 'dir':
        return _choice(('left', 'right', 'up', 'down'))
    if k == 'mode':
        return _choice(('paper', 'filmstrip'))
    if k in ('center', 'pos'):
        return _point(0, 1, keyed=False)
    if k == 'family':
        return {'type': 'text', 'from': 'fonts', 'hint': 'a font declared in the timeline\'s fonts'}
    if k == 'text':
        return {'type': 'text'}
    lo, hi = local_fx.RANGES[k]
    return _num(lo, hi, integer=k in local_fx.INTEGER)


_PACKS = ((fx_distort, _distort), (fx_light, _light), (fx_time, _time), (fx_blur, _blur), (fx_stylize, _stylize),
          (fx_generate, _generate), (fx_color, _color))
# fields an effect cannot do without (the validator names them when they are missing): the inspector asks for them
# before adding the effect. A field with `from` is picked from the timeline's clips or declared fonts.
REQUIRED = {'local_scramble_text': ['text', 'family'], 'local_displacement_map': ['clip'], 'local_lut': ['lut']}
# what a newly added effect starts with, besides its required fields (local_curves needs one curve: the identity)
START = {'local_curves': {'master': [[0, 0], [1, 1]]}}
# local_shader takes the params its plugin declares; the inspector leaves it to the timeline JSON box
SKIPPED = ('local_shader',)


def field_spec(name, k):
    for pack, spec in _PACKS:
        if name in pack.SPECS:
            out = spec(name, k)
            break
    else:
        out = _base(name, k)
    if out is None:
        raise KeyError(f'{name}.{k}: no control type')
    return out


def schema():
    effects = {}
    for name, fields in local_fx.SPECS.items():
        if name in SKIPPED:
            continue
        pack = next((p.__name__.rsplit('.', 1)[1] for p, _ in _PACKS if name in p.SPECS), 'local_fx')
        effects[name] = {'pack': pack, 'fields': {k: field_spec(name, k) for k in fields.split()},
                         'required': REQUIRED.get(name, []), 'start': START.get(name, {})}
    return {'effects': effects, 'eases': list(local_fx.KEY_EASES), 'max_keys': local_fx.MAX_KEYS, 'time_max': TIME,
            'time_basis': 'seconds from the shot start, minus at'}
