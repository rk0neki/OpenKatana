"""Templates: a timeline with named slots, filled from a table of rows to make one project and render per row
(campaign variants, localised versions, lyric videos).

A template is a folder or a `.oktemplate` file (a zip of the same folder) holding:

- `template.json`: {"openkatana_template": 1, "name", "description", "params": {name: spec}, "timeline": {...}}
- `files/` (optional): fonts, logos and other fixed media, copied into each project at the same relative path, so the
  timeline names them as usual (`files/fonts/Title.ttf` is `fonts/Title.ttf` in the project).

A param spec has a `type`:
  text {default, max_length (200)}, number {default, min, max, integer}, bool {default}, color {default},
  choice {options, default}, media {kinds: [image, video, audio] (all), default: a file in files/}.

Anywhere in the timeline, a string that is exactly "{{name}}" becomes the value with its type (a number stays a
number). Inside longer text, {{name}} is replaced by the value as text. A media value is imported into the project:
"{{photo.clip}}" is its clip (for `clips`), "{{photo}}" or "{{photo.path}}" its project path (for audio `src`),
"{{photo.id}}" its asset id (for native `asset_id`). Keys are never templated. A name that is not a param is an error.
"""
import csv
import io
import json
import re
import shutil
import zipfile
from pathlib import Path

from .contracts import ContractError, fields, number

TYPES = ('text', 'number', 'bool', 'color', 'choice', 'media')
KINDS = ('image', 'video', 'audio')
NAME = re.compile(r'[a-z_][a-z0-9_]{0,39}')
WHOLE = re.compile(r'^\{\{\s*([a-z_][a-z0-9_]*)(?:\.(clip|path|id))?\s*\}\}$')
INLINE = re.compile(r'\{\{\s*([a-z_][a-z0-9_]*)(?:\.(clip|path|id))?\s*\}\}')
MAX_ROWS = 500
MAX_FILES, MAX_BYTES = 2000, 2 * 1024 ** 3


class Template:
    def __init__(self, manifest, files):
        self.manifest, self.files = manifest, files   # files: {relative path: bytes loader}

    @property
    def params(self):
        return self.manifest['params']


def _check_manifest(m):
    if not isinstance(m, dict) or m.get('openkatana_template') != 1:
        raise ContractError('template.json: needs "openkatana_template": 1')
    fields(m, 'openkatana_template name description params timeline', 'template')
    if not isinstance(m.get('name'), str) or not m['name'].strip():
        raise ContractError('template.name: a short name')
    if not isinstance(m.get('timeline'), dict):
        raise ContractError('template.timeline: the timeline, with {{param}} slots')
    params = m.get('params', {})
    if not isinstance(params, dict) or len(params) > 100:
        raise ContractError('template.params: up to 100 named params')
    for name, spec in params.items():
        where = f'template.params.{name}'
        if not NAME.fullmatch(name):
            raise ContractError(f'{where}: names use lowercase letters, digits and underscores')
        if not isinstance(spec, dict) or spec.get('type') not in TYPES:
            raise ContractError(f'{where}.type: ' + ', '.join(TYPES))
        allowed = {'text': 'default max_length', 'number': 'default min max integer', 'bool': 'default',
                   'color': 'default', 'choice': 'options default', 'media': 'kinds default'}[spec['type']]
        fields(spec, 'type description ' + allowed, where)
        if spec['type'] == 'choice' and (not isinstance(spec.get('options'), list) or not spec['options']):
            raise ContractError(f'{where}.options: a list of the allowed values')
        if spec['type'] == 'media' and any(k not in KINDS for k in spec.get('kinds', KINDS)):
            raise ContractError(f'{where}.kinds: any of ' + ', '.join(KINDS))
        if 'default' in spec and spec['type'] != 'media':
            coerce(spec, spec['default'], f'{where}.default')
    used = set()

    def walk(v):
        if isinstance(v, str):
            used.update(n for n, _part in INLINE.findall(v))
        elif isinstance(v, list):
            for x in v:
                walk(x)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
    walk(m['timeline'])
    unknown = sorted(used - set(params))
    if unknown:
        raise ContractError('template.timeline uses unknown params: ' + ', '.join(unknown))
    return sorted(set(params) - used)


MANAGED = ('project.json', 'timeline.json', 'comments.json')   # the project's own state, written only by its tools
MANAGED_DIRS = ('.openkatana', 'history', 'media')


def _safe(name):
    parts = Path(name).parts
    if not name or name.startswith(('/', '\\')) or Path(name).is_absolute() or '..' in parts or ':' in name:
        raise ContractError(f'template file {name!r}: a relative path inside the template')
    return Path(*parts)


def _file(name):
    """A template file's path in the project, refusing the project's managed files and folders."""
    path = _safe(name); first = path.parts[0].lower()
    if (len(path.parts) == 1 and first in MANAGED) or first in MANAGED_DIRS or first.endswith('.lock'):
        raise ContractError(f'template file {name!r}: {path.parts[0]} belongs to the project; put template files elsewhere')
    return path


def load(path) -> Template:
    """Read a template folder or .oktemplate file, checking every path and the size."""
    path = Path(path).expanduser().resolve()
    files = {}
    if path.is_dir():
        manifest = json.loads((path / 'template.json').read_text(encoding='utf-8'))
        base = path / 'files'
        if base.is_dir():
            for f in sorted(base.rglob('*')):
                if f.is_symlink():
                    raise ContractError(f'template file {f.name}: links are not allowed')
                if f.is_file():
                    files[f.relative_to(base).as_posix()] = f.read_bytes
    elif path.is_file() and path.suffix.lower() == '.oktemplate':
        archive = zipfile.ZipFile(path)
        infos = archive.infolist()
        if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_BYTES:
            raise ContractError(f'template: at most {MAX_FILES} files and 2 GB')
        names = {i.filename for i in infos}
        if 'template.json' not in names:
            raise ContractError('template: template.json is missing')
        manifest = json.loads(archive.read('template.json').decode('utf-8'))
        for info in infos:
            name = info.filename
            if name.endswith('/') or name == 'template.json':
                continue
            if not name.startswith('files/'):
                raise ContractError(f'template file {name!r}: only template.json and files/ belong in a template')
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ContractError(f'template file {name!r}: links are not allowed')
            rel = _safe(name[len('files/'):]).as_posix()
            files[rel] = (lambda n=name: archive.read(n))
    else:
        raise ContractError('template: a folder with template.json, or a .oktemplate file')
    for rel in files:
        _file(rel)
    _check_manifest(manifest)
    return Template(manifest, files)


def pack(folder, target) -> dict:
    """Write a template folder as a .oktemplate file (checked first)."""
    folder = Path(folder).resolve(); target = Path(target).resolve()
    if target.suffix.lower() != '.oktemplate':
        raise ContractError('target: a .oktemplate file name')
    if target.exists():
        raise ContractError('target exists; templates are never overwritten')
    template = load(folder)
    tmp = target.with_suffix('.tmp')
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('template.json', json.dumps(template.manifest, indent=1, ensure_ascii=False))
        for rel, read in template.files.items():
            z.writestr('files/' + rel, read())
    tmp.replace(target)
    return {'template': str(target), 'files': len(template.files), 'params': sorted(template.params)}


def coerce(spec, value, where):
    """A row's value (JSON or CSV text) as the param's type."""
    kind = spec['type']
    if kind == 'text':
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            raise ContractError(f'{where}: text')
        value = str(value)
        if len(value) > spec.get('max_length', 200):
            raise ContractError(f'{where}: at most {spec.get("max_length", 200)} characters')
        return value
    if kind == 'number':
        if isinstance(value, str):
            try:
                value = float(value) if not spec.get('integer') else int(value)
            except ValueError:
                raise ContractError(f'{where}: a number') from None
        number(value, where, spec.get('min'), spec.get('max'), integer=bool(spec.get('integer')))
        return int(value) if spec.get('integer') else value
    if kind == 'bool':
        if isinstance(value, str) and value.strip().lower() in ('true', 'yes', '1', 'false', 'no', '0'):
            return value.strip().lower() in ('true', 'yes', '1')
        if not isinstance(value, bool):
            raise ContractError(f'{where}: true or false')
        return value
    if kind == 'color':
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, list) and len(value) in (3, 4):
            return value
        raise ContractError(f'{where}: a colour ("#rrggbb", "rgb(...)", [r, g, b] or "$palette_name")')
    if kind == 'choice':
        if value not in spec['options']:
            raise ContractError(f'{where}: one of ' + ', '.join(map(str, spec['options'])))
        return value
    if not isinstance(value, str) or not value.strip():
        raise ContractError(f'{where}: a media file path')
    return value


def rows_from(rows=None, rows_file=None) -> tuple[list, Path | None]:
    """Rows as dicts: given inline, or read from a .csv (header row) or .json (a list of objects) file."""
    if (rows is None) == (rows_file is None):
        raise ContractError('Give rows or rows_file')
    base = None
    if rows_file is not None:
        path = Path(rows_file).expanduser().resolve(); base = path.parent
        text = path.read_text(encoding='utf-8-sig')
        if path.suffix.lower() == '.csv':
            rows = [dict(r) for r in csv.DictReader(io.StringIO(text))]
        elif path.suffix.lower() == '.json':
            rows = json.loads(text)
        else:
            raise ContractError('rows_file: a .csv or .json file')
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ROWS or not all(isinstance(r, dict) for r in rows):
        raise ContractError(f'rows: 1..{MAX_ROWS} objects (one per variant)')
    return rows, base


def values(template, row, where, base=None) -> dict:
    """The row's value for every param (defaults filled), checked. Unknown columns are refused, except `id`."""
    unknown = sorted(set(row) - set(template.params) - {'id'})
    if unknown:
        raise ContractError(f'{where}: unknown columns {", ".join(unknown)} (params: {", ".join(sorted(template.params))})')
    out = {}
    for name, spec in template.params.items():
        given = row.get(name)
        if given == '' and ('default' in spec or spec['type'] != 'text'):
            given = None   # an empty CSV cell takes the default
        if given is None:
            if 'default' not in spec:
                raise ContractError(f'{where}.{name}: required')
            out[name] = ('file', spec['default']) if spec['type'] == 'media' else spec['default']
            continue
        value = coerce(spec, given, f'{where}.{name}')
        if spec['type'] == 'media':
            p = Path(value).expanduser()
            if not p.is_absolute() and base is not None:
                p = base / p
            out[name] = ('source', p.resolve())
        else:
            out[name] = value
    return out


def fill(timeline, vals, media) -> dict:
    """The timeline with every slot replaced. media: {param: asset} for media params."""
    def part(name, which):
        if name in media:
            asset = media[name]
            if which == 'clip':
                if 'clip' not in asset:
                    raise ContractError(f'{{{{{name}.clip}}}}: {name} is {asset["kind"]}, not an image or video')
                return json.loads(json.dumps(asset['clip']))
            return asset['id'] if which == 'id' else asset['path']
        if which:
            raise ContractError(f'{{{{{name}.{which}}}}}: only media params have .{which}')
        return vals[name]

    def walk(v):
        if isinstance(v, str):
            m = WHOLE.match(v)
            if m:
                return part(m.group(1), m.group(2))
            def text(m):
                value = part(m.group(1), m.group(2))
                if isinstance(value, (dict, list)):
                    raise ContractError(f'{m.group(0)} cannot sit inside text')
                return str(value)
            return INLINE.sub(text, v)
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        return v
    return walk(json.loads(json.dumps(timeline)))


def check(template_path, rows=None, rows_file=None) -> dict:
    """Read and check a template, and each row if given (values only; media is checked to exist)."""
    template = load(template_path)
    unused = _check_manifest(template.manifest)
    report = {'name': template.manifest['name'], 'description': template.manifest.get('description', ''),
              'params': template.params, 'files': sorted(template.files), 'unused_params': unused}
    if rows is not None or rows_file is not None:
        table, base = rows_from(rows, rows_file)
        for i, row in enumerate(table):
            vals = values(template, row, f'rows[{i}]', base)
            for name, v in vals.items():
                if isinstance(v, tuple):
                    if v[0] == 'source' and not v[1].is_file():
                        raise ContractError(f'rows[{i}].{name}: {v[1].name} is not a file')
                    if v[0] == 'file' and v[1] not in template.files:
                        raise ContractError(f'template.params.{name}.default: {v[1]} is not in files/')
        report['rows'] = len(table)
    return report


def _key(row, i):
    k = str(row.get('id', i + 1)).strip()
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,39}', k):
        raise ContractError(f'rows[{i}].id: letters, digits, hyphens or underscores (it names the project)')
    return k


def instantiate(template, row, i, root, base):
    """Make project `root` for one row: copy the template files, import its media, fill and save the timeline.
    An existing project is reused only if it was made from the same template and row."""
    from . import projects
    from .render import read_json, write_json
    vals = values(template, row, f'rows[{i}]', base)
    stamp = {'template': template.manifest['name'], 'row': row}
    marker = root / '.openkatana' / 'template.json'
    if root.exists():
        if not marker.is_file() or read_json(marker).get('row') != json.loads(json.dumps(row)) or read_json(marker).get('template') != stamp['template']:
            raise ContractError(f'Project {root.name} already exists and was not made from this row; use another project_prefix')
        return projects.state(root), True
    projects.create(root, f'{template.manifest["name"]} {root.name}')
    try:
        for rel, read in template.files.items():
            target = root / _file(rel); target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(read())
        media = {}
        for name, v in vals.items():
            if not isinstance(v, tuple):
                continue
            source = root / _safe(v[1]) if v[0] == 'file' else v[1]
            if not source.is_file():
                raise ContractError(f'rows[{i}].{name}: {Path(str(v[1])).name} is not a file')
            asset = projects.import_asset(root, source, 'review_pending')
            kinds = template.params[name].get('kinds', KINDS)
            if asset['kind'] not in kinds:
                raise ContractError(f'rows[{i}].{name}: {asset["kind"]}, but the template takes ' + ', '.join(kinds))
            media[name] = asset
        timeline = fill(template.manifest['timeline'], vals, media)
        projects.save(root, timeline, None)
        write_json(marker, stamp)
    except Exception:
        shutil.rmtree(root, ignore_errors=True)   # a half-made project would block the retry
        raise
    return projects.state(root), False
