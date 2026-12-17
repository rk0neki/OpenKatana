"""Shader plugins: a GLSL fragment shader plus a manifest declaring its parameters, used as the `local_shader` effect
(fx key or layer) or a transition (`"type": "shader"`). Drawn by web/shaders.js in WebGL2; docs/SHADERS.md.

A plugin is `<name>.shader.json` in the project:
  {"openkatana_shader": 1, "name": "ripple", "kind": "effect" | "transition", "glsl": "ripple.frag",
   "params": {"amount": {"type": "float", "min": 0, "max": 1, "default": 0.3}, ...}}
`glsl` is relative to the manifest. The shader is only a body: OpenKatana writes `#version 300 es`, the precision, the
inputs (v_uv, u_resolution, u_time, u_frame, u_progress, u_image or u_from/u_to) and one `p_<name>` uniform per param,
so a plugin cannot declare its own uniforms, samplers, extensions or version. A shader reads only the frames and
values it is given: it has no access to files, the network or page script."""
import json
import re
from pathlib import Path

from .contracts import ContractError, color, fields, local_path, number

TYPES = {'float': 'float', 'int': 'int', 'vec2': 'vec2', 'color': 'vec3', 'bool': 'bool'}
KINDS = ('effect', 'transition')
RESERVED = {'type', 'src', 'mix', 'at', 'd', 'align', 'phase', 'order'}
MAX_GLSL = 64 * 1024
FORBIDDEN = ((r'#\s*version', '#version'), (r'#\s*extension', '#extension'), (r'\buniform\b', 'uniform declarations'),
             (r'#\s*include', '#include'))


def _manifest_path(src, where):
    if not isinstance(src, str) or not src.endswith('.shader.json') or src.startswith(('/', '\\')) or '..' in src.replace('\\', '/').split('/'):
        raise ContractError(f'{where}.src: a .shader.json file inside the project (a relative path)')


def load(root, src, where='shader'):
    """(manifest, glsl text, glsl project path) for a plugin, checked."""
    _manifest_path(src, where)
    path = local_path(root, src)
    if not path.is_file():
        raise ContractError(f'{where}.src: {src} is not in the project')
    try:
        m = json.loads(path.read_text(encoding='utf-8'))
    except ValueError as e:
        raise ContractError(f'{where}.src: {src} is not JSON ({e})') from None
    check_manifest(m, src)
    glsl_rel = (Path(src).parent / m['glsl']).as_posix()
    glsl_path = local_path(root, glsl_rel)
    if not glsl_path.is_file():
        raise ContractError(f'{src}: glsl {m["glsl"]} is not in the project')
    text = glsl_path.read_text(encoding='utf-8')
    check_glsl(text, glsl_rel)
    return m, text, glsl_rel


def check_manifest(m, where):
    if not isinstance(m, dict) or m.get('openkatana_shader') != 1:
        raise ContractError(f'{where}: needs "openkatana_shader": 1')
    fields(m, 'openkatana_shader name kind glsl params description', where)
    if m.get('kind') not in KINDS:
        raise ContractError(f'{where}.kind: effect or transition')
    if not isinstance(m.get('glsl'), str) or not m['glsl'].endswith(('.frag', '.glsl')) or '..' in m['glsl'].replace('\\', '/').split('/') or m['glsl'].startswith(('/', '\\')):
        raise ContractError(f'{where}.glsl: a .frag or .glsl file beside the manifest')
    params = m.get('params', {})
    if not isinstance(params, dict) or len(params) > 32:
        raise ContractError(f'{where}.params: up to 32 params')
    for name, spec in params.items():
        loc = f'{where}.params.{name}'
        if not re.fullmatch(r'[a-z][a-z0-9_]{0,31}', name) or name in RESERVED:
            raise ContractError(f'{loc}: lowercase letters, digits and underscores, not one of {", ".join(sorted(RESERVED))}')
        if not isinstance(spec, dict) or spec.get('type') not in TYPES:
            raise ContractError(f'{loc}.type: ' + ', '.join(TYPES))
        fields(spec, 'type min max default description', loc)
        kind = spec['type']
        if kind in ('float', 'int', 'vec2'):
            for k in ('min', 'max'):
                if k not in spec:
                    raise ContractError(f'{loc}: {k} is required for {kind}')
                number(spec[k], f'{loc}.{k}', integer=kind == 'int')
            if spec['min'] >= spec['max']:
                raise ContractError(f'{loc}: min must be below max')
        if 'default' not in spec:
            raise ContractError(f'{loc}: default is required')
        value(spec, spec['default'], f'{loc}.default')


def check_glsl(text, where):
    if len(text.encode()) > MAX_GLSL:
        raise ContractError(f'{where}: at most 64 KB of GLSL')
    code = re.sub(r'//[^\n]*|/\*.*?\*/', ' ', text, flags=re.S)
    for pattern, what in FORBIDDEN:
        if re.search(pattern, code):
            raise ContractError(f'{where}: {what} are written by OpenKatana; remove them from the shader')
    if not re.search(r'\bvoid\s+main\s*\(', code):
        raise ContractError(f'{where}: the shader needs void main()')


def value(spec, v, loc):
    """Check a value for a param (keyframes and audio bindings for float, int and vec2, as other effects take)."""
    from .local_fx import _keyed
    kind = spec['type']
    if kind in ('float', 'int'):
        _keyed(v, loc, spec['min'], spec['max'])
        if kind == 'int' and isinstance(v, (int, float)) and not isinstance(v, bool) and v != int(v):
            raise ContractError(f'{loc}: a whole number')
    elif kind == 'vec2':
        _keyed(v, loc, spec['min'], spec['max'], point=True)
    elif kind == 'color':
        color(v, loc)
    elif not isinstance(v, bool):
        raise ContractError(f'{loc}: true or false')


def items(edit):
    """(where, kind, spec) for every shader use: fx keys, layers, post and transitions."""
    for i, shot in enumerate(edit.get('shots', [])):
        if isinstance((shot.get('fx') or {}).get('local_shader'), dict):
            yield f'shots[{i}].fx.local_shader', 'effect', shot['fx']['local_shader']
        for j, layer in enumerate(shot.get('layers', [])):
            if isinstance(layer, dict) and layer.get('type') == 'local_shader':
                yield f'shots[{i}].layers[{j}]', 'effect', layer
        if isinstance(shot.get('transition'), dict) and shot['transition'].get('type') == 'shader':
            yield f'shots[{i}].transition', 'transition', shot['transition']
    if isinstance((edit.get('post') or {}).get('local_shader'), dict):
        yield 'post.local_shader', 'effect', edit['post']['local_shader']


def shape(spec, where, kind):
    """Checks that need no project: the src and the reserved fields."""
    if not isinstance(spec, dict):
        raise ContractError(f'{where}: {{src, ...params}}')
    _manifest_path(spec.get('src'), where)
    if kind == 'effect':
        if 'mix' in spec:
            from .local_fx import _keyed
            _keyed(spec['mix'], where + '.mix', 0, 1)
        if 'at' in spec:
            number(spec['at'], where + '.at', 0, 3600)


def check(edit, root):
    """With the project: each use names a plugin of the right kind and only its params, with valid values."""
    for where, kind, spec in items(edit):
        if root is None:
            continue
        m, _text, _rel = load(root, spec['src'], where)
        if m['kind'] != kind:
            raise ContractError(f'{where}: {spec["src"]} is a {m["kind"]} shader, used as a {kind}')
        reserved = {'type', 'src', 'mix', 'at'} | ({'d', 'align'} if kind == 'transition' else {'phase', 'order'})
        unknown = sorted(set(spec) - reserved - set(m.get('params', {})))
        if unknown:
            raise ContractError(f'{where}: {spec["src"]} has no params {", ".join(unknown)} (it takes {", ".join(m.get("params", {})) or "none"})')
        for name, p in m.get('params', {}).items():
            if name in spec:
                value(p, spec[name], f'{where}.{name}')


def files(edit, root) -> list:
    """Project files the page reads for shaders (manifests and GLSL), for the render's input manifest."""
    out = []
    for _where, _kind, spec in items(edit):
        _m, _text, rel = load(root, spec['src'])
        for f in (spec['src'], rel):
            if f not in out:
                out.append(f)
    return out
