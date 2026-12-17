"""Optional strict review gates (audit F-OK-011). With `strict` on, start_render refuses until every source used by the
saved timeline has been looked at (preview_source or source_contact_sheet on that file) and the current timeline
revision has been previewed (preview_timeline). Records live in <project>/.openkatana/review-gates.json; they are
evidence that the images were produced for the agent, not proof of human review."""
import json
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .contracts import ContractError
from .locks import exclusive, lock_file
from .render import digest, read_json, write_json


def _path(root):
    return Path(root) / '.openkatana' / 'review-gates.json'


def load(root):
    p = _path(root)
    data = read_json(p) if p.is_file() else {}
    return {'strict': data.get('strict', False), 'inspected': data.get('inspected', {}), 'previewed': data.get('previewed', {}),
            'require_motion': data.get('require_motion', False), 'motion': data.get('motion', {}), 'mattes': data.get('mattes', {})}


@contextmanager
def changing(root):
    """Read-modify-write review-gates.json under a cross-process lock, so two recorders never lose each other's entry."""
    with exclusive(lock_file(root, 'review-gates.json'), 'Another program is updating the review records; retry in a moment'):
        data = load(root)
        yield data
        save(root, data)


def record_matte(root, mask_sha, clip_id, accepted, note=''):
    with changing(root) as data:
        data['mattes'][mask_sha] = {'clip': clip_id, 'accepted': bool(accepted), 'note': note, 'at': datetime.now(timezone.utc).isoformat()}


MATTE_FX = ('cutout', 'outline', 'contour', 'contour_glow')


def matte_clips(edit):
    """Clips whose matte the timeline renders (subject layers, contour glow, cut-out stickers)."""
    used = set()
    post = edit.get('post') or {}
    for s in edit.get('shots', []):
        fx = {**post, **(s.get('fx') or {})}
        names = {k for k, v in fx.items() if v} | {l.get('type') for l in s.get('layers', []) if isinstance(l, dict)}
        look = s.get('look', edit.get('look'))
        if isinstance(look, dict) and look.get('type') == 'studio':
            names |= {f.get('type') for f in look.get('fx', []) if isinstance(f, dict)}
        if names & set(MATTE_FX) and s.get('clip'):
            used.add(s['clip'])
    used |= {c.get('clip') for c in (edit.get('assets') or {}).get('cutouts', [])}
    return sorted(c for c in used if c in (edit.get('clips') or {}) and 'mask_dir' in edit['clips'][c])


def save(root, data):
    _path(root).parent.mkdir(parents=True, exist_ok=True); write_json(_path(root), data)


def set_strict(root, strict, require_motion=None):
    with changing(root) as data:
        data['strict'] = bool(strict)
        if require_motion is not None:
            data['require_motion'] = bool(require_motion)
    return data


def record_motion(root, revision, assessment):
    """A measured motion assessment (revise_motion) for a timeline revision."""
    with changing(root) as data:
        data['motion'][revision] = {**assessment, 'at': datetime.now(timezone.utc).isoformat()}


def record_inspection(root, source, via):
    sha = digest(source)   # hashing a large source happens before the lock
    with changing(root) as data:
        data['inspected'][sha] = {'path': str(source), 'via': via, 'at': datetime.now(timezone.utc).isoformat()}


def record_preview(root, revision, frames):
    with changing(root) as data:
        data['previewed'][revision] = {'frames': list(frames), 'at': datetime.now(timezone.utc).isoformat()}


def checklist(root, state):
    """What blocks a strict render, one entry per check: {'kind', 'text'}, with 'asset' and 'clip' for a source to
    inspect and 'clip' for a matte. Kinds: inspect, preview, matte, identity, motion. Studio can run the inspect and
    preview checks itself (with the same tools and records); the others need the agent tools their text names."""
    data = load(root)
    if not data['strict']:
        return []
    edit = state.get('timeline') or {}
    out = []
    by_frames = {a['clip']['frames_dir']: a for a in state.get('assets', []) if 'clip' in a}
    for key, clip in (edit.get('clips') or {}).items():
        asset = by_frames.get(clip.get('frames_dir'))
        if asset is None or not asset.get('sha256'):
            continue   # frames prepared outside import, or generated material (no original source file to inspect)
        record = Path(root) / '.openkatana' / 'imports' / f'{asset["id"]}.json'   # an excerpt: its original source counts too
        original = json.loads(record.read_text(encoding='utf-8')).get('sha256') if record.is_file() else None
        if asset['sha256'] not in data['inspected'] and original not in data['inspected']:
            out.append({'kind': 'inspect', 'asset': asset['id'], 'clip': key,
                        'text': f'inspect source {asset["name"]} (clip {key}) with preview_source or source_contact_sheet'})
    if state.get('revision') not in data['previewed']:
        out.append({'kind': 'preview', 'text': 'preview the current timeline revision with preview_timeline'})
    if edit.get('clips'):
        from .vision import mask_digest
        for key in matte_clips(edit):
            clip = edit['clips'][key]
            try:
                sha = mask_digest(Path(root), clip['mask_dir'], clip['n'])
            except Exception:
                continue
            rec = data['mattes'].get(sha)
            if rec is None:
                out.append({'kind': 'matte', 'clip': key,
                            'text': f'review the matte of clip {key} with review_mask (every 0.25 s and the last frame)'})
            elif not rec['accepted']:
                out.append({'kind': 'matte', 'clip': key, 'text': f'the matte of clip {key} was rejected in review: refine it '
                            '(analyze_clip masks mode refine) or re-run masks'})
    from .identity import missing as identity_missing
    out += [{'kind': 'identity', 'text': text} for text in identity_missing(root, state)]
    if data['require_motion'] and state.get('revision') not in data['motion']:
        out.append({'kind': 'motion', 'text': 'measure the current revision against the reference with revise_motion'})
    return out


def missing(root, state):
    """What blocks a strict render, as sentences (see checklist)."""
    return [check['text'] for check in checklist(root, state)]


def require(root, state):
    m = missing(root, state)
    if m:
        raise ContractError('Strict review mode: ' + '; '.join(m))
