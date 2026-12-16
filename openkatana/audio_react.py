"""Audio-reactive parameters: any effect parameter that takes keyframes can instead follow the sound,
{"audio": "mix" or a track index, "band": "full" | "bass" | "mid" | "treble", "min", "max", "attack", "release",
"threshold"}. At each frame it takes min + (max - min) x the band's level.

The level is computed here, from the samples, once per binding: the band's RMS over a Hann window two frames long
centred on the frame, as a fraction of the 99.5th-percentile level of the whole edit (so the loud parts reach 1 and one
spike does not flatten the rest; a band that never rises above -50 dBFS RMS is measured against -50 dBFS instead, so
near-silence stays near 0), clipped to 1, then raised from `threshold` (below it, 0) and smoothed with one-pole
attack and release times. The values are attached to the in-memory timeline the page draws (`_envelopes`), never saved,
and cached in .openkatana/cache by the audio and the binding."""
import hashlib
import json
from pathlib import Path

import numpy as np

from .contracts import ContractError, fields, number

BANDS = {'full': (20, 20000), 'bass': (20, 250), 'mid': (250, 4000), 'treble': (4000, 20000)}
RATE = 48000
FLOOR = 10 ** (-50 / 20)   # RMS of -50 dBFS


def is_binding(v) -> bool:
    return isinstance(v, dict) and 'audio' in v


def validate_binding(v, loc, lo, hi):
    """Check a binding's own fields; min and max must be values the parameter accepts."""
    fields(v, 'audio band min max attack release threshold', loc)
    source = v.get('audio')
    if source != 'mix' and (isinstance(source, bool) or not isinstance(source, int) or not 0 <= source <= 63):
        raise ContractError(f'{loc}.audio: "mix" or a track index of audio.tracks')
    if v.get('band', 'full') not in BANDS:
        raise ContractError(f'{loc}.band: ' + ', '.join(BANDS))
    for k in ('min', 'max'):
        if k not in v:
            raise ContractError(f'{loc}: {k} is required (the value at silence and at full level)')
        number(v[k], f'{loc}.{k}', lo, hi)
    number(v.get('attack', .01), f'{loc}.attack', 0, 5)
    number(v.get('release', .15), f'{loc}.release', 0, 10)
    number(v.get('threshold', 0), f'{loc}.threshold', 0, .99)


def key(v) -> str:
    return json.dumps([v['audio'], v.get('band', 'full'), v.get('attack', .01), v.get('release', .15), v.get('threshold', 0)])


def _items(edit):
    for shot in edit.get('shots', []):
        yield from (shot.get('fx') or {}).values()
        yield from shot.get('layers', [])
    yield from (edit.get('post') or {}).values()


def bindings(edit) -> dict:
    """{key: binding} for every binding in the timeline's effects."""
    found = {}
    for params in _items(edit):
        if isinstance(params, dict):
            for v in params.values():
                if is_binding(v):
                    found[key(v)] = v
    return found


def check(edit):
    """Bindings need the timeline's audio: a mix for "mix" or a track index, or a copied soundtrack for "mix"."""
    found = bindings(edit)
    if not found:
        return
    audio = edit.get('audio')
    if not audio:
        raise ContractError('An effect follows the audio, but the timeline has no audio')
    tracks = audio.get('tracks', []) if audio.get('mode') == 'mix' else []
    for v in found.values():
        if v['audio'] != 'mix' and v['audio'] >= len(tracks):
            raise ContractError(f'An effect follows audio track {v["audio"]}, but audio.tracks has {len(tracks)}'
                                + ('' if audio.get('mode') == 'mix' else ' (a copied soundtrack is "mix")'))


def _samples(edit, root, source):
    """(n,) mono samples at 48 kHz over the edit: the mix before limiter and loudness, or one placed track."""
    from .audio import _blocks, expanded, plan_tracks
    from .contracts import local_path
    import subprocess
    c = edit['canvas']; duration = c['frames'] / c['fps']; n = round(duration * RATE); audio = edit['audio']
    if audio.get('mode') == 'copy':
        raw = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(local_path(root, audio['src'])), '-ac', '1',
                              '-ar', str(RATE), '-t', str(duration), '-f', 'f32le', '-'], capture_output=True, check=True,
                             stdin=subprocess.DEVNULL).stdout
        x = np.frombuffer(raw, dtype='<f4')
        return np.pad(x, (0, max(0, n - len(x))))[:n]
    full = expanded(audio, root); plan = plan_tracks(full, root, duration)
    if source != 'mix':
        plan = plan[source:source + 1]
    gain = audio.get('gain', 1) if source == 'mix' else 1   # one mono signal is kept, never every track in stereo
    parts = [(sum(tracks) * gain).mean(axis=1) for tracks, _wets in
             _blocks({**full, 'duck': [] if source != 'mix' else full.get('duck', [])}, duration, plan, returns=False)]
    return np.concatenate(parts)


def envelope(x, fps, frames, band='full', attack=.01, release=.15, threshold=0):
    """The 0..1 level of `band` in samples `x` at each of `frames` frames (see the module docstring)."""
    spf = RATE / fps; win = max(256, int(round(2 * spf))); size = 1 << int(np.ceil(np.log2(win)))
    lo, hi = BANDS[band]; freqs = np.fft.rfftfreq(size, 1 / RATE); keep = (freqs >= lo) & (freqs < hi)
    hann = np.hanning(win).astype(np.float64); norm = np.sqrt((hann ** 2).sum())
    padded = np.pad(x.astype(np.float64), (win, win))
    level = np.zeros(frames)
    for f in range(frames):
        centre = int(round((f + .5) * spf)) + win
        seg = padded[centre - win // 2: centre - win // 2 + win] * hann
        spectrum = np.fft.rfft(seg, size)
        level[f] = np.sqrt((np.abs(spectrum[keep]) ** 2).sum() * 2) / (norm * np.sqrt(size))
    top = max(np.percentile(level, 99.5), FLOOR)   # a band never louder than FLOOR is never scaled up to full level
    v = np.clip(level / top, 0, 1)
    if threshold:
        v = np.clip((v - threshold) / (1 - threshold), 0, 1)
    out = np.zeros(frames); state = 0.0
    up = 1 - np.exp(-1 / (fps * attack)) if attack > 0 else 1.0
    down = 1 - np.exp(-1 / (fps * release)) if release > 0 else 1.0
    for f in range(frames):
        state += (up if v[f] > state else down) * (v[f] - state); out[f] = state
    return np.round(out, 4)


def _cache_name(edit, root, k):
    from .contracts import local_path
    from .audio import expanded, source_paths
    stamp = []
    for src in sorted(set(source_paths(expanded(edit['audio'], root)))):
        st = local_path(root, src).stat(); stamp.append([src, st.st_size, st.st_mtime_ns])
    blob = json.dumps([edit['audio'], edit['canvas']['fps'], edit['canvas']['frames'], stamp, k], sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:32] + '.json'


def attach(edit, root):
    """A copy of the validated timeline with `_envelopes` for its bindings (the same timeline when it has none)."""
    found = bindings(edit)
    if not found:
        return edit
    check(edit)
    root = Path(root); cache = root / '.openkatana' / 'cache' / 'envelopes'; out = {}; samples = {}
    c = edit['canvas']
    for k, v in found.items():
        path = cache / _cache_name(edit, root, k)
        if path.is_file():
            try:
                out[k] = json.loads(path.read_text(encoding='utf-8')); continue
            except ValueError:
                pass
        if v['audio'] not in samples:
            samples[v['audio']] = _samples(edit, root, v['audio'])
        values = envelope(samples[v['audio']], c['fps'], c['frames'], v.get('band', 'full'), v.get('attack', .01),
                          v.get('release', .15), v.get('threshold', 0)).tolist()
        cache.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.tmp'); tmp.write_text(json.dumps(values), encoding='utf-8'); tmp.replace(path)
        out[k] = values
    page = json.loads(json.dumps(edit))   # the page's copy: each binding learns its envelope's key
    for params in _items(page):
        if isinstance(params, dict):
            for v in params.values():
                if is_binding(v):
                    v['_key'] = key(v)
    page['_envelopes'] = out
    return page
