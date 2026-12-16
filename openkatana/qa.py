"""Technical render QA (audit F-STU-005), written into every render receipt.

Checks (each reports measurements and, when violated, a warning; they never change the render):
  * loudness: integrated LUFS and true peak of the delivered audio (ffmpeg ebur128); warns when true peak > -1.0 dBTP
    or loudness is outside the target window (default -16..-9 LUFS, platform-dependent);
  * photosensitivity (WCAG 2.x three-flash thresholds), each warning above 3 flashes in any one-second window:
    - general flashes of the whole frame, from its average luminance (a flash = a pair of opposing changes of >= 10 %
      of maximum relative luminance where the darker state is below 0.8);
    - localised general flashes: the same rule pixel by pixel on a 160-pixel-wide copy, where a region a third of the
      frame wide and high (WCAG's 341 x 256 estimate of a 10-degree visual field at 1024 x 768) has a transition when a
      quarter of its pixels change the same way on the same frame;
    - red flashes in the same regions: pixels with R / (R + G + B) >= 0.8 whose (R - G - B) x 320 changes by more
      than 20 (linear R, G, B in 0..1);
  * black frames (average luma < 0.03 for >= 0.5 s) and frozen runs (identical frames for >= 1 s) as information;
  * rhythm: share of shot cuts within 40 ms of a beat or half-beat of the delivered audio (needs audio);
  * face crop: frames whose tracked face (eye midpoint and eye distance from the frame trace) extends more than 25 %
    outside the canvas;
  * text safe area: global text anchors outside the central 90 % of the canvas;
  * text contrast and overlap: the engine measures plain global text items (not hook or graffiti text) about every
    half second and at each item's middle frame. It records the pixels the item changed and what was behind them.
    Contrast is the larger of the 90th percentile of the per-pixel contrast against the backdrop and the item's own
    internal contrast (fill against stroke, box or shadow); items below 3:1 (WCAG AA for large text) are warned.
    Boxes of items drawn on the same frame that overlap by 10 % of the smaller one are warned, as is text covering
    15 % of a tracked face;
  * A/V sync (container level): the audio stream's start against the video's, its end against the picture's, and
    gaps between audio packets. It does not judge lip sync inside the pictures;
  * clipping: runs of 3 or more samples at 99.9 % of full scale or above, and samples past full scale, in the mixed
    soundtrack before encoding when there is one, otherwise in the delivered audio (streamed in chunks).
Simplifications: pixels are averaged in a 160-pixel-wide copy before linearising, flashes in a region must line up
on the same frame, and fine flickering patterns (the WCAG pattern rule) are not checked.
"""
import subprocess
from pathlib import Path

import numpy as np


# sRGB value 0..255 -> linear 0..1 (the WCAG relative-luminance definition)
_LINEAR = np.array([c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in np.arange(256) / 255], np.float32)


class _Hysteresis:
    """The flash_rate transition rule, applied to every element of an array at once: a transition each time a value
    moves >= threshold away from its last extreme in the opposite direction (with the darker state below dark_limit,
    when given)."""

    def __init__(self, threshold, dark_limit=None):
        self.threshold, self.dark_limit, self.ref, self.state = threshold, dark_limit, None, None

    def step(self, v):
        if self.ref is None:
            self.ref, self.state = v.copy(), np.zeros(v.shape, np.int8)
            return np.zeros(v.shape, bool), np.zeros(v.shape, bool)
        ok = np.minimum(v, self.ref) < self.dark_limit if self.dark_limit is not None else True
        up = (self.state != 1) & (v - self.ref >= self.threshold) & ok
        down = (self.state != -1) & (self.ref - v >= self.threshold) & ok
        extend = ((self.state == 1) & (v > self.ref)) | ((self.state == -1) & (v < self.ref))
        move = up | down | extend
        self.ref[move] = v[move]; self.state[up] = 1; self.state[down] = -1
        return up, down


class _Regions:
    """Flashes per second in regions a third of the frame wide and high, stepped by 1/24 of the frame: a region has a
    transition on a frame when a quarter of its pixels change the same way, and only alternating transitions count
    (two make a flash). Memory is a few arrays of the small frame's size, for any length."""

    def __init__(self, h, w, fps):
        self.h, self.w = h, w
        wh, ww = max(1, round(h / 3)), max(1, round(w / 3))
        ys = sorted(set(list(range(0, h - wh + 1, max(1, round(h / 24)))) + [h - wh]))
        xs = sorted(set(list(range(0, w - ww + 1, max(1, round(w / 24)))) + [w - ww]))
        self.y0, self.x0 = np.meshgrid(np.array(ys), np.array(xs), indexing='ij')
        self.y1, self.x1 = self.y0 + wh, self.x0 + ww
        self.quarter = wh * ww / 4
        self.win = max(1, int(round(fps)))
        self.last = np.zeros(self.y0.shape, np.int8)
        self.ring = np.zeros((self.win,) + self.y0.shape, np.int32)
        self.counts = np.zeros(self.y0.shape, np.int32)
        self.best, self.at, self.where, self.frame = 0.0, None, None, 0

    def _sums(self, mask):
        s = np.zeros((self.h + 1, self.w + 1), np.int32)
        s[1:, 1:] = mask.cumsum(0).cumsum(1)
        return s[self.y1, self.x1] - s[self.y0, self.x1] - s[self.y1, self.x0] + s[self.y0, self.x0]

    def add(self, up, down):
        up_w = (self._sums(up) >= self.quarter) & (self.last != 1)
        down_w = (self._sums(down) >= self.quarter) & (self.last != -1)
        direction = np.where(up_w, 1, np.where(down_w, -1, 0)).astype(np.int8)
        event = (direction != 0).astype(np.int32)
        self.last = np.where(event, direction, self.last)
        slot = self.frame % self.win
        self.counts += event - self.ring[slot]; self.ring[slot] = event
        k = np.unravel_index(int(self.counts.argmax()), self.counts.shape)
        if self.counts[k] / 2 > self.best:
            self.best, self.at = self.counts[k] / 2, max(0, self.frame - self.win + 1)
            self.where = [round(float(self.x0[k]) / self.w, 3), round(float(self.y0[k]) / self.h, 3),
                          round(float(self.x1[k]) / self.w, 3), round(float(self.y1[k]) / self.h, 3)]
        self.frame += 1

    def report(self, fps):
        return {'max_flashes_per_second': float(self.best), 'at_seconds': round(self.at / fps, 3) if self.at is not None else None,
                'region': self.where}


def _frame_stats(movie, width=160, fps=None):
    """Per-frame average luma and mean absolute change from the previous frame, read one small frame at a time from
    FFmpeg (memory stays at a few frames for any length). Each frame comes as its grey picture (FFmpeg's own luma, as
    before) stacked over an RGB copy, which feeds the localised and red flash counts when fps is given. Returns
    (means, changes, problem, local): float32 arrays with one value per decoded frame (changes[0] = 1.0), None or a
    description when FFmpeg did not decode the whole video, and {'general': ..., 'red': ...} or None."""
    import json
    import tempfile
    try:
        out = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height',
                              '-of', 'json', str(movie)], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        info = json.loads(out.stdout)['streams'][0]
    except (ValueError, KeyError, IndexError, OSError):
        return np.zeros(0, np.float32), np.zeros(0, np.float32), "ffprobe could not read the video stream", None
    H = max(2, int(round(info['height'] * width / info['width'] / 2)) * 2)
    size = width * H * 3 * 2
    means, changes, previous = [], [], None
    regions = {'general': _Regions(H, width, fps), 'red': _Regions(H, width, fps)} if fps else None
    lum_rule, red_rule = _Hysteresis(.1, .8), _Hysteresis(20)
    scale = f'scale={width}:{H}:flags=area'
    graph = f'[0:v]split=2[a][b];[a]{scale},format=gray,format=rgb24[g];[b]{scale},format=rgb24[c];[g][c]vstack=inputs=2,format=rgb24'
    with tempfile.TemporaryFile() as errors:   # a file, so FFmpeg never blocks on a full error pipe
        process = subprocess.Popen(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(movie), '-filter_complex', graph,
                                    '-f', 'rawvideo', '-'], stdout=subprocess.PIPE, stderr=errors, stdin=subprocess.DEVNULL)
        with process.stdout:
            while True:
                raw = process.stdout.read(size)
                if len(raw) < size:
                    break
                both = np.frombuffer(raw, dtype=np.uint8).reshape(2 * H, width, 3)
                g = both[:H, :, 0].reshape(1, H, width).astype(np.float32) / 255
                means.append(g.mean(axis=(1, 2))[0])
                changes.append(1.0 if previous is None else np.abs(g - previous).mean(axis=(1, 2))[0])
                previous = g
                if regions:
                    lin = _LINEAR[both[H:]]
                    r, gg, b = lin[..., 0], lin[..., 1], lin[..., 2]
                    regions['general'].add(*lum_rule.step(.2126 * r + .7152 * gg + .0722 * b))
                    red = np.where(r >= .8 * (r + gg + b), np.maximum(0, r - gg - b) * 320, 0).astype(np.float32)
                    regions['red'].add(*red_rule.step(red))
        code = process.wait()
        errors.seek(0)
        tail = errors.read()[-2000:].decode('utf-8', 'replace').strip()
    problem = f'ffmpeg stopped with exit code {code}: {tail}' if code else None
    local = {k: v.report(fps) for k, v in regions.items()} if regions else None
    return np.array(means, np.float32), np.array(changes, np.float32), problem, local   # the dtypes the earlier whole-video arrays had


def flash_rate(luma_linear, fps, threshold=.1, dark_limit=.8):
    """Max general flashes in any one-second window: hysteresis on frame-average relative luminance registers a
    transition each time the level moves >= threshold away from the last extreme in the opposite direction (the
    darker state below dark_limit); two transitions make one flash."""
    if len(luma_linear) == 0:
        return 0.0, None, 0
    transitions, ref, state = [], float(luma_linear[0]), None
    for i, v in enumerate(map(float, luma_linear)):
        if state != 'up' and v - ref >= threshold and min(v, ref) < dark_limit:
            transitions.append(i); state, ref = 'up', v
        elif state != 'down' and ref - v >= threshold and min(v, ref) < dark_limit:
            transitions.append(i); state, ref = 'down', v
        elif (state == 'up' and v > ref) or (state == 'down' and v < ref):
            ref = v
    win = max(1, int(round(fps)))
    best, at, end = 0.0, None, 0
    for i, t in enumerate(transitions):   # transitions are in order: one pass with a sliding window end
        end = max(end, i)
        while end < len(transitions) and transitions[end] < t + win:
            end += 1
        if (end - i) / 2 > best:
            best, at = (end - i) / 2, t
    return best, at, len(transitions)


def _runs(mask, min_len):
    out, s = [], None
    for i, v in enumerate(list(mask) + [False]):
        if v and s is None:
            s = i
        if not v and s is not None:
            if i - s >= min_len:
                out.append((s, i))
            s = None
    return out


def loudness(movie):
    import re
    p = subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-nostats', '-i', str(movie), '-map', '0:a:0', '-af', 'ebur128=peak=true', '-f', 'null', '-'],
                       capture_output=True, text=True, errors='replace', stdin=subprocess.DEVNULL)
    text = p.stderr
    summary = text[text.rfind('Summary:'):]
    grab = lambda key: (lambda m: float(m.group(1)) if m else None)(re.search(key + r':\s+(-?[\d.]+|-inf)', summary.replace('-inf', '-999')))
    result = {'integrated_lufs': grab('I'), 'true_peak_dbtp': grab('Peak'), 'lra': grab('LRA')}
    if p.returncode or 'Summary:' not in text:
        result['error'] = (f'ffmpeg exit code {p.returncode}: ' + text.strip()[-500:]) if p.returncode else 'no loudness summary'
    return result


def _probe_streams(path):
    import json
    out = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type,start_time,duration,sample_rate,channels',
                          '-of', 'json', str(path)], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    try:
        return json.loads(out.stdout).get('streams', [])
    except ValueError:
        return []


def clipping(path, level=.999, min_run=3, chunk_seconds=5):
    """Clipped runs in the first audio stream: min_run or more consecutive samples at or above `level` of full scale on
    one channel, plus the samples past full scale. Decoded by FFmpeg as 32-bit float and read in chunks of
    chunk_seconds, so memory stays bounded for any length."""
    import tempfile
    audio = next((s for s in _probe_streams(path) if s.get('codec_type') == 'audio'), None)
    if not audio:
        return {'error': 'no audio stream'}
    rate, channels = int(audio['sample_rate']), int(audio['channels'])
    frame_bytes = 4 * channels
    chunk = rate * chunk_seconds * frame_bytes
    runs = clipped = over = position = 0
    carry, carry_start, first, peak = np.zeros(channels, np.int64), np.zeros(channels, np.int64), np.inf, 0.0
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(path), '-map', '0:a:0', '-f', 'f32le',
                                    '-acodec', 'pcm_f32le', '-'], stdout=subprocess.PIPE, stderr=errors, stdin=subprocess.DEVNULL)
        with process.stdout:
            pending = b''
            while True:
                raw = pending + process.stdout.read(chunk)
                usable = len(raw) - len(raw) % frame_bytes
                if not usable:
                    break
                pending = raw[usable:]
                x = np.abs(np.frombuffer(raw[:usable], np.float32).reshape(-1, channels))
                peak = max(peak, float(x.max()))
                over += int((x > 1.0).sum())
                for ch in range(channels):
                    m = np.r_[False, x[:, ch] >= level, False].astype(np.int8)
                    d = np.diff(m)
                    starts, ends = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
                    lengths, begins = ends - starts, position + starts   # begins: absolute sample index of each run
                    if len(starts) and starts[0] == 0 and carry[ch]:   # a run that began in the chunk before
                        lengths[0] += carry[ch]; begins[0] = carry_start[ch]
                    elif carry[ch] >= min_run:   # a run that ended exactly at the chunk boundary
                        runs += 1; clipped += int(carry[ch]); first = min(first, int(carry_start[ch]))
                    if len(ends) and ends[-1] == len(x):   # still running at the end of the chunk: decide later
                        carry[ch], carry_start[ch] = lengths[-1], begins[-1]; lengths, begins = lengths[:-1], begins[:-1]
                    else:
                        carry[ch] = 0
                    done = lengths >= min_run
                    if done.any():
                        runs += int(done.sum()); clipped += int(lengths[done].sum()); first = min(first, int(begins[done][0]))
                position += len(x)
        code = process.wait()
        errors.seek(0)
        tail = errors.read()[-500:].decode('utf-8', 'replace').strip()
    for ch in range(channels):
        if carry[ch] >= min_run:   # a run that lasted to the end of the audio
            runs += 1; clipped += int(carry[ch]); first = min(first, int(carry_start[ch]))
    result = {'clipped_runs': runs, 'clipped_samples': clipped, 'over_full_scale': over,
              'first_at_seconds': None if first == np.inf else round(first / rate, 3),
              'peak_dbfs': round(float(20 * np.log10(peak)), 2) if peak > 0 else None, 'level': level, 'min_run': min_run}
    if code:
        result['error'] = f'ffmpeg exit code {code}: {tail}'
    return result


def av_sync(movie, fps, copied=False):
    """Container-level sync of the first audio and video streams: start offset, end difference and gaps between audio
    packets (each a place where the sound would slip against the picture). A copied recording (audio mode copy) may
    end up to 50 ms after the picture (audio validation allows it), and its packets are the recording's own."""
    import json
    streams = _probe_streams(movie)
    video = next((s for s in streams if s.get('codec_type') == 'video'), None)
    audio = next((s for s in streams if s.get('codec_type') == 'audio'), None)
    if not video or not audio:
        return {'error': 'needs one video and one audio stream'}
    value = lambda s, k: float(s[k]) if s.get(k) not in (None, 'N/A') else None
    vs, va, vd, ad = value(video, 'start_time'), value(audio, 'start_time'), value(video, 'duration'), value(audio, 'duration')
    out = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'a:0', '-show_entries', 'packet=pts_time,duration_time',
                          '-of', 'json', str(movie)], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    try:
        packets = [(float(p['pts_time']), float(p['duration_time'])) for p in json.loads(out.stdout).get('packets', [])
                   if p.get('pts_time') not in (None, 'N/A') and p.get('duration_time') not in (None, 'N/A')]
    except ValueError:
        packets = []
    gaps = [(round(a + d, 4), round((b - (a + d)) * 1000, 1)) for (a, d), (b, _) in zip(packets, packets[1:]) if b - (a + d) > .002]
    frame_ms = 1000 / fps
    audio_frame_ms = 1024 / int(audio['sample_rate']) * 1000 if audio.get('sample_rate') else 0
    result = {'start_offset_ms': round((va - vs) * 1000, 1) if None not in (va, vs) else None,
              'end_difference_ms': round(((va + ad) - (vs + vd)) * 1000, 1) if None not in (va, vs, ad, vd) else None,
              'packet_gaps': len(gaps), 'first_gaps': [{'at_seconds': a, 'ms': ms} for a, ms in gaps[:3]],
              'tolerance_ms': {'start': round(frame_ms, 1), 'end': round(frame_ms + audio_frame_ms + (50 if copied else 0), 1)},
              'audio': 'copied recording' if copied else 'mixed'}
    return result


def _box_overlap(a, b):
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]); h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return max(0, w) * max(0, h)


def text_checks(edit, trace, fps, min_contrast=3.0):
    """Contrast and overlap of plain global text from the engine's text probes in the frame trace."""
    items, overlaps, faces = {}, {}, {}
    for row in trace:
        probes = [p for p in row.get('text', []) if p.get('pixels')]
        for p in probes:
            items.setdefault(p['i'], []).append(p['contrast'])
        for k, a in enumerate(probes):
            for b in probes[k + 1:]:
                if _box_overlap(a['box'], b['box']) >= .1 * min(a['box'][2] * a['box'][3], b['box'][2] * b['box'][3]):
                    overlaps.setdefault(tuple(sorted((a['i'], b['i']))), row['frame'])
        f = row.get('face')
        if f and probes:
            w, h = 2.4 * f['D'], 3.2 * f['D']; box = [f['x'] - w / 2, f['y'] - .9 * f['D'], w, h]
            for p in probes:
                if w * h > 0 and _box_overlap(box, p['box']) >= .15 * w * h:
                    faces.setdefault(p['i'], row['frame'])
    contrast = {i: {'median': round(float(np.median(v)), 2), 'min': round(float(min(v)), 2), 'probes': len(v)} for i, v in sorted(items.items())}
    plain = [i for i, t in enumerate(edit.get('text', [])) if t.get('type') not in ('hook', 'graffiti')]
    return {'contrast': contrast, 'min_contrast': min_contrast,
            'low_contrast': [i for i, c in contrast.items() if c['median'] < min_contrast],
            'not_measured': [i for i, t in enumerate(edit.get('text', [])) if i not in contrast],
            'overlaps': [{'items': list(k), 'first_at_seconds': round(f / fps, 3)} for k, f in sorted(overlaps.items())],
            'over_face': [{'item': i, 'first_at_seconds': round(f / fps, 3)} for i, f in sorted(faces.items())],
            'scope': f'{len(plain)} plain global text item(s); hook and graffiti text is not measured'}


def render_qa(edit, movie, trace, has_audio, lufs_window=(-16.0, -9.0), true_peak_max=-1.0, flash_limit=3.0, mix=None):
    c = edit['canvas']; fps, W, H = c['fps'], c['w'], c['h']
    means, changes, problem, local = _frame_stats(movie, fps=fps)
    lum = means ** 2.2          # frame-average relative luminance (approximate linearisation)
    warnings, report = [], {}
    # The checks below cover only the frames FFmpeg decoded; an incomplete decode is a warning, never a pass.
    report['decoded_frames'] = len(means)
    if problem or len(means) != c['frames']:
        warnings.append({'code': 'qa_incomplete', 'message': f'QA decoded {len(means)} of {c["frames"]} frames'
                         + (f' ({problem})' if problem else '') + '; the picture checks cover only those frames'})
    rate, at, transitions = flash_rate(lum, fps)
    report['photosensitivity'] = {'max_flashes_per_second': rate, 'at_seconds': round(at / fps, 3) if at is not None else None,
                                  'limit': flash_limit, 'transitions': transitions,
                                  'method': 'whole-frame average, plus regions a third of the frame wide and high (a quarter of '
                                            'their pixels changing together) for localised general and red flashes',
                                  'local': local['general'] if local else None, 'red': local['red'] if local else None}
    if rate > flash_limit:
        warnings.append({'code': 'flash_rate', 'message': f'{rate:g} general flashes in one second at {at / fps:.2f} s exceeds {flash_limit:g}/s (photosensitivity risk)'})
    elif local and local['general']['max_flashes_per_second'] > flash_limit:
        g = local['general']
        warnings.append({'code': 'flash_local', 'message': f'{g["max_flashes_per_second"]:g} flashes in one second from {g["at_seconds"]:.2f} s '
                         f'in the region {g["region"]} (x0, y0, x1, y1) exceeds {flash_limit:g}/s (photosensitivity risk)'})
    if local and local['red']['max_flashes_per_second'] > flash_limit:
        r = local['red']
        warnings.append({'code': 'red_flash', 'message': f'{r["max_flashes_per_second"]:g} saturated-red flashes in one second from {r["at_seconds"]:.2f} s '
                         f'in the region {r["region"]} exceeds {flash_limit:g}/s (photosensitivity risk)'})
    black = _runs(means < .03, int(round(.5 * fps)))
    frozen = _runs(changes < 1e-4, int(round(fps)))
    report['black_runs_s'] = [[round(a / fps, 3), round(b / fps, 3)] for a, b in black]
    report['frozen_runs_s'] = [[round(a / fps, 3), round(b / fps, 3)] for a, b in frozen]
    if black:
        warnings.append({'code': 'black_frames', 'message': f'{len(black)} black run(s) of >= 0.5 s: {report["black_runs_s"][:3]}'})
    if frozen:
        warnings.append({'code': 'frozen_frames', 'message': f'{len(frozen)} identical-frame run(s) of >= 1 s (fine if authored freezes): {report["frozen_runs_s"][:3]}'})
    cuts = [s['f0'] / fps for s in edit['shots'][1:]]
    if has_audio:
        report['loudness'] = loudness(movie)
        unmeasured = []   # audio checks FFmpeg could not run: one warning for all of them
        if report['loudness'].get('error'):
            unmeasured.append('loudness: ' + report['loudness']['error'])
        tp, i = report['loudness']['true_peak_dbtp'], report['loudness']['integrated_lufs']
        if tp is not None and tp > true_peak_max:
            warnings.append({'code': 'true_peak', 'message': f'true peak {tp} dBTP exceeds {true_peak_max} dBTP'})
        if i is not None and not lufs_window[0] <= i <= lufs_window[1]:
            warnings.append({'code': 'loudness', 'message': f'integrated loudness {i} LUFS outside {lufs_window[0]}..{lufs_window[1]} LUFS'})
        report['loudness']['target_window_lufs'] = list(lufs_window); report['loudness']['true_peak_max_dbtp'] = true_peak_max
        if cuts:
            try:
                from .audio_analysis import analyze
                music, _ = analyze(movie)
                grid = np.array(music['beats']); half = np.r_[grid, grid + music['period'] / 2]
                on = [t for t in cuts if np.min(np.abs(half - t)) <= .04]
                report['rhythm'] = {'bpm': music['bpm'], 'cuts': len(cuts), 'cuts_on_beat_or_half': len(on), 'share': round(len(on) / len(cuts), 3)}
            except Exception as e:   # too short / arrhythmic audio: report, do not fail the render
                report['rhythm'] = {'unavailable': str(e)[:200]}
        report['av_sync'] = sync = av_sync(movie, fps, copied=(edit.get('audio') or {}).get('mode') == 'copy')
        if sync.get('error'):
            unmeasured.append('A/V sync: ' + sync['error'])
        else:
            tol = sync['tolerance_ms']; off, end = sync['start_offset_ms'], sync['end_difference_ms']
            problems = ([f'audio starts {off:+g} ms from the picture'] if off is not None and abs(off) > tol['start'] else []) + \
                       ([f'audio ends {end:+g} ms from the picture'] if end is not None and abs(end) > tol['end'] else []) + \
                       ([f'{sync["packet_gaps"]} gap(s) in the audio' + (' (from the copied recording)' if sync['audio'] == 'copied recording' else '')
                         + f', first at {sync["first_gaps"][0]["at_seconds"]} s'] if sync['packet_gaps'] else [])
            if problems:
                warnings.append({'code': 'av_sync', 'message': '; '.join(problems)})
        report['clipping'] = clip = clipping(mix if mix and Path(mix).is_file() else movie)
        clip['source'] = 'mixed soundtrack before encoding' if mix and Path(mix).is_file() else 'delivered audio'
        if clip.get('error') and 'clipped_runs' not in clip:
            unmeasured.append('clipping: ' + clip['error'])
        elif clip.get('error'):
            unmeasured.append('clipping (only part of the audio decoded): ' + clip['error'])
        if unmeasured:
            warnings.append({'code': 'qa_incomplete', 'message': 'audio not fully measured. ' + '; '.join(unmeasured)})
        if 'clipped_runs' in clip and (clip['clipped_runs'] or clip['over_full_scale']):
            warnings.append({'code': 'audio_clipping', 'message': f'{clip["clipped_runs"]} clipped run(s) and {clip["over_full_scale"]} sample(s) past full scale '
                             f'in the {clip["source"]}' + (f', first at {clip["first_at_seconds"]} s' if clip['first_at_seconds'] is not None else '')})
    else:
        report['loudness'] = None; report['rhythm'] = {'unavailable': 'no audio'}; report['av_sync'] = report['clipping'] = None
    crops = []
    for row in trace:
        f = row.get('face')
        if not f:
            continue
        w, h = 2.4 * f['D'], 3.2 * f['D']; x0, y0 = f['x'] - w / 2, f['y'] - .9 * f['D']
        inside = max(0, min(W, x0 + w) - max(0, x0)) * max(0, min(H, y0 + h) - max(0, y0))
        if w * h > 0 and inside / (w * h) < .75:
            crops.append(row['frame'])
    report['face_crop_frames'] = len(crops)
    if crops:
        warnings.append({'code': 'face_cropped', 'message': f'face more than 25 % outside the frame on {len(crops)} frame(s), first at {crops[0] / fps:.2f} s'})
    outside = [i for i, t in enumerate(edit.get('text', [])) if not all(.05 <= v <= .95 for v in t.get('pos', [.5, .5]))]
    report['text_outside_safe_area'] = outside
    if outside:
        warnings.append({'code': 'text_safe_area', 'message': f'text item(s) {outside} anchored outside the central 90 % of the canvas'})
    report['text'] = text = text_checks(edit, trace, fps)
    if text['low_contrast']:
        worst = min(text['low_contrast'], key=lambda i: text['contrast'][i]['median'])
        warnings.append({'code': 'text_contrast', 'message': f'text item(s) {text["low_contrast"]} below {text["min_contrast"]:g}:1 contrast '
                         f'(item {worst}: {text["contrast"][worst]["median"]:g}:1 median)'})
    if text['overlaps']:
        warnings.append({'code': 'text_overlap', 'message': '; '.join(f'text items {o["items"]} overlap from {o["first_at_seconds"]} s' for o in text['overlaps'][:3])})
    if text['over_face']:
        warnings.append({'code': 'text_over_face', 'message': '; '.join(f'text item {o["item"]} covers a face from {o["first_at_seconds"]} s' for o in text['over_face'][:3])})
    report['warnings'] = warnings
    report['status'] = 'warn' if warnings else 'pass'
    return report
