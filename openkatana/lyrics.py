"""Align lyrics a user supplies to the word timings of a transcription, for captions that follow the singing.

Speech recognition mishears sung words, so the user's lyrics are the text and the transcription only gives timings.
The two word sequences are aligned by dynamic programming (as in a spelling diff):

- a lyric word matches a heard word when they are equal, or close in spelling (difflib ratio of at least .7);
- one lyric word may match two heard words that spell it together ("to night" for "tonight");
- heard words that are not in the lyrics (ad libs, misrecognitions) are skipped, and so are lyric words that were
  not heard.

A matched lyric word takes its heard word's times. A lyric word that was not heard gets a share of the time between
its matched neighbours, by length; these are marked `matched: false`. Each non-empty line of the lyrics is one
caption line; lines wholly in brackets ("[Chorus]", "(x2)") are section labels and are skipped."""
import re
from difflib import SequenceMatcher

from .contracts import ContractError
from .transcript_edit import norm

MATCH_RATIO = .7
MAX_CELLS = 4_000_000   # lyric words x heard words
MIN_WORD = .08          # seconds a word that was not heard gets at least, where there is room


def lines_of(text):
    """[(line text, [display words])] of the lyrics, skipping blank lines and lines that are only a bracketed label."""
    if not isinstance(text, str) or not text.strip():
        raise ContractError('lyrics: the lyric text, one caption line per line')
    out = []
    for raw in text.splitlines():
        line = ' '.join(raw.split())
        if not line or re.fullmatch(r'[\[(].*[\])]', line):
            continue
        words = [w for w in line.split() if norm(w)]
        if words:
            out.append((line, words))
    if not out:
        raise ContractError('lyrics: no words (only blank lines or bracketed labels)')
    return out


def _similar(a, b, cache):
    if a == b:
        return 1.0
    key = (a, b)
    if key not in cache:
        cache[key] = SequenceMatcher(None, a, b).ratio()
    return cache[key]


def _score(ratio):
    return 0.0 if ratio < MATCH_RATIO else 1.0 + 2 * (ratio - 1)   # 1 for equal words, .4 at the threshold


def align(words, text):
    """words: [(t0, t1, heard word)]. Returns {'words': [{start, end, word, matched, heard}], 'lines': [[first, last]],
    'line_report': [...], 'matched': fraction of lyric words matched}."""
    lines = lines_of(text)
    lyric = [(k, w) for k, (_line, ws) in enumerate(lines) for w in ws]
    L = [norm(w) for _k, w in lyric]; H = [norm(w) for _t0, _t1, w in words]
    n, m = len(L), len(H)
    if not m:
        raise ContractError('words: no heard words to align to')
    if n * m > MAX_CELLS:
        raise ContractError(f'lyrics: {n} lyric words x {m} heard words is too large to align at once; '
                            'align each section with the matching part of the words file')
    skip_lyric, skip_heard = -.4, -.2
    cache = {}
    # score[i][j]: best alignment of the first i lyric words with the first j heard words; move: how we got there
    score = [[0.0] * (m + 1) for _ in range(n + 1)]
    move = [[0] * (m + 1) for _ in range(n + 1)]   # 1 match, 2 match two heard words, 3 skip lyric, 4 skip heard
    for j in range(1, m + 1):
        score[0][j] = score[0][j - 1] + skip_heard; move[0][j] = 4
    for i in range(1, n + 1):
        score[i][0] = score[i - 1][0] + skip_lyric; move[i][0] = 3
        a = L[i - 1]; row, prev = score[i], score[i - 1]; mrow = move[i]
        for j in range(1, m + 1):
            best, how = prev[j] + skip_lyric, 3
            s = row[j - 1] + skip_heard
            if s > best:
                best, how = s, 4
            sim = _score(_similar(a, H[j - 1], cache))
            if sim and prev[j - 1] + sim > best:
                best, how = prev[j - 1] + sim, 1
            if j >= 2:
                sim2 = _score(_similar(a, H[j - 2] + H[j - 1], cache))
                if sim2 and sim2 > _score(_similar(a, H[j - 1], cache)) and prev[j - 2] + sim2 > best:
                    best, how = prev[j - 2] + sim2, 2
            row[j], mrow[j] = best, how
    pairs = [None] * n   # lyric word -> (first heard, last heard)
    i, j = n, m
    while i > 0 or j > 0:
        how = move[i][j]
        if how == 1:
            pairs[i - 1] = (j - 1, j - 1); i -= 1; j -= 1
        elif how == 2:
            pairs[i - 1] = (j - 2, j - 1); i -= 1; j -= 2
        elif how == 3:
            i -= 1
        else:
            j -= 1
    times = [(words[p[0]][0], words[p[1]][1]) if p else None for p in pairs]
    _fill(times, [len(w) for _k, w in lyric], words)
    out = [{'start': round(t0, 3), 'end': round(t1, 3), 'word': w, 'matched': pairs[x] is not None,
            'heard': ' '.join(words[h][2] for h in range(pairs[x][0], pairs[x][1] + 1)) if pairs[x] else None}
           for x, ((_k, w), (t0, t1)) in enumerate(zip(lyric, times))]
    spans, report, first = [], [], 0
    for k, (line, ws) in enumerate(lines):
        last = first + len(ws) - 1
        hit = sum(out[x]['matched'] for x in range(first, last + 1))
        spans.append([first, last])
        report.append({'line': k, 'text': line, 'start': out[first]['start'], 'end': out[last]['end'],
                       'matched': round(hit / len(ws), 3)})
        first = last + 1
    matched = sum(w['matched'] for w in out) / n
    return {'words': out, 'lines': spans, 'line_report': report, 'matched': round(matched, 3),
            'unused_heard_words': m - sum(p[1] - p[0] + 1 for p in pairs if p)}


def _fill(times, lengths, words):
    """Give every lyric word that was not heard a time between its matched neighbours, shared by length."""
    n = len(times); k = 0
    while k < n:
        if times[k] is not None:
            k += 1; continue
        e = k
        while e < n and times[e] is None:
            e += 1
        count = e - k
        if k == 0 and e == n:   # nothing matched: spread the lyrics over the heard words' span
            lo, hi = words[0][0], words[-1][1]
        elif k == 0:
            hi = times[e][0]; lo = max(0.0, hi - .3 * count)
        elif e == n:
            lo = times[k - 1][1]; hi = lo + .3 * count
        else:
            lo, hi = times[k - 1][1], times[e][0]
            if hi - lo < MIN_WORD * count:   # no gap: take room from the halves of the neighbours
                p0, p1 = times[k - 1]; q0, q1 = times[e]
                lo, hi = (p0 + p1) / 2, (q0 + q1) / 2
                times[k - 1] = (p0, lo); times[e] = (hi, q1)
        total = sum(lengths[k:e]); t = lo
        for x in range(k, e):
            step = (hi - lo) * lengths[x] / total
            times[x] = (t, t + step); t += step
        k = e
