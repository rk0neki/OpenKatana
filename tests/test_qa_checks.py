"""Expanded render QA (qa.py): localised and red flashes, clipping, container A/V sync, and the engine's text contrast,
overlap and face probes. Each fixture is built so that only the new rule can fire."""
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
import wave
from functools import partial
from pathlib import Path

import numpy as np
from PIL import Image

from openkatana.qa import _frame_stats, av_sync, clipping, render_qa, text_checks

FFMPEG = bool(shutil.which('ffmpeg'))
W, H, FPS = 240, 144, 30


def _chrome():
    try:
        from openkatana.render import chrome_path
        return bool(chrome_path()) and FFMPEG
    except Exception:
        return False


def movie(path, frame, n=60, audio=None):
    """Encode n frames from frame(i) -> HxWx3 uint8 (H.264, yuv420p, near-lossless), optionally with an audio input."""
    args = ['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{W}x{H}', '-r', str(FPS), '-i', '-']
    args += (audio or []) + ['-c:v', 'libx264', '-crf', '4', '-pix_fmt', 'yuv420p'] + (['-c:a', 'aac'] if audio else []) + [str(path)]
    data = b''.join(np.ascontiguousarray(frame(i), np.uint8).tobytes() for i in range(n))
    subprocess.run(args, input=data, check=True)
    return path


def edit(n=60):
    return {'canvas': {'w': W, 'h': H, 'fps': FPS, 'frames': n}, 'shots': [{'f0': 0, 'f1': n}], 'text': []}


def square(size_w, size_h, x=30, y=20, on=255, off=0, period=3):
    def frame(i):
        a = np.full((H, W, 3), off, np.uint8)
        if (i // period) % 2:
            a[y:y + size_h, x:x + size_w] = on
        return a
    return frame


def write_wav(path, samples, rate=8000):
    x = np.clip(samples, -1, 1)
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes((x * 32767).astype('<i2').tobytes())
    return path


@unittest.skipUnless(FFMPEG, 'needs FFmpeg')
class FlashTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.dir = Path(self.tmp.name)

    def codes(self, report):
        return [w['code'] for w in report['warnings']]

    def test_a_localised_strobe_is_found_that_the_whole_frame_average_misses(self):
        # a quarter-by-quarter white square on black, toggling every 3 frames: 5 flashes a second
        report = render_qa(edit(), movie(self.dir / 'local.mp4', square(W // 4, H // 4)), [], False)
        p = report['photosensitivity']
        self.assertLessEqual(p['max_flashes_per_second'], 3, 'the whole-frame average stays calm')
        self.assertGreater(p['local']['max_flashes_per_second'], 3)
        x0, y0, x1, y1 = p['local']['region']
        self.assertTrue(x0 <= 30 / W + .05 and x1 >= (30 + W // 4) / W - .05 and y0 <= 20 / H + .05, p['local']['region'])
        self.assertIn('flash_local', self.codes(report)); self.assertNotIn('flash_rate', self.codes(report))

    def test_a_strobe_smaller_than_a_quarter_of_a_region_is_not_a_flash(self):
        report = render_qa(edit(), movie(self.dir / 'small.mp4', square(W // 12, H // 12)), [], False)
        self.assertLessEqual(report['photosensitivity']['local']['max_flashes_per_second'], 3)
        self.assertNotIn('flash_local', self.codes(report))

    def test_red_flashes_whose_luminance_change_is_too_small_for_the_general_rule(self):
        # linear red 0.2 <-> 0.6: relative luminance changes by 0.085 (< 0.1), (R - G - B) x 320 by 128 (> 20)
        frame = lambda i: np.full((H, W, 3), (203, 0, 0) if (i // 3) % 2 else (124, 0, 0), np.uint8)
        report = render_qa(edit(), movie(self.dir / 'red.mp4', frame), [], False)
        p = report['photosensitivity']
        self.assertLessEqual(p['max_flashes_per_second'], 3); self.assertLessEqual(p['local']['max_flashes_per_second'], 3)
        self.assertGreater(p['red']['max_flashes_per_second'], 3)
        self.assertIn('red_flash', self.codes(report))
        calm = render_qa(edit(), movie(self.dir / 'still.mp4', lambda i: np.full((H, W, 3), (203, 0, 0), np.uint8)), [], False)
        self.assertEqual(calm['photosensitivity']['red']['max_flashes_per_second'], 0)

    def test_the_whole_frame_figures_are_still_ffmpegs_own_grey_values(self):
        path = movie(self.dir / 'grey.mp4', lambda i: (np.random.default_rng(i).random((H, W, 3)) * 255).astype(np.uint8), n=8)
        means, changes, problem, local = _frame_stats(path, fps=FPS)
        raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-vf', 'scale=160:96:flags=area,format=gray', '-f', 'rawvideo', '-'],
                             capture_output=True, check=True).stdout
        grey = np.frombuffer(raw, np.uint8).reshape(-1, 96, 160).astype(np.float32) / 255
        self.assertIsNone(problem)
        np.testing.assert_array_equal(means, grey.mean(axis=(1, 2)).astype(np.float32))
        self.assertEqual(set(local), {'general', 'red'})


@unittest.skipUnless(FFMPEG, 'needs FFmpeg')
class AudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.dir = Path(self.tmp.name)

    def test_clipping_runs(self):
        t = np.arange(16000) / 8000
        clean = clipping(write_wav(self.dir / 'clean.wav', .9 * np.sin(2 * np.pi * 220 * t)))
        self.assertEqual((clean['clipped_runs'], clean['over_full_scale']), (0, 0))
        hot = clipping(write_wav(self.dir / 'hot.wav', 1.6 * np.sin(2 * np.pi * 220 * t)))
        self.assertGreaterEqual(hot['clipped_runs'], 400); self.assertLess(hot['first_at_seconds'], .002)
        # one full-scale run across the boundary of two 1-second chunks is counted once, from where it starts
        x = np.zeros(16000); x[7000:9000] = 1.0
        edge = clipping(write_wav(self.dir / 'edge.wav', x), chunk_seconds=1)
        self.assertEqual((edge['clipped_runs'], edge['clipped_samples'], edge['first_at_seconds']), (1, 2000, .875))
        tail = np.zeros(16000); tail[-500:] = -1.0   # a run that lasts to the end of the audio
        self.assertEqual(clipping(write_wav(self.dir / 'tail.wav', tail), chunk_seconds=1)['first_at_seconds'], 1.938)
        exact = np.zeros(16000); exact[7500:8000] = 1.0   # a run that ends exactly at the chunk boundary
        self.assertEqual(clipping(write_wav(self.dir / 'exact.wav', exact), chunk_seconds=1)['first_at_seconds'], .938)

    def test_av_sync_and_clipping_in_render_qa(self):
        grey = lambda i: np.full((H, W, 3), 128, np.uint8)
        sine = ['-f', 'lavfi', '-i', 'sine=frequency=440:duration=2:sample_rate=48000']
        clean = render_qa(edit(), movie(self.dir / 'clean.mp4', grey, audio=sine + ['-shortest']), [], True)
        self.assertNotIn('av_sync', [w['code'] for w in clean['warnings']]); self.assertEqual(clean['av_sync']['packet_gaps'], 0)
        self.assertEqual(clean['clipping']['source'], 'delivered audio'); self.assertEqual(clean['clipping']['clipped_runs'], 0)
        late = ['-itsoffset', '0.12', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=1.88:sample_rate=48000']
        report = render_qa(edit(), movie(self.dir / 'late.mp4', grey, audio=late), [], True)
        self.assertGreater(report['av_sync']['start_offset_ms'], 60)
        self.assertIn('audio starts', next(w['message'] for w in report['warnings'] if w['code'] == 'av_sync'))
        # a copied recording may run up to 50 ms past the picture (validate_audio allows it): no warning at 60 fps
        long = ['-f', 'lavfi', '-i', 'sine=frequency=440:duration=2.045:sample_rate=48000']
        path = movie(self.dir / 'copy.mp4', grey, audio=long)
        sixty = {**edit(), 'canvas': {**edit()['canvas'], 'fps': 60}}
        self.assertIn('av_sync', [w['code'] for w in render_qa(sixty, path, [], True)['warnings']], 'a mix must end with the picture')
        copied = render_qa({**sixty, 'audio': {'mode': 'copy', 'src': 'x.m4a'}}, path, [], True)
        self.assertNotIn('av_sync', [w['code'] for w in copied['warnings']]); self.assertEqual(copied['av_sync']['audio'], 'copied recording')
        t = np.arange(96000) / 48000
        mix = write_wav(self.dir / 'mix.wav', 1.4 * np.sin(2 * np.pi * 220 * t), rate=48000)
        report = render_qa(edit(), self.dir / 'clean.mp4', [], True, mix=mix)
        self.assertEqual(report['clipping']['source'], 'mixed soundtrack before encoding')
        self.assertIn('audio_clipping', [w['code'] for w in report['warnings']])


class TextCheckTests(unittest.TestCase):
    def test_overlaps_faces_and_contrast_from_the_trace(self):
        e = {'text': [{'text': 'a'}, {'text': 'b'}, {'type': 'hook', 'name': 'x'}, {'text': 'far'}]}
        probe = lambda i, box, c=5: {'i': i, 'box': box, 'pixels': 10, 'contrast': c}
        trace = [{'frame': 0, 'text': [probe(0, [10, 10, 50, 20], 2.0), probe(1, [40, 15, 50, 20]), probe(3, [200, 200, 10, 10])]},
                 {'frame': 15, 'text': [probe(0, [10, 10, 50, 20], 4.0)], 'face': {'x': 35, 'y': 20, 'D': 10}},
                 {'frame': 30, 'text': [probe(0, [10, 10, 50, 20], 1.5)]}]
        r = text_checks(e, trace, 30)
        self.assertEqual(r['contrast'][0], {'median': 2.0, 'min': 1.5, 'probes': 3})
        self.assertEqual(r['low_contrast'], [0])
        self.assertEqual(r['overlaps'], [{'items': [0, 1], 'first_at_seconds': 0.0}])
        self.assertEqual(r['over_face'], [{'item': 0, 'first_at_seconds': .5}])
        self.assertEqual(r['not_measured'], [2])


@unittest.skipUnless(_chrome(), 'needs Chromium and FFmpeg')
class TextProbeRenderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root = Path(self.tmp.name)
        (self.root / 'white').mkdir()
        Image.new('RGB', (W, H), (255, 255, 255)).save(self.root / 'white' / '00000.png')
        from openkatana.bundled_fonts import FOLDER
        shutil.copyfile(FOLDER / 'Inter[opsz,wght].ttf', self.root / 'Inter.ttf')

    def timeline(self, text):
        return {'canvas': {'w': W, 'h': H, 'fps': FPS, 'frames': 3},
                'clips': {'w': {'frames_dir': 'white', 'n': 1, 'fps': FPS, 'w': W, 'h': H}},
                'shots': [{'f0': 0, 'f1': 3, 'clip': 'w', 'speed': 0}], 'fonts': [{'family': 'Inter', 'url': 'Inter.ttf'}], 'text': text}

    def render(self, text, name):
        from openkatana.render import render
        (self.root / f'{name}.json').write_text(json.dumps(self.timeline(text)))
        return render(self.root / f'{name}.json', self.root / name)

    def test_pale_text_is_warned_and_outlined_text_passes(self):
        pale = {'type': 'font', 'family': 'Inter', 'text': 'PALE', 'f0': 0, 'f1': 3, 'size': 40, 'fill': '#eeeeee', 'stroke': None, 'shadow': False, 'pos': [.5, .3]}
        bold = {**pale, 'text': 'BOLD', 'fill': '#ffffff', 'stroke': '#000000', 'lw': 6, 'pos': [.5, .75]}
        qa = self.render([pale, bold], 'two')['qa']
        self.assertLess(qa['text']['contrast'][0]['median'], 1.5)
        self.assertGreater(qa['text']['contrast'][1]['median'], 7)
        self.assertEqual(qa['text']['low_contrast'], [0]); self.assertEqual(qa['text']['overlaps'], [])
        self.assertIn('text_contrast', [w['code'] for w in qa['warnings']])
        trace = json.loads((self.root / 'two' / 'frame-trace.json').read_text())
        self.assertEqual([r['frame'] for r in trace if r.get('text')], [0, 1], 'every half second and each middle frame')
        qa = self.render([bold, {**bold, 'text': 'OVER', 'pos': [.52, .75]}], 'overlap')['qa']
        self.assertEqual(qa['text']['overlaps'][0]['items'], [0, 1])
        self.assertIn('text_overlap', [w['code'] for w in qa['warnings']])

    def test_the_probe_reads_only(self):
        from openkatana.http_runtime import LocalHTTPServer
        from openkatana.render import Handler, chrome_path, guard_page, open_engine, playwright
        pale = {'type': 'font', 'family': 'Inter', 'text': 'PALE', 'f0': 0, 'f1': 3, 'size': 40, 'fill': '#888888', 'stroke': '#000000'}
        server = LocalHTTPServer(('127.0.0.1', 0), partial(Handler, project=self.root))
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close()))
        from openkatana.contracts import validate
        with playwright()() as pw:
            browser = pw.chromium.launch(executable_path=chrome_path(), headless=True, args=['--disable-gpu'])
            try:
                page = browser.new_page(); guard_page(page, server.server_port); open_engine(page, server.server_port)
                page.evaluate('(e) => OpenKatana.boot(e)', validate(self.timeline([pale]), self.root))
                probed = page.evaluate('(f) => OpenKatana.render(f)', 1)
                page.evaluate('() => { window.OPENKATANA_TEXT_PROBE = false; }')
                plain = page.evaluate('(f) => OpenKatana.render(f)', 1)
            finally:
                browser.close()
        self.assertEqual(len(probed['text']), 1); self.assertNotIn('text', plain)
        self.assertEqual(probed['png'], plain['png'], 'the probed frame is pixel for pixel the same')


if __name__ == '__main__':
    unittest.main()
