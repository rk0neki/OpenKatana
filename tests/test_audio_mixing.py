"""Audio mixing per track (keyframed volume and pan, high/low-pass, EQ, compressor, denoise, roles and stems) and
audio-reactive effect parameters (audio_react.py)."""
import json
import shutil
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np
from PIL import Image

from openkatana.audio import mix, validate_audio
from openkatana.contracts import ContractError, validate

RATE = 48000
HAVE_FFMPEG = bool(shutil.which('ffmpeg'))


def write_wav(path, samples, rate=RATE):
    data = np.clip(np.asarray(samples, np.float64), -1, 1)
    with wave.open(str(path), 'wb') as f:
        f.setnchannels(1 if data.ndim == 1 else data.shape[1]); f.setsampwidth(2); f.setframerate(rate)
        f.writeframes((data * 32767).astype('<i2').tobytes())


def tone(freq, seconds, amp=.5):
    t = np.arange(round(seconds * RATE)) / RATE
    return amp * np.sin(2 * np.pi * freq * t)


def read(path):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-f', 'f32le', '-ac', '2', '-'], capture_output=True, check=True).stdout
    return np.frombuffer(raw, '<f4').reshape(-1, 2)


def rms(x):
    return float(np.sqrt(np.mean(np.square(x))))


@unittest.skipUnless(HAVE_FFMPEG, 'needs FFmpeg')
class MixingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root = Path(self.tmp.name)
        write_wav(self.root / 'a.wav', tone(440, 2))
        write_wav(self.root / 'low.wav', tone(100, 2))
        write_wav(self.root / 'high.wav', tone(8000, 2))
        write_wav(self.root / 'k.wav', tone(1000, 2, .1))

    def render(self, tracks, **audio):
        target = self.root / f'mix-{len(list(self.root.glob("mix-*.wav")))}.wav'
        receipt = mix({'mode': 'mix', 'tracks': tracks, **audio}, self.root, target, 2)
        return read(target), receipt

    def test_validation(self):
        good = {'src': 'a.wav', 'volume': [[0, 0], [1, 1]], 'pan': [[0, -1], [2, 1]], 'highpass': 80, 'lowpass': 12000,
                'eq': [{'type': 'peak', 'freq': 3000, 'gain_db': 3, 'q': 1.5}, {'type': 'low_shelf', 'freq': 120, 'gain_db': -4}],
                'compressor': {'threshold_db': -20, 'ratio': 4, 'attack': .005, 'release': .2, 'makeup_db': 3, 'knee_db': 2},
                'denoise': 12, 'role': 'dialogue'}
        validate_audio({'mode': 'mix', 'tracks': [good], 'stems': True}, self.root, 2)
        for track, error in (({'pan': 2}, 'pan'), ({'volume': [[1, 1], [0, 1]]}, 'increase'), ({'highpass': 500, 'lowpass': 400}, 'below lowpass'),
                             ({'eq': [{'freq': 100, 'gain_db': 3, 'type': 'notch'}]}, 'type'), ({'eq': [{'freq': 100}]}, 'gain_db'),
                             ({'compressor': {'ratio': 50}}, 'ratio'), ({'denoise': 0}, 'denoise'), ({'role': 'vocals'}, 'role'),
                             ({'reverb': 1}, 'reverb')):
            with self.subTest(track), self.assertRaisesRegex(ContractError, error):
                validate_audio({'mode': 'mix', 'tracks': [{'src': 'a.wav', **track}]}, self.root, 2)

    def test_pan_and_keyframed_volume(self):
        centre, _ = self.render([{'src': 'a.wav'}]); level = rms(centre[:, 0])   # FFmpeg upmixes mono to stereo at -3 dB
        left, _ = self.render([{'src': 'a.wav', 'pan': -1}])
        self.assertAlmostEqual(rms(left[:, 0]), level, places=4); self.assertLess(rms(left[:, 1]), 1e-4)   # no boost
        half, _ = self.render([{'src': 'a.wav', 'pan': .5}])
        self.assertAlmostEqual(rms(half[:, 0]) / rms(half[:, 1]), .5, places=2)
        ramp, _ = self.render([{'src': 'a.wav', 'volume': [[0, 0], [2, 1]]}])
        quarter = [rms(ramp[k * RATE // 2:(k + 1) * RATE // 2, 0]) for k in range(4)]
        self.assertEqual(quarter, sorted(quarter)); self.assertLess(quarter[0], .06)
        self.assertAlmostEqual(quarter[3] / level, .875, delta=.04)   # mean gain over 1.5..2 s
        sweep, _ = self.render([{'src': 'a.wav', 'pan': [[0, -1], [2, 1]]}])   # keyframed pan moves left to right
        self.assertGreater(rms(sweep[:RATE // 4, 0]), 5 * rms(sweep[:RATE // 4, 1]))
        self.assertGreater(rms(sweep[-RATE // 4:, 1]), 5 * rms(sweep[-RATE // 4:, 0]))

    def test_filters_eq_compressor_and_denoise(self):
        low, _ = self.render([{'src': 'low.wav'}]); cut, _ = self.render([{'src': 'low.wav', 'highpass': 2000}])
        self.assertLess(rms(cut), rms(low) / 20)
        high, _ = self.render([{'src': 'high.wav'}]); dull, _ = self.render([{'src': 'high.wav', 'lowpass': 500}])
        self.assertLess(rms(dull), rms(high) / 20)
        flat, _ = self.render([{'src': 'k.wav'}]); boosted, _ = self.render([{'src': 'k.wav', 'eq': [{'freq': 1000, 'gain_db': 12, 'q': 1}]}])
        self.assertAlmostEqual(20 * np.log10(rms(boosted) / rms(flat)), 12, delta=.5)
        loud, _ = self.render([{'src': 'a.wav'}])
        squashed, _ = self.render([{'src': 'a.wav', 'compressor': {'threshold_db': -30, 'ratio': 10, 'attack': .001}}])
        self.assertLess(rms(squashed[RATE // 2:]), rms(loud[RATE // 2:]) / 3)
        rng = np.random.default_rng(3); write_wav(self.root / 'hiss.wav', rng.normal(0, .05, 2 * RATE))
        hiss, _ = self.render([{'src': 'hiss.wav'}]); quiet, _ = self.render([{'src': 'hiss.wav', 'denoise': 30}])
        self.assertLess(rms(quiet[RATE // 2:]), rms(hiss[RATE // 2:]) / 4)
        _, receipt = self.render([{'src': 'hiss.wav', 'denoise': 30}])
        self.assertAlmostEqual(receipt['placements'][0]['noise_floor_db'], 20 * np.log10(.05), delta=2.5)

    def test_an_eq_boost_that_clips_is_caught_before_the_render(self):
        with self.assertRaisesRegex(ContractError, 'clips'):
            validate_audio({'mode': 'mix', 'tracks': [{'src': 'a.wav', 'volume': 1.5, 'eq': [{'freq': 440, 'gain_db': 6}]}]}, self.root, 2)

    def test_stems_by_role_sum_to_the_mix(self):
        tracks = [{'src': 'a.wav', 'role': 'dialogue', 'volume': .5}, {'src': 'low.wav', 'role': 'music', 'volume': .3, 'pan': -.4},
                  {'src': 'k.wav', 'volume': [[0, 1], [2, 0]]}]
        out, receipt = self.render(tracks, stems=True, gain=.8, duck=[{'track': 1, 'under': 0, 'db': -12}])
        self.assertEqual(sorted(receipt['stems']), ['dialogue', 'music', 'other'])
        self.assertEqual(receipt['stems']['music']['tracks'], [1])
        parts = [read(self.root / receipt['stems'][r]['path']) for r in ('dialogue', 'music', 'other')]
        self.assertLess(np.abs(sum(parts) - out).max(), 2e-4)


@unittest.skipUnless(HAVE_FFMPEG, 'needs FFmpeg')
class AudioReactiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root = Path(self.tmp.name)
        quiet_then_loud = np.concatenate([np.zeros(RATE), tone(100, 1, .8)])   # 1 s silence, 1 s of bass
        write_wav(self.root / 'beat.wav', quiet_then_loud)
        (self.root / 'f').mkdir()
        Image.new('RGB', (64, 36), (200, 40, 40)).save(self.root / 'f' / '00000.png')

    def edit(self, binding, audio=True):
        e = {'canvas': {'w': 64, 'h': 36, 'fps': 10, 'frames': 20},
             'clips': {'A': {'frames_dir': 'f', 'n': 1, 'fps': 10, 'w': 64, 'h': 36}},
             'shots': [{'f0': 0, 'f1': 20, 'clip': 'A', 'speed': 0, 'fx': {'local_curves': {'red': [[0, 1], [1, 0]], 'mix': binding}}}]}
        if audio:
            e['audio'] = {'mode': 'mix', 'tracks': [{'src': 'beat.wav'}]}
        return e

    def test_envelope(self):
        from openkatana.audio_react import envelope
        x = np.concatenate([np.zeros(RATE), tone(100, 1, .8)])
        bass = envelope(x, 10, 20, 'bass', attack=0, release=0)
        self.assertEqual(bass[:9].max(), 0); self.assertTrue(np.all(bass[11:] > .95))
        treble = envelope(np.concatenate([np.zeros(RATE), tone(8000, 1, .8)]), 10, 20, 'bass', attack=0, release=0)
        self.assertLess(treble[11:19].max(), .05)   # a steady treble tone has no bass (only its abrupt start and end click)
        self.assertTrue(np.allclose(envelope(np.zeros(RATE), 10, 10), 0))
        slow = envelope(x, 10, 20, 'full', attack=.5, release=0)
        self.assertTrue(.1 < slow[11] < .5 < slow[19])   # the attack eases it in

    def test_validation(self):
        validate(self.edit({'audio': 'mix', 'band': 'bass', 'min': 0, 'max': 1, 'attack': .02, 'release': .3, 'threshold': .1}), self.root)
        validate(self.edit({'audio': 0, 'min': .2, 'max': .8}), self.root)
        for binding, audio, error in (({'audio': 'mix', 'min': 0, 'max': 2}, True, 'max'), ({'audio': 'mix', 'max': 1}, True, 'min is required'),
                                      ({'audio': 3, 'min': 0, 'max': 1}, True, 'track 3'), ({'audio': 'mix', 'min': 0, 'max': 1}, False, 'no audio'),
                                      ({'audio': 'mix', 'min': 0, 'max': 1, 'band': 'sub'}, True, 'band'),
                                      ({'audio': 'mix', 'min': 0, 'max': 1, 'gain': 2}, True, 'gain')):
            with self.subTest(binding), self.assertRaisesRegex(ContractError, error):
                validate(self.edit(binding, audio), self.root)

    def test_overlays_refuse_bindings(self):
        e = self.edit({'audio': 'mix', 'min': 0, 'max': 1})
        e['overlays'] = [{'type': 'adjust', 'f0': 0, 'f1': 20, 'look': 'bw', 'amt': {'audio': 'mix', 'min': 0, 'max': 1}}]
        with self.assertRaisesRegex(ContractError, 'amt'):
            validate(e, self.root)

    def test_a_bound_effect_follows_the_sound_in_the_render_and_preview(self):
        from openkatana.audio_react import attach
        from openkatana.preview import timeline_frames
        from openkatana.render import render
        edit = self.edit({'audio': 'mix', 'band': 'bass', 'min': 0, 'max': 1, 'attack': 0, 'release': 0})
        (self.root / 't.json').write_text(json.dumps(edit))
        render(self.root / 't.json', self.root / 'out')
        red = [np.asarray(Image.open(self.root / 'out' / 'frames' / f'{i:05d}.png').convert('RGB'))[18, 32, 0] for i in range(20)]
        self.assertTrue(all(abs(int(r) - 200) <= 1 for r in red[:9]), red)          # silence: the curve is mixed out
        self.assertTrue(all(abs(int(r) - 55) <= 3 for r in red[12:]), red)          # bass: red inverted (255 - 200)
        page = attach(validate(edit, self.root), self.root)
        self.assertEqual(len(page['_envelopes']), 1); self.assertNotIn('_envelopes', edit)
        self.assertTrue(any((self.root / '.openkatana/cache/envelopes').glob('*.json')))   # computed once, cached
        shots = timeline_frames(edit, self.root, self.root / 'prev', [2, 15])['preview_images']
        firsts = [np.asarray(Image.open(p).convert('RGB'))[..., 0].mean() for p in shots]
        self.assertGreater(firsts[0], firsts[1] + 100)


if __name__ == '__main__':
    unittest.main()


def band_db(x, lo, hi, mask=None):
    """Energy of x between lo and hi Hz in dB (optionally only where mask is 1)."""
    x = x if mask is None else x * mask
    spectrum = np.abs(np.fft.rfft(x)) ** 2; f = np.fft.rfftfreq(len(x), 1 / RATE)
    return 10 * np.log10(spectrum[(f >= lo) & (f < hi)].sum() + 1e-12)


@unittest.skipUnless(HAVE_FFMPEG, 'needs FFmpeg')
class DeesserAndBusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root = Path(self.tmp.name)
        t = np.arange(2 * RATE) / RATE; rng = np.random.default_rng(0)
        noise = np.fft.rfft(rng.standard_normal(len(t))); f = np.fft.rfftfreq(len(t), 1 / RATE)
        noise[(f < 6000) | (f > 9000)] = 0; ess = np.fft.irfft(noise, len(t)); ess *= .25 / np.sqrt(np.mean(ess ** 2))
        self.gate = ((t % .5) > .3).astype(float)   # 0.2 s of "s" every 0.5 s over a steady voice-like tone
        write_wav(self.root / 'ess.wav', .3 * np.sin(2 * np.pi * 300 * t) + ess * self.gate)
        write_wav(self.root / 'voice.wav', .3 * np.sin(2 * np.pi * 300 * t))
        click = np.zeros(2 * RATE); click[RATE // 10] = .8
        write_wav(self.root / 'click.wav', click)

    def render(self, tracks, **audio):
        target = self.root / f'mix-{len(list(self.root.glob("mix-*.wav")))}.wav'
        receipt = mix({'mode': 'mix', 'tracks': tracks, **audio}, self.root, target, 2)
        return read(target), receipt

    def test_the_deesser_lowers_sibilance_and_leaves_the_rest(self):
        deess = {'freq': 5000, 'threshold_db': -30, 'ratio': 8}
        dry, _ = self.render([{'src': 'ess.wav'}]); wet, _ = self.render([{'src': 'ess.wav', 'deess': deess}])
        self.assertLess(band_db(wet[:, 0], 6000, 9000, self.gate) - band_db(dry[:, 0], 6000, 9000, self.gate), -6)
        self.assertAlmostEqual(band_db(wet[:, 0], 200, 400), band_db(dry[:, 0], 200, 400), delta=.1)
        plain, _ = self.render([{'src': 'voice.wav'}]); idle, _ = self.render([{'src': 'voice.wav', 'deess': deess}])
        self.assertAlmostEqual(band_db(idle[:, 0], 20, 20000), band_db(plain[:, 0], 20, 20000), delta=.05)   # flat when idle
        both, _ = self.render([{'src': 'ess.wav', 'deess': deess, 'volume': .5}, {'src': 'ess.wav', 'deess': deess, 'volume': .5}])
        self.assertLess(np.abs(both - wet).max(), 2e-3)   # two de-essers share one filter graph without clashing

    def test_an_echo_bus_repeats_each_sound_darker_and_quieter(self):
        dry, _ = self.render([{'src': 'click.wav'}])
        out, receipt = self.render([{'src': 'click.wav', 'sends': {'slap': 1}}],
                                   buses={'slap': {'type': 'echo', 'delay': .3, 'feedback': .5, 'damping': 0, 'return_db': 0}})
        self.assertEqual(receipt['buses']['slap'], {'type': 'echo', 'return_db': 0, 'damping': 0, 'delay': .3, 'feedback': .5, 'senders': [0]})
        wet = out[:, 0] - dry[:, 0]; a = dry[RATE // 10, 0]
        for k, level in ((1, 1), (2, .5), (3, .25)):
            at = RATE // 10 + round(k * .3 * RATE)
            self.assertAlmostEqual(wet[at] / a, level, delta=.01)
            self.assertLess(np.abs(wet[at - 200:at - 2]).max(), .01 * a)
        dark, _ = self.render([{'src': 'click.wav', 'sends': {'slap': 1}}], buses={'slap': {'type': 'echo', 'delay': .3, 'damping': .8, 'return_db': 0}})
        first = slice(RATE // 10 + round(.3 * RATE) - 2400, RATE // 10 + round(.3 * RATE) + 2400)
        self.assertLess(band_db(dark[first, 0] - dry[first, 0], 6000, 20000), band_db(wet[first], 6000, 20000) - 10)
        unsent, _ = self.render([{'src': 'click.wav'}], buses={'slap': {'type': 'echo'}})   # a bus nobody sends to adds nothing
        self.assertEqual(np.abs(unsent - dry).max(), 0)

    def test_a_reverb_bus_waits_for_its_predelay_and_decays_at_its_rate(self):
        dry, _ = self.render([{'src': 'click.wav'}])
        bus = {'room': {'type': 'reverb', 'decay': 1.0, 'predelay': .05, 'damping': 0, 'return_db': 0}}
        out, _ = self.render([{'src': 'click.wav', 'sends': {'room': .5}}], buses=bus)
        again, _ = self.render([{'src': 'click.wav', 'sends': {'room': .5}}], buses=bus)
        self.assertEqual(np.abs(out - again).max(), 0)   # a fixed seed: the same tail every time
        wet = out[:, 0] - dry[:, 0]; start = RATE // 10 + round(.05 * RATE); a = dry[RATE // 10, 0]
        self.assertLess(np.abs(wet[:start - 2]).max(), 1e-3 * a)
        windows = [10 * np.log10(np.mean(wet[start + k * 2400:start + (k + 1) * 2400] ** 2)) for k in range(12)]   # 50 ms each
        slope = np.polyfit(np.arange(12) * .05 + .025, windows, 1)[0]
        self.assertAlmostEqual(slope, -60, delta=6)   # dB per second: -60 dB in 1.0 s
        self.assertAlmostEqual(np.sum(wet ** 2) / (.5 * a) ** 2, 1, delta=.1)   # unit-energy response: the send level is the wet level

    def test_buses_and_sends_are_validated(self):
        for audio, error in (({'buses': {'room': {'type': 'plate'}}}, 'reverb or echo'),
                             ({'buses': {'room': {'type': 'echo', 'decay': 2}}}, 'decay'),
                             ({'buses': {'a b': {'type': 'echo'}}}, 'name'),
                             ({'buses': {'room': {'type': 'reverb', 'decay': 20}}}, 'decay'),
                             ({'tracks': [{'src': 'click.wav', 'sends': {'hall': .5}}]}, "no bus named 'hall'"),
                             ({'tracks': [{'src': 'click.wav', 'sends': {'room': 2}}], 'buses': {'room': {'type': 'reverb'}}}, 'room'),
                             ({'tracks': [{'src': 'click.wav', 'deess': {'freq': 500}}]}, 'freq')):
            with self.subTest(audio), self.assertRaisesRegex(ContractError, error):
                validate_audio({'mode': 'mix', 'tracks': [{'src': 'click.wav'}], **audio}, self.root, 2)

    def test_a_return_joins_its_senders_stem_and_the_stems_still_sum_to_the_mix(self):
        tracks = [{'src': 'voice.wav', 'role': 'dialogue', 'volume': .5, 'sends': {'room': .4}},
                  {'src': 'click.wav', 'role': 'effects', 'sends': {'slap': .5}}]
        buses = {'room': {'type': 'reverb', 'decay': .6}, 'slap': {'type': 'echo', 'role': 'music'}}
        out, receipt = self.render(tracks, buses=buses, stems=True)
        self.assertEqual(receipt['stems']['dialogue']['buses'], ['room'])
        self.assertEqual(receipt['stems']['music']['buses'], ['slap'])
        parts = [read(self.root / receipt['stems'][r]['path']) for r in ('dialogue', 'effects', 'music')]
        self.assertLess(np.abs(sum(parts) - out).max(), 2e-4)
