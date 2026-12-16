"""Render speed options (issue #20): parallel workers, frames streamed to FFmpeg, GPU rasterization and hardware
encoders. Parallel and streamed renders must give the same frames and video as the one-worker PNG render."""
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from functools import partial
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

from openkatana.contracts import ContractError

W, H, N = 96, 54, 18
HAVE_FFMPEG = bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))


def _chrome():
    try:
        from openkatana.render import chrome_path
        return bool(chrome_path()) and HAVE_FFMPEG
    except Exception:
        return False


def video_md5(movie):
    return subprocess.run(['ffmpeg', '-v', 'error', '-i', str(movie), '-map', '0:v:0', '-c', 'copy', '-f', 'md5', '-'],
                          check=True, capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.strip()


CLEAN_ENV = {k: '' for k in ('OPENKATANA_RENDER_WORKERS', 'OPENKATANA_RENDER_STREAM', 'OPENKATANA_RENDER_GPU', 'OPENKATANA_ENCODER')}


class RenderSettingsTests(unittest.TestCase):
    def settings(self, **kw):
        from openkatana.render import render_settings
        return render_settings(**kw)

    def test_defaults_keep_the_original_render(self):
        with mock.patch.dict(os.environ, CLEAN_ENV):
            self.assertEqual(self.settings(), {'workers': 1, 'stream': False, 'gpu': False, 'encoder': 'libx264'})

    def test_environment_fills_omitted_options_only_at_the_entry_points(self):
        from openkatana.render import environment_options
        env = {'OPENKATANA_RENDER_WORKERS': '3', 'OPENKATANA_RENDER_STREAM': '1', 'OPENKATANA_RENDER_GPU': 'yes', 'OPENKATANA_ENCODER': 'auto'}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(self.settings(**environment_options({})), {'workers': 3, 'stream': True, 'gpu': True, 'encoder': 'auto'})
            given = {'workers': 2, 'stream': False, 'gpu': False, 'encoder': 'libx264'}
            self.assertEqual(environment_options(given), given)
            # render() itself ignores the environment, so a caller that reads the PNG frames still gets them
            self.assertEqual(self.settings(), {'workers': 1, 'stream': False, 'gpu': False, 'encoder': 'libx264'})

    def test_auto_workers_never_split_a_timeline_with_hooks(self):
        with mock.patch.dict(os.environ, CLEAN_ENV), mock.patch('os.cpu_count', return_value=16):
            self.assertEqual(self.settings(workers='auto')['workers'], 4)
            self.assertEqual(self.settings(workers='auto', hooks=True)['workers'], 1)
            self.assertEqual(self.settings(workers=3, hooks=True)['workers'], 3)   # an explicit count is honoured

    def test_bad_options_are_rejected(self):
        for kw, text in (({'workers': 0}, 'workers'), ({'workers': 33}, 'workers'), ({'workers': True}, 'workers'),
                         ({'workers': 1.5}, 'workers'), ({'workers': 'many'}, 'workers'), ({'stream': 'yes'}, 'stream'),
                         ({'gpu': 1}, 'gpu'), ({'encoder': 'h264_quicksync'}, 'encoder')):
            with self.subTest(kw=kw), self.assertRaisesRegex(ContractError, text):
                self.settings(**kw)

    def test_unavailable_hardware_encoder_falls_back_to_libx264(self):
        from openkatana import render
        with mock.patch.object(render, 'encoder_problem', return_value='Cannot load nvcuda.dll'):
            used, note = render.choose_encoder('h264_nvenc')
            self.assertEqual(used, 'libx264'); self.assertIn('nvcuda', note)
            self.assertEqual(render.choose_encoder('auto')[0], 'libx264')
        with mock.patch.object(render, 'encoder_problem', return_value=None):
            self.assertEqual(render.choose_encoder('auto'), ('h264_nvenc', None))
            self.assertEqual(render.choose_encoder('hevc_nvenc'), ('hevc_nvenc', None))
        self.assertEqual(render.choose_encoder('libx264'), ('libx264', None))

    def test_auto_takes_the_first_working_h264_hardware_encoder(self):
        from openkatana import render
        works = {'h264_qsv'}
        with mock.patch.object(render, 'encoder_problem', side_effect=lambda name, *a: None if name in works else 'no device'):
            self.assertEqual(render.choose_encoder('auto'), ('h264_qsv', None))
            used, note = render.choose_encoder('libsvtav1')
            self.assertEqual(used, 'libx264'); self.assertTrue(note.startswith('libsvtav1 is not available (libsvtav1: no device)'))
            works.clear()
            used, note = render.choose_encoder('auto')
            self.assertEqual(used, 'libx264')
            self.assertEqual(note.count('no device'), len(render.AUTO_ENCODERS))

    def test_every_encoder_is_offered_by_the_tool_and_the_cli(self):
        import typing
        from openkatana import render
        from openkatana.agent_api import AgentAPI
        offered = typing.get_args(typing.get_args(AgentAPI.start_render.__annotations__['encoder'])[0])
        self.assertEqual(set(offered), {'auto', *render.ENCODERS})
        import openkatana.cli as cli
        source = Path(cli.__file__).read_text(encoding='utf-8')
        for name in render.ENCODERS:
            self.assertIn(f"'{name}'", source)
        self.assertTrue(set(render.UNTESTED_ENCODERS) <= set(render.ENCODERS))

    def test_the_default_encode_arguments_are_unchanged(self):
        from openkatana.render import VIDEO_ENCODE
        self.assertEqual(VIDEO_ENCODE, ['-vf', 'scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,'
                                        'setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709',
                                        '-c:v', 'libx264', '-crf', '18', '-preset', 'medium',
                                        '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709'])

    def test_gpu_is_off_unless_asked(self):
        from openkatana.render import browser_args
        self.assertEqual(browser_args(False), ['--disable-gpu'])
        self.assertNotIn('--disable-gpu', browser_args(True))


@unittest.skipUnless(HAVE_FFMPEG, 'needs ffmpeg')
class FrameStreamTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root = Path(self.tmp.name)
        self.frames = self.root / 'frames'; self.frames.mkdir()
        for i in range(N):
            Image.new('RGB', (W, H), (12 * i, 255 - 12 * i, 90)).save(self.frames / f'{i:05d}.png')
        self.canvas = {'w': W, 'h': H, 'fps': 30, 'frames': N}

    def test_streamed_frames_encode_to_the_same_video_as_png_files(self):
        from openkatana.render import FrameStream, encode
        encode(self.frames, self.canvas, self.root / 'files.mp4')
        stream = FrameStream(self.canvas, self.root / 'piped.mp4')
        for i in range(N):
            stream.write((self.frames / f'{i:05d}.png').read_bytes())
        stream.close()
        self.assertEqual(video_md5(self.root / 'piped.mp4'), video_md5(self.root / 'files.mp4'))

    def test_a_copied_soundtrack_keeps_every_packet_when_streaming(self):
        from openkatana.render import FrameStream, audio_packets, soundtrack_check
        track = self.root / 'track.m4a'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000', '-t', '0.603',
                        '-c:a', 'aac', str(track)], check=True, capture_output=True, stdin=subprocess.DEVNULL)
        stream = FrameStream(self.canvas, self.root / 'video.mp4', soundtrack=track)
        for i in range(N):
            stream.write((self.frames / f'{i:05d}.png').read_bytes())
        stream.close()
        unchanged, details, problem = soundtrack_check(track, self.root / 'video.mp4')
        self.assertTrue(unchanged, problem)
        self.assertFalse((self.root / 'video.picture.mp4').exists())

    def test_a_broken_stream_reports_ffmpegs_error(self):
        from openkatana.render import FrameStream
        stream = FrameStream(self.canvas, self.root / 'video.mp4')
        with self.assertRaisesRegex(RuntimeError, 'ffmpeg failed'):
            for _ in range(200):   # not a PNG: FFmpeg stops reading
                stream.write(b'not a png' * 4096)
            stream.close()
        stream.abort()

    @unittest.skipUnless(HAVE_FFMPEG and __import__('openkatana.render', fromlist=['x']).encoder_problem('h264_nvenc') is None,
                         'needs an NVIDIA encoder')
    def test_nvenc_encodes_the_exact_frame_count_with_bt709_tags(self):
        from openkatana.render import choose_encoder, encode, probe
        big = self.root / 'big'; big.mkdir()
        for i in range(N):
            Image.new('RGB', (320, 180), (12 * i, 40, 90)).save(big / f'{i:05d}.png')
        for name in ('h264_nvenc', 'hevc_nvenc'):
            with self.subTest(name):
                encode(big, {'w': 320, 'h': 180, 'fps': 30, 'frames': N}, self.root / f'{name}.mp4', encoder=name)
                video = next(s for s in probe(self.root / f'{name}.mp4')['streams'] if s['codec_type'] == 'video')
                self.assertEqual((int(video['nb_read_frames']), video.get('color_primaries')), (N, 'bt709'))
        # NVENC refuses frames this small; the check runs at the real size and falls back to libx264
        used, note = choose_encoder('h264_nvenc', W, H)
        self.assertEqual(used, 'libx264'); self.assertIn('h264_nvenc', note)

    def test_quick_sync_and_svt_av1_encode_the_exact_frame_count_with_bt709_tags(self):
        from openkatana.render import encode, encoder_problem, probe
        frames = self.root / 'qsv'; frames.mkdir()
        for i in range(N):
            Image.new('RGB', (320, 180), (12 * i, 40, 90)).save(frames / f'{i:05d}.png')
        tried = 0
        for name, codec in (('h264_qsv', 'h264'), ('hevc_qsv', 'hevc'), ('libsvtav1', 'av1')):
            if not HAVE_FFMPEG or encoder_problem(name, 320, 180) is not None:
                continue   # this machine or FFmpeg build lacks it; the fallback is covered with mocks
            tried += 1
            with self.subTest(name):
                encode(frames, {'w': 320, 'h': 180, 'fps': 30, 'frames': N}, self.root / f'{name}.mp4', encoder=name)
                video = next(s for s in probe(self.root / f'{name}.mp4')['streams'] if s['codec_type'] == 'video')
                self.assertEqual((video['codec_name'], int(video['nb_read_frames']), video.get('color_primaries')), (codec, N, 'bt709'))
        if not tried:
            self.skipTest('no Quick Sync or SVT-AV1 encoder here')


@unittest.skipUnless(_chrome(), 'needs Chrome and ffmpeg')
class ParallelRenderTests(unittest.TestCase):
    """A moving square through an echo (a time effect: each frame re-renders earlier ones) and a transition."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root = Path(self.tmp.name)
        (self.root / 'f').mkdir()
        for i in range(N):
            a = np.zeros((H, W, 3), np.uint8); x = 4 + 4 * i
            a[18:30, x:x + 10] = (255, 200, 40)
            Image.fromarray(a).save(self.root / 'f' / f'{i:05d}.png')
        clip = {'frames_dir': 'f', 'n': N, 'fps': 30, 'w': W, 'h': H}
        edit = {'canvas': {'w': W, 'h': H, 'fps': 30, 'frames': N, 'bg': '#000000'}, 'clips': {'A': clip},
                'shots': [{'f0': 0, 'f1': 9, 'clip': 'A', 'fx': {'local_echo': {'echo_time': -.067, 'number_of_echoes': 3, 'decay': .6}}},
                          {'f0': 9, 'f1': N, 'clip': 'A', 'srcf': 9, 'transition': {'type': 'dissolve', 'd': .2},
                           'fx': {'local_twirl': {'angle': [[0, 0], [.3, 120]], 'radius': .5}}}]}
        (self.root / 't.json').write_text(json.dumps(edit))

    def render(self, name, **options):
        from openkatana.render import render
        with mock.patch.dict(os.environ, CLEAN_ENV):
            return render(self.root / 't.json', self.root / name, **options)

    def test_parallel_and_streamed_renders_match_the_single_worker_render(self):
        one = self.render('one')
        for name, options in (('three', {'workers': 3}), ('streamed', {'workers': 3, 'stream': True})):
            with self.subTest(name):
                other = self.render(name, **options)
                self.assertEqual(other['frame_hashes'], one['frame_hashes'])
                self.assertEqual(video_md5(self.root / name / 'video.mp4'), video_md5(self.root / 'one' / 'video.mp4'))
                trace = json.loads((self.root / name / 'frame-trace.json').read_text(encoding='utf-8'))
                self.assertEqual(trace, json.loads((self.root / 'one' / 'frame-trace.json').read_text(encoding='utf-8')))
                self.assertEqual(other['render_settings']['workers'], 3)
        self.assertEqual(len(list((self.root / 'three' / 'frames').glob('*.png'))), N)
        self.assertFalse((self.root / 'streamed' / 'frames').exists())
        self.assertEqual(json.loads((self.root / 'streamed' / 'progress.json').read_text(encoding='utf-8')),
                         {'rendered_frames': N, 'frames': N})
        self.assertEqual(one['render_settings'], {'workers': 1, 'stream': False, 'gpu': False, 'gpu_renderer': None,
                                                  'encoder': 'libx264', 'encoder_requested': 'libx264', 'encoder_note': None})

    def test_the_cross_frame_cache_changes_no_pixel(self):
        # Stacked time effects: posterize time's nested renders are leaves (kept across frames), echo's include the
        # posterized frames (kept for one frame only), frame blend and time displacement read several frames each.
        from openkatana import render as module
        edit = json.loads((self.root / 't.json').read_text(encoding='utf-8'))
        edit['shots'][0]['fx'] = {'local_posterize_time': {'fps': 10}, 'local_echo': {'echo_time': -.067, 'number_of_echoes': 3, 'decay': .6}}
        edit['shots'][1]['fx'] = {'local_frame_blend': {'samples': 3}, 'local_time_displacement': {'max_displacement': .1, 'levels': 4},
                                  'local_twirl': {'angle': 40, 'radius': .5}}
        (self.root / 't.json').write_text(json.dumps(edit))
        cached = self.render('cached', workers=3)
        real_open = module.open_engine
        def opened(script):
            def open_engine(page, port):
                real_open(page, port); page.evaluate(script)
            return open_engine
        with mock.patch.object(module, 'open_engine', opened('() => { window.OPENKATANA_NO_FRAME_CACHE = true; }')):
            plain = self.render('plain')
        self.assertEqual(cached['frame_hashes'], plain['frame_hashes'])
        # A cache of two frames, while echo and frame blend each hold more than two: evicted frames still in use must
        # keep their pictures (a 16-echo frame at 4K asks for more frames than the real cache keeps).
        edit['shots'][0]['fx'] = {'local_echo': {'echo_time': -.034, 'number_of_echoes': 4, 'decay': .7, 'operator': 'composite_back'}}
        edit['shots'][1]['fx'] = {'local_frame_blend': {'samples': 5}}
        (self.root / 't.json').write_text(json.dumps(edit))
        with mock.patch.object(module, 'open_engine', opened('() => { window.OPENKATANA_NO_FRAME_CACHE = true; }')):
            plain = self.render('plain-held')
        with mock.patch.object(module, 'open_engine', opened(f'() => {{ window.OPENKATANA_FRAME_CACHE_BYTES = {2 * W * H * 4}; }}')):
            tiny = self.render('tiny')
        self.assertEqual(tiny['frame_hashes'], plain['frame_hashes'])

    def test_the_preview_draws_the_frame_render_encodes(self):
        # Studio's preview calls OpenKatana.draw (no PNG encode); render must report the same canvas plus the PNG.
        from openkatana import render as module
        from openkatana.contracts import validate
        from openkatana.http_runtime import LocalHTTPServer
        edit = validate(json.loads((self.root / 't.json').read_text(encoding='utf-8')), self.root)
        server = LocalHTTPServer(('127.0.0.1', 0), partial(module.Handler, project=self.root))
        threading.Thread(target=server.serve_forever, daemon=True).start(); self.addCleanup(lambda: (server.shutdown(), server.server_close()))
        with module.playwright()() as p:
            browser = p.chromium.launch(executable_path=module.chrome_path(), headless=True, args=['--disable-gpu'])
            page = browser.new_page(); module.guard_page(page, server.server_port); module.open_engine(page, server.server_port)
            page.evaluate('(e) => OpenKatana.boot(e)', edit)
            for frame in (2, 9, 11):   # echo, the dissolve, twirl
                with self.subTest(frame=frame):
                    rendered = page.evaluate('(f) => OpenKatana.render(f)', frame)
                    drawn = page.evaluate("async (f) => { const r = await OpenKatana.draw(f); return {r, png: document.getElementById('output').toDataURL('image/png').split(',')[1]}; }", frame)
                    self.assertEqual(drawn['png'], rendered.pop('png'))
                    self.assertEqual(drawn['r'], rendered)
            browser.close()

    def test_the_bench_reports_each_configuration_and_compares_frames(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('render_bench', Path(__file__).resolve().parents[1] / 'scripts/render_bench.py')
        bench = importlib.util.module_from_spec(spec); spec.loader.exec_module(bench)
        with self.assertRaises(SystemExit):
            bench.parse_config('workers=4,colour=1')
        with self.assertRaises(Exception):
            bench.parse_config('encoder=h264_quicksync')
        self.assertEqual(bench.parse_config('workers=auto,stream=1,gpu=0'), {'workers': 'auto', 'stream': True, 'gpu': False})
        with mock.patch.dict(os.environ, {**CLEAN_ENV, 'OPENKATANA_RENDER_STREAM': '1'}), mock.patch('builtins.print'):
            report = bench.main([str(self.root / 't.json'), '--out', str(self.root / 'bench'), '--config', 'workers=1', '--config', 'workers=2,stream=1'])
        self.assertEqual([(r['config'], r['settings']['workers'], r['settings']['stream'], r['identical_to_first']) for r in report['runs']],
                         [('workers=1', 1, False, N), ('workers=2,stream=1', 2, True, N)])
        self.assertEqual(json.loads((self.root / 'bench/bench.json').read_text(encoding='utf-8')), report)
        with self.assertRaises(SystemExit):   # never renders into a folder that has something in it
            bench.main([str(self.root / 't.json'), '--out', str(self.root / 'bench')])

    def test_more_workers_than_frames_is_capped(self):
        from openkatana import render as module
        seen = []
        def record(port, edit, workers, gpu, frames, **kw):   # no browsers: only the worker count matters here
            seen.append(workers); raise RuntimeError('stop after counting')
        with mock.patch.object(module, '_render_frames', record), self.assertRaisesRegex(RuntimeError, 'stop'):
            self.render('many', workers=32)
        self.assertEqual(seen, [N])

    def test_a_failing_worker_stops_the_render_and_leaves_no_video(self):
        from openkatana import render as module
        real = module._render_worker
        def flaky(port, edit, picks, gpu, executable, frames):
            if picks.start == 1:
                raise RuntimeError('Render failed at frame 1: boom')
            return real(port, edit, picks, gpu, executable, frames)
        with mock.patch.object(module, '_render_worker', flaky):
            with self.assertRaisesRegex(RuntimeError, 'boom'):
                self.render('broken', workers=2, stream=True)
        self.assertFalse((self.root / 'broken' / 'video.mp4').exists())


class FailureHandlingTests(unittest.TestCase):
    """Failures must never leave threads waiting forever, FFmpeg running or temporary files behind."""

    @unittest.skipUnless(os.name == 'nt', 'Windows: a package manager shim runs the real program as its child')
    def test_stopping_ffmpeg_also_stops_a_shims_child(self):
        """Chocolatey's ffmpeg.exe is a shim that starts the real FFmpeg; stopping the shim must stop that one too, or
        the partial video stays open and cannot be deleted."""
        import sys
        from openkatana.render import remove_file, stop_process
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'video.mp4'
            child = f"import time; f = open({str(target)!r}, 'wb'); f.write(b'x'); f.flush(); time.sleep(60)"
            shim = subprocess.Popen([sys.executable, '-c', f"import subprocess, sys; subprocess.Popen([sys.executable, '-c', {child!r}]).wait()"])
            end = time.monotonic() + 20
            while not target.exists():
                self.assertLess(time.monotonic(), end); time.sleep(.05)
            stop_process(shim); shim.wait(10)
            remove_file(target, wait=5)
            self.assertFalse(target.exists())

    def fake_worker(self):
        def worker(port, edit, picks, gpu, executable, frames):
            for f in picks:
                frames.turn(f); frames.put(f, b'x', {'frame': f}, 'h')
            return [], [], None
        return worker

    def test_a_worker_thread_that_cannot_start_leaves_no_thread_waiting(self):
        from openkatana import render
        real_start = threading.Thread.start
        def flaky_start(thread):
            if thread.name == 'openkatana-render-1':
                raise RuntimeError("can't start new thread")
            real_start(thread)
        frames = render._OrderedFrames(100, 4, lambda f, d: None, lambda n: None)
        with mock.patch.object(render, '_render_worker', self.fake_worker()), mock.patch.object(render, 'chrome_path', return_value=None), \
                mock.patch.object(threading.Thread, 'start', flaky_start), self.assertRaisesRegex(RuntimeError, "can't start"):
            render._render_frames(0, {'canvas': {'frames': 100}}, 2, False, frames)
        time.sleep(.6)
        self.assertEqual([th.name for th in threading.enumerate() if th.name.startswith('openkatana-render')], [])

    def test_fail_never_waits_for_a_blocked_write(self):
        from openkatana import render
        gate = threading.Event(); self.addCleanup(gate.set)
        frames = render._OrderedFrames(10, 4, lambda f, d: gate.wait(), lambda n: None)
        frames.put(0, b'x', {}, 'h')
        time.sleep(.2)   # the writer is now inside the blocked write
        done = threading.Event()
        threading.Thread(target=lambda: (frames.fail(), done.set()), daemon=True).start()
        self.assertTrue(done.wait(2))

    def test_a_failing_worker_ends_ffmpeg_before_waiting_for_a_blocked_write(self):
        from openkatana import render
        unblock = threading.Event(); self.addCleanup(unblock.set)
        def blocked_write(f, data):
            unblock.wait(30)
            raise BrokenPipeError('ffmpeg was stopped')
        def worker(port, edit, picks, gpu, executable, frames):
            if picks.start == 1:
                time.sleep(.3); raise RuntimeError('Render failed at frame 1: boom')
            for f in picks:
                frames.turn(f); frames.put(f, b'x', {'frame': f}, 'h')
            return [], [], None
        frames = render._OrderedFrames(40, 4, blocked_write, lambda n: None)
        started = time.monotonic()
        with mock.patch.object(render, '_render_worker', worker), mock.patch.object(render, 'chrome_path', return_value=None), \
                self.assertRaisesRegex(RuntimeError, 'boom'):
            render._render_frames(0, {'canvas': {'frames': 40}}, 2, False, frames, on_fail=unblock.set)
        self.assertLess(time.monotonic() - started, 10)

    def test_an_encoder_that_stops_reading_fails_the_render(self):
        from openkatana import render
        gate = threading.Event(); self.addCleanup(gate.set)
        frames = render._OrderedFrames(20, 4, lambda f, d: gate.wait(), lambda n: None)
        aborted = []
        with mock.patch.object(render, 'STALL_SECONDS', .4), mock.patch.object(render, '_render_worker', self.fake_worker()), \
                mock.patch.object(render, 'chrome_path', return_value=None), self.assertRaisesRegex(RuntimeError, 'stopped accepting frames'):
            render._render_frames(0, {'canvas': {'frames': 20}}, 2, False, frames, on_fail=lambda: (aborted.append(1), gate.set()))
        self.assertTrue(aborted)

    def test_a_hardware_encoder_that_fails_on_the_frames_is_replaced_by_libx264(self):
        from openkatana import render
        calls = []
        def encode(frames, canvas, movie, soundtrack=None, mixed=None, encoder='libx264'):
            calls.append(encoder)
            if encoder != 'libx264':
                raise RuntimeError('ffmpeg failed: OpenEncodeSessionEx failed: out of memory (10)')
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(render, 'encode', encode):
            used, note = render._encode_frames(Path(tmp), {}, Path(tmp) / 'v.mp4', None, None, 'h264_nvenc')
        self.assertEqual((calls, used), (['h264_nvenc', 'libx264'], 'libx264'))
        self.assertIn('OpenEncodeSessionEx', note)
        with mock.patch.object(render, 'encode', side_effect=RuntimeError('ffmpeg failed: disk full')), self.assertRaisesRegex(RuntimeError, 'disk full'):
            render._encode_frames(Path('.'), {}, Path('v.mp4'), None, None, 'libx264')

    def test_a_typo_in_an_on_off_environment_variable_is_refused(self):
        from openkatana.render import environment_options
        with mock.patch.dict(os.environ, {**CLEAN_ENV, 'OPENKATANA_RENDER_STREAM': 'tru'}), \
                self.assertRaisesRegex(ContractError, 'OPENKATANA_RENDER_STREAM'):
            environment_options({})
        with mock.patch.dict(os.environ, {**CLEAN_ENV, 'OPENKATANA_RENDER_GPU': 'off'}):
            self.assertEqual(environment_options({}), {'gpu': False})

    def test_a_failed_json_write_leaves_no_temporary_file(self):
        from openkatana.render import write_json
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'out.json'
            with mock.patch.object(Path, 'replace', side_effect=OSError(28, 'No space left on device')), self.assertRaises(OSError):
                write_json(target, {'a': 1})
            self.assertEqual(list(Path(tmp).iterdir()), [])

    @unittest.skipUnless(HAVE_FFMPEG, 'needs ffmpeg')
    def test_a_failed_stream_ends_ffmpeg_and_deletes_the_partial_video(self):
        from openkatana.render import FrameStream
        with tempfile.TemporaryDirectory() as tmp:
            stream = FrameStream({'w': W, 'h': H, 'fps': 30, 'frames': N}, Path(tmp) / 'video.mp4')
            try:
                stream.write(b'not a png' * 64)
            except RuntimeError:
                pass
            with self.assertRaisesRegex(RuntimeError, 'ffmpeg failed'):
                stream.close()
            self.assertIsNotNone(stream.process.poll())
            self.assertTrue(stream.process.stderr.closed)
            self.assertFalse((Path(tmp) / 'video.mp4').exists())
            stream.abort()   # a second clean-up is harmless


class JobOptionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        from openkatana import projects
        self.root = Path(self.tmp.name) / 'p'
        projects.create(self.root, 'jobs')
        Image.new('RGB', (64, 36), (10, 20, 30)).save(Path(self.tmp.name) / 'a.png')
        asset = projects.import_asset(self.root, Path(self.tmp.name) / 'a.png')
        projects.save(self.root, projects.plan(self.root, [asset['id']], seconds=.2, width=64, height=36)['timeline'], None)

    def test_bad_options_fail_before_a_worker_starts(self):
        from openkatana import jobs
        with mock.patch('subprocess.Popen') as popen:
            with self.assertRaisesRegex(ContractError, 'workers'):
                jobs.start(self.root, 'r1', {'workers': 0})
            with self.assertRaisesRegex(ContractError, 'Unknown render option'):
                jobs.start(self.root, 'r2', {'speed': 'fast'})
            popen.assert_not_called()

    def test_options_are_recorded_for_the_worker(self):
        from openkatana import jobs
        with mock.patch('subprocess.Popen') as popen:
            popen.return_value.pid = os.getpid()
            job = jobs.start(self.root, 'r3', {'workers': 'auto', 'stream': True, 'gpu': None, 'encoder': None})
        saved = json.loads((jobs.folder(self.root, job['id']) / 'job.json').read_text(encoding='utf-8'))
        self.assertEqual(saved['render'], {'workers': 'auto', 'stream': True, 'gpu': False, 'encoder': 'libx264'})
        with mock.patch('openkatana.render.render') as render:
            render.return_value = {'frames': 6, 'sha256': 'x'}
            jobs.run_worker(self.root, job['id'])
        self.assertEqual(render.call_args.kwargs, {'workers': 'auto', 'stream': True, 'gpu': False, 'encoder': 'libx264'})

    def test_the_environment_applies_to_jobs_and_an_argument_wins(self):
        from openkatana import jobs
        with mock.patch('subprocess.Popen') as popen, \
                mock.patch.dict(os.environ, {**CLEAN_ENV, 'OPENKATANA_RENDER_STREAM': '1', 'OPENKATANA_RENDER_WORKERS': '2'}):
            popen.return_value.pid = os.getpid()
            job = jobs.start(self.root, 'r4', {'workers': 3})
        saved = json.loads((jobs.folder(self.root, job['id']) / 'job.json').read_text(encoding='utf-8'))
        self.assertEqual(saved['render'], {'workers': 3, 'stream': True, 'gpu': False, 'encoder': 'libx264'})

    def test_hosted_renders_use_one_worker_and_libx264(self):
        from openkatana.hosted.dispatch import HostedAPI, validate_call
        with self.assertRaises(Exception):
            validate_call('start_render', {'project_id': 'p', 'request_id': 'r', 'workers': 8})
        with mock.patch('openkatana.agent_api.AgentAPI.start_render', return_value={'state': 'running'}) as start:
            HostedAPI(Path(self.tmp.name)).start_render('p', 'r')
        self.assertEqual(start.call_args.kwargs, {'workers': 1, 'stream': False, 'gpu': False, 'encoder': 'libx264', 'master': None})


if __name__ == '__main__':
    unittest.main()
