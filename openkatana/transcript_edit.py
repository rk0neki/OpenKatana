"""Transcript-based dialogue editing: cut a talking-head recording by editing its words.

Give the words file of a recording (transcribe_audio writes one; any {start, end, word} list works) and either
  - `text`: the transcript as you want it heard, with words deleted and passages moved. Each run of words is matched
    to the recording (the longest matching run, the nearest one after the previous match when a phrase repeats). A
    word that is not in the recording is refused: the edit can only use recorded speech. Or
  - `ranges`: [[first, last], ...] word numbers to play, in order (the listing numbers them).
Fillers (um, uh, ...) can be dropped and pauses longer than `max_gap` cut short. Every piece becomes a shot on the
recording's clip with a matching slice of its audio, cut on frame boundaries so picture and sound stay together; the
audio is written as one WAV with 5 ms fades at each cut. The result is a timeline proposal (not saved), the edit's
words re-timed for make_captions, and a list of what was cut."""
import hashlib
import json
import re
import subprocess
import wave
from pathlib import Path

import numpy as np

from .contracts import ContractError, local_path, number

FILLERS = ('um', 'umm', 'uh', 'uhh', 'uhm', 'erm', 'er', 'ah', 'hmm', 'mm', 'mhm')
RATE = 48000
FADE = 240   # samples (5 ms)


def norm(word):
    return re.sub(r"[^\w']+", '', word.lower()).strip("'")


def listing(words, gap=1.0):
    """Numbered lines of the transcript, a new line after a sentence end or a pause longer than `gap` seconds."""
    lines, start = [], 0
    for i, (t0, t1, w) in enumerate(words):
        end = i == len(words) - 1 or re.search(r'[.!?]["\')\]]*$', w) or words[i + 1][0] - t1 > gap
        if end:
            lines.append({'first': start, 'last': i, 'start': round(words[start][0], 3), 'end': round(t1, 3),
                          'text': ' '.join(x[2] for x in words[start:i + 1])})
            start = i + 1
    return lines


def match(words, text):
    """[(first, last)] word ranges that spell `text`, in its order; raises on words the recording does not have."""
    tokens = [norm(w) for _t0, _t1, w in words]
    wanted = [t for t in (norm(x) for x in text.split()) if t]
    if not wanted:
        raise ContractError('text: no words')
    where = {}
    for i, t in enumerate(tokens):
        where.setdefault(t, []).append(i)
    runs, missing, i, after = [], [], 0, 0
    while i < len(wanted):
        best = None
        for s in where.get(wanted[i], []):
            n = 0
            while i + n < len(wanted) and s + n < len(tokens) and tokens[s + n] == wanted[i + n]:
                n += 1
            # longest run first; then the nearest at or after the previous match; then the earliest
            key = (-n, 0 if s >= after else 1, abs(s - after))
            if best is None or key < best[0]:
                best = (key, s, n)
        if best is None:
            missing.append(wanted[i]); i += 1; continue
        _key, s, n = best
        runs.append((s, s + n - 1)); i += n; after = s + n
    if missing:
        raise ContractError(f'text: {len(missing)} word(s) are not in the recording, and an edit can only use recorded speech: '
                            + ', '.join(dict.fromkeys(missing[:20])))
    return runs


def pieces(words, runs, fillers, max_gap, pad, total):
    """Source intervals [(start, end, first, last)] for the runs: fillers dropped, long pauses split, padded into the
    neighbouring silence by at most half of it."""
    n, out = len(words), []
    keep = [k for a, b in runs for k in range(a, b + 1) if norm(words[k][2]) not in fillers]
    for k in keep:   # a piece is a run of neighbouring words, split where a pause is longer than max_gap
        if out and k == out[-1][-1] + 1 and (max_gap is None or words[k][0] - words[k - 1][1] <= max_gap):
            out[-1].append(k)
        else:
            out.append([k])
    result = []
    for g in out:
        p, q = g[0], g[-1]
        before = words[p][0] - (words[p - 1][1] if p > 0 else 0)
        after = (words[q + 1][0] if q + 1 < n else total) - words[q][1]
        start = max(0, words[p][0] - min(pad, max(0, before) / 2 if p > 0 else words[p][0]))
        end = min(total, words[q][1] + min(pad, max(0, after) / 2 if q + 1 < n else max(0, after)))
        result.append((start, end, p, q))
    return result


def _decode(path, start, seconds):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-ss', f'{start:.6f}', '-i', str(path), '-t', f'{seconds:.6f}', '-vn', '-ac', '2',
                          '-ar', str(RATE), '-f', 'f32le', '-'], capture_output=True)
    if raw.returncode:
        raise ContractError(f'Could not read the recording\'s audio: {raw.stderr.decode(errors="replace").strip()[:300]}')
    return np.frombuffer(raw.stdout, np.float32).reshape(-1, 2)


def build(root, asset, words, runs, fillers=FILLERS, max_gap=None, pad=.08, fps=None, width=None, height=None, sound=None):
    """`sound`: the asset whose audio to cut (default the video asset itself); its time 0 must be the video's."""
    clip = asset['clip']; media = local_path(root, (sound or asset)['path'])
    fps = fps or clip['fps']; total = clip['n'] / clip['fps']
    cut = pieces(words, runs, set(fillers), max_gap, pad, total)
    if not cut:
        raise ContractError('The edit keeps no words')
    shots, frame, placed = [], 0, []
    for start, end, p, q in cut:
        n = max(1, round((end - start) * fps))
        if start + n / fps > total:   # the last frame would run past the recording: start earlier
            start = max(0, total - n / fps)
        shots.append({'f0': frame, 'f1': frame + n, 'clip': asset['id'], 'src': round(start, 6), 'speed': 1})
        placed.append((start, frame, n, p, q)); frame += n
    # One audio file: each piece's samples, cut at the same frame boundaries as the picture.
    key = hashlib.sha256(json.dumps([(sound or asset)['sha256'], [(round(s, 6), f, n) for s, f, n, _p, _q in placed], fps]).encode()).hexdigest()[:16]
    wav = root / 'media' / f'transcript-edit-{key}.wav'
    if not wav.is_file():
        chunks = []
        for start, f, n, _p, _q in placed:
            count = round((f + n) * RATE / fps) - round(f * RATE / fps)
            a = _decode(media, start, count / RATE)
            if not len(a) and not chunks:
                raise ContractError(f'{(sound or asset)["name"]} has no sound to cut. Import the whole file (an excerpt import '
                                    'keeps only the picture), or pass audio: an audio asset imported with the same start')
            a = np.concatenate([a, np.zeros((max(0, count - len(a)), 2), np.float32)])[:count].copy()
            ramp = np.linspace(0, 1, min(FADE, count // 2), dtype=np.float32)[:, None]
            if len(ramp):
                a[:len(ramp)] *= ramp; a[-len(ramp):] *= ramp[::-1]
            chunks.append(a)
        pcm = (np.clip(np.concatenate(chunks), -1, 1) * 32767).round().astype('<i2')
        wav.parent.mkdir(exist_ok=True)
        tmp = wav.with_suffix('.tmp')
        with wave.open(str(tmp), 'wb') as w:
            w.setnchannels(2); w.setsampwidth(2); w.setframerate(RATE); w.writeframes(pcm.tobytes())
        tmp.replace(wav)
    timeline = {'canvas': {'w': width or clip['w'], 'h': height or clip['h'], 'fps': fps, 'frames': frame},
                'clips': {asset['id']: clip}, 'shots': shots,
                'audio': {'mode': 'mix', 'tracks': [{'src': wav.relative_to(root).as_posix()}]}}
    retimed, segments = [], []
    for start, f, n, p, q in placed:
        t0 = f / fps
        for k in range(p, q + 1):
            retimed.append({'start': round(t0 + max(0, words[k][0] - start), 3), 'end': round(t0 + min(n / fps, words[k][1] - start), 3),
                            'word': words[k][2]})
        segments.append({'source': [round(start, 3), round(start + n / fps, 3)], 'frames': [f, f + n], 'words': [p, q],
                         'text': ' '.join(w for _a, _b, w in words[p:q + 1])})
    kept = sum(q - p + 1 for _s, _f, _n, p, q in placed)
    fillers_cut = sum(1 for a, b in runs for k in range(a, b + 1) if norm(words[k][2]) in set(fillers))
    return timeline, retimed, {'segments': segments, 'cuts': len(placed) - 1, 'duration': round(frame / fps, 3),
                               'recording': round(total, 3), 'words_kept': kept, 'words_cut': len(words) - kept,
                               'fillers_cut': fillers_cut}
