"""Audio is read and mixed a block at a time (audit: full-track in-memory decoding). The streamed peaks, noise floor,
sample mix, stems and audio-reactive signal must equal, bit for bit, what processing whole tracks at once gives, and
memory must stay bounded however long the edit."""
import hashlib
import shutil
import subprocess
import tempfile
import tracemalloc
import unittest
import wave
from pathlib import Path
from unittest import mock

import numpy as np

from openkatana import audio as A


def _wav(path, x, rate=48000):
    """A 16-bit WAV of x, (n,) mono or (n, 2) stereo, in -1..1."""
    x = np.atleast_2d(np.asarray(x, np.float64).T).T
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(x.shape[1]); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype('<i2').tobytes())


def _decode(args):
    return np.frombuffer(subprocess.run([str(a) for a in args], capture_output=True, check=True, stdin=subprocess.DEVNULL).stdout, '<f4')


# The whole-array mix that the block mix replaced, kept here as the reference it must match.
def _reference_signals(audio, duration, plan):
    n = round(duration * 48000); signals = []
    for p in plan:
        chain = A._track_chain(p) + [f'apad=whole_len={n}', f'atrim=end_sample={n}']
        x = _decode(['ffmpeg', '-nostdin', '-v', 'error', '-i', p['path'], '-af', ','.join(chain), '-ar', '48000', '-ac', '2', '-f', 'f32le', '-'])
        x = x.reshape(-1, 2)[:n]; x = np.pad(x, ((0, n - len(x)), (0, 0))); t = p['track']
        if A._keyed(t):
            volume = A._curve(t.get('volume', 1), p['at'], n, 1); pan = A._curve(t.get('pan', 0), p['at'], n, 0)
            x = x * np.stack([np.minimum(1, 1 - pan), np.minimum(1, 1 + pan)], 1) * volume[:, None]
        signals.append(x.astype(np.float32))
    gains = [np.ones(n, dtype=np.float32) for _ in plan]; win = 480
    for d in audio.get('duck', []):
        sc = signals[d['under']].mean(axis=1); m = n // win
        level = 20 * np.log10(np.maximum(1e-9, np.sqrt(np.mean(sc[:m * win].reshape(m, win) ** 2, axis=1))))
        active = (level > d.get('threshold_db', -40)).astype(np.float32)
        a = 1 - np.exp(-win / (48000 * d.get('attack', .05))); r = 1 - np.exp(-win / (48000 * d.get('release', .3)))
        env = np.zeros(m, dtype=np.float32); v = 0.0
        for k in range(m):
            v += (a if active[k] > v else r) * (active[k] - v); env[k] = v
        g = 10 ** (d.get('db', -10) * np.repeat(env, win) / 20); g = np.pad(g, (0, n - len(g)), mode='edge')
        gains[d['track']] = np.minimum(gains[d['track']], g.astype(np.float32))
    return [s * g[:, None] for s, g in zip(signals, gains)]


def _reference_convolve(x, ir):
    n, m = len(x), len(ir)
    block = max(1 << 16, 1 << int(np.ceil(np.log2(m)))); size = 1 << int(np.ceil(np.log2(block + m - 1)))
    H = np.fft.rfft(ir, size); out = np.zeros(n + size)
    for s in range(0, n, block):
        out[s:s + size] += np.fft.irfft(np.fft.rfft(x[s:s + block], size) * H, size)
    return out[:n]


def _reference_returns(audio, signals, plan):
    out = []
    for name, b in (audio.get('buses') or {}).items():
        senders = [(k, p['track']['sends'][name]) for k, p in enumerate(plan) if name in p['track'].get('sends', {})]
        if not senders:
            continue
        feed = sum(signals[k] * level for k, level in senders).astype(np.float64)
        ir = A.bus_response(b)
        wet = np.stack([_reference_convolve(feed[:, c], ir[:, c]) for c in (0, 1)], 1).astype(np.float32)
        roles = {plan[k]['track'].get('role', 'other') for k, _level in senders}
        out.append((name, wet, b.get('role', roles.pop() if len(roles) == 1 else 'other')))
    return out


class StreamingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which('ffmpeg'):
            raise unittest.SkipTest('needs FFmpeg')

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root = Path(self.tmp.name)
        t = np.arange(48000 * 4) / 48000; rng = np.random.default_rng(7)
        bursts = (np.sin(2 * np.pi * 1.3 * t) > .2) * np.sin(2 * np.pi * 310 * t) * .5 + .003 * rng.standard_normal(len(t))
        music = np.stack([.3 * np.sin(2 * np.pi * 110 * t), .3 * np.sin(2 * np.pi * 165 * t + 1)], 1)
        _wav(self.root / 'voice.wav', bursts); _wav(self.root / 'music.wav', music)
        # 100 frames at 30 fps: 160000 samples, so a short last block, a part of a 10 ms ducking window at the end and
        # a reverb whose 65536-sample block grid falls across the one-second blocks
        self.duration = 100 / 30
        self.audio = {'mode': 'mix', 'gain': .8,
                      'tracks': [{'src': 'music.wav', 'role': 'music', 'volume': [[0, .2], [1.5, .9], [3, .5]], 'pan': [[0, -.5], [3, .5]],
                                  'sends': {'room': .3}},
                                 {'src': 'voice.wav', 'role': 'dialogue', 'fade_in': .1, 'sends': {'room': .5, 'slap': .2}},
                                 {'src': 'voice.wav', 'role': 'dialogue', 'at': 1.0, 'start': .4, 'pan': .3}],
                      'duck': [{'track': 0, 'under': 1, 'db': -12}, {'track': 0, 'under': 2, 'db': -6, 'attack': .01}],
                      'buses': {'room': {'type': 'reverb', 'decay': 2.0}, 'slap': {'type': 'echo', 'delay': .12, 'feedback': .4, 'role': 'effects'}}}
        A.validate_audio(self.audio, self.root, self.duration)
        self.plan = A.plan_tracks(self.audio, self.root, self.duration)

    def _reference_wav(self, samples, name):
        raw = self.root / f'{name}.f32'; raw.write_bytes(np.ascontiguousarray(samples, dtype='<f4').tobytes())
        A._encode(raw, self.root / f'{name}.wav'); return (self.root / f'{name}.wav').read_bytes()

    def test_the_block_mix_equals_the_whole_track_mix_bit_for_bit(self):
        tracks = _reference_signals(self.audio, self.duration, self.plan)
        returns = _reference_returns(self.audio, tracks, self.plan)
        expected = self._reference_wav((sum(tracks) + sum(w for _n, w, _r in returns)) * .8, 'reference')
        for block in (A.BLOCK, 4800):   # one-second blocks, and 100 ms blocks that cut every grid differently
            with self.subTest(block=block), mock.patch.object(A, 'BLOCK', block):
                A._sample_mix(self.audio, self.root / f'mix-{block}.wav', self.duration, self.plan)
                self.assertEqual((self.root / f'mix-{block}.wav').read_bytes(), expected)
                peak, frames = A._file_peak(self.root / f'mix-{block}.wav')
                whole = _decode(['ffmpeg', '-v', 'error', '-i', self.root / f'mix-{block}.wav', '-f', 'f32le', '-'])
                self.assertEqual((peak, frames), (float(np.max(np.abs(whole), initial=0)), len(whole) // 2))
        roles = [p['track'].get('role', 'other') for p in self.plan]
        stems = A.stems(self.audio, self.root, self.root / 'stems', self.duration)
        self.assertEqual(sorted(stems), ['dialogue', 'effects', 'music', 'other'])   # room is fed by music and dialogue: other
        for role, info in stems.items():
            members = [s for s, r in zip(tracks, roles) if r == role] + [w for _n, w, r in returns if r == role]
            with self.subTest(stem=role):
                self.assertEqual((self.root / info['path']).read_bytes(), self._reference_wav(sum(members) * .8, f'stem-{role}'))
                self.assertEqual(info['sha256'], hashlib.sha256((self.root / info['path']).read_bytes()).hexdigest())
        self.assertEqual(stems['effects']['buses'], ['slap']); self.assertEqual(stems['other']['buses'], ['room'])

    def test_the_audio_reactive_signal_and_measurements_match(self):
        from openkatana.audio_react import _samples
        edit = {'canvas': {'w': 32, 'h': 18, 'fps': 30, 'frames': 100}, 'audio': self.audio}
        expected = (sum(_reference_signals(self.audio, self.duration, self.plan)) * .8).mean(axis=1)
        self.assertEqual(_samples(edit, self.root, 'mix').tobytes(), expected.tobytes())
        one = _reference_signals({**self.audio, 'duck': []}, self.duration, self.plan[1:2])
        self.assertEqual(_samples(edit, self.root, 1).tobytes(), (sum(one) * 1).mean(axis=1).tobytes())
        p = self.plan[1]
        whole = _decode(['ffmpeg', '-v', 'error', '-ss', p['start'], '-t', p['span'] * p['speed'], '-i', p['path'], '-ac', '2', '-f', 'f32le', '-'])
        self.assertEqual(A._segment_peak(p), float(np.max(np.abs(whole), initial=0)))
        x = _decode(['ffmpeg', '-v', 'error', '-ss', p['start'], '-t', p['span'] * p['speed'], '-i', p['path'], '-ac', '1', '-ar', '48000', '-f', 'f32le', '-'])
        win = 2400; m = len(x) // win
        levels = 20 * np.log10(np.maximum(1e-9, np.sqrt(np.mean(x[:m * win].reshape(m, win).astype(np.float64) ** 2, axis=1))))
        with mock.patch.object(A, 'BLOCK', 7000):   # blocks that do not hold a whole number of 50 ms windows
            self.assertEqual(A._noise_floor(p), round(float(np.clip(np.percentile(levels, 10) + 1, -80, -20)), 1))

    def test_an_error_while_reading_stops_ffmpeg_with_its_children(self):
        """Leaving a stream with an exception stops FFmpeg through render.stop_process, which on Windows also stops the
        real FFmpeg a package manager's shim started."""
        from openkatana import render
        real = render.stop_process
        with mock.patch.object(render, 'stop_process', side_effect=real) as stop, self.assertRaises(RuntimeError):
            with A._Stream(['ffmpeg', '-v', 'error', '-i', self.root / 'music.wav', '-f', 'f32le', '-']) as stream:
                stream.read(100); raise RuntimeError('stop reading')
        stop.assert_called_once()
        self.assertIsNotNone(stream.process.returncode)

    def test_a_failing_decoder_raises_and_leaves_no_raw_file(self):
        (self.root / 'broken.wav').write_bytes(b'RIFF')
        plan = [{**self.plan[1], 'path': self.root / 'broken.wav'}]
        with self.assertRaises(subprocess.CalledProcessError):
            A._sample_mix({**self.audio, 'buses': {}, 'duck': []}, self.root / 'out.wav', self.duration, plan)
        self.assertEqual(sorted(p.name for p in self.root.glob('out.wav*')), [])

    def test_memory_stays_bounded_on_a_long_mix(self):
        """A minute of three tracks with ducking: whole arrays would hold 3 x 23 MB of stereo samples at once."""
        n = 48000 * 60; t = np.arange(n) / 48000
        _wav(self.root / 'long-a.wav', .3 * np.sin(2 * np.pi * 220 * t))
        _wav(self.root / 'long-b.wav', (np.sin(2 * np.pi * .7 * t) > 0) * .4 * np.sin(2 * np.pi * 330 * t))
        _wav(self.root / 'long-c.wav', .2 * np.sin(2 * np.pi * 440 * t))
        audio = {'mode': 'mix', 'tracks': [{'src': 'long-a.wav', 'volume': [[0, .5], [60, 1]]}, {'src': 'long-b.wav'}, {'src': 'long-c.wav'}],
                 'duck': [{'track': 0, 'under': 1}]}
        plan = A.plan_tracks(audio, self.root, 60.0)
        tracemalloc.start()
        try:
            A._sample_mix(audio, self.root / 'long.wav', 60.0, plan)
            peak, frames = A._file_peak(self.root / 'long.wav')
            most = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual(frames, n)
        self.assertLess(most, 24 * 2 ** 20, f'{most / 2 ** 20:.1f} MB traced')


if __name__ == '__main__':
    unittest.main()
