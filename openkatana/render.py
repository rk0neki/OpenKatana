from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import threading
import time
from functools import lru_cache, partial
from http.server import SimpleHTTPRequestHandler
from .http_runtime import LocalHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .contracts import ContractError, local_path, validate


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def write_json(path: Path, obj):
    """Write atomically. Each writer uses its own temporary file, so concurrent writers never share one; on Windows the
    final rename is retried while a reader briefly holds the target open."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f'{path.name}.{os.getpid()}.{threading.get_ident()}.tmp')
    try:
        temp.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding='utf-8')
        for attempt in range(100):
            try:
                temp.replace(path); return
            except PermissionError:
                if attempt == 99:
                    raise
                time.sleep(.01)
    except BaseException:
        temp.unlink(missing_ok=True)   # a failed write or rename leaves no temporary file behind
        raise


def read_json(path: Path):
    """Read a JSON file that write_json may be replacing right now. On Windows, opening a file while another thread or
    process renames a new copy over it fails with PermissionError for a moment; the open is retried for up to 1 s."""
    for attempt in range(100):
        try:
            return json.loads(Path(path).read_text(encoding='utf-8'))
        except PermissionError:
            if attempt == 99:
                raise
            time.sleep(.01)


def run(args):
    p = subprocess.run([str(a) for a in args], capture_output=True, text=True, encoding='utf-8', errors='replace', stdin=subprocess.DEVNULL)   # never read the MCP stdio stream
    if p.returncode:
        raise RuntimeError(f'{Path(str(args[0])).name} failed: {p.stderr[-4000:]}')
    return p.stdout


def probe(path):
    return json.loads(run(['ffprobe', '-v', 'error', '-count_frames', '-show_streams', '-show_format', '-of', 'json', path]))


# ffmpeg 7.1+ tags the stream from the filtered frames' properties, so the output -color_primaries/-color_trc options
# are ignored and untagged PNGs left both "unknown" (only colorspace and range were negotiated). setparams tags the
# frames themselves; it changes no pixels, only the SPS colour description (primaries/transfer 2 -> 1).
COLOR_FILTER = ['-vf', 'scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,'
                       'setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709']
COLOR_TAGS = ['-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709']
# libx264 is the default and the fallback. Every other encoder is constant quality with no bitrate cap: NVENC VBR -cq,
# Quick Sync ICQ (-global_quality), AMF constant QP, VideoToolbox -q:v, SVT-AV1 -crf. hvc1 is the HEVC sample entry
# QuickTime expects. Each encoder is test-encoded at the canvas size before a render uses it (encoder_problem), so one
# this machine lacks falls back to libx264. Tested on Windows with an NVIDIA RTX 3060 and Intel Quick Sync: libx264,
# h264/hevc_nvenc, h264/hevc_qsv and libsvtav1. The AMF, VideoToolbox, av1_nvenc and av1_qsv settings are untested.
ENCODERS = {
    'libx264': ['-c:v', 'libx264', '-crf', '18', '-preset', 'medium'],
    'h264_nvenc': ['-c:v', 'h264_nvenc', '-preset', 'p5', '-tune', 'hq', '-rc', 'vbr', '-cq', '19', '-b:v', '0'],
    'hevc_nvenc': ['-c:v', 'hevc_nvenc', '-preset', 'p5', '-tune', 'hq', '-rc', 'vbr', '-cq', '21', '-b:v', '0', '-tag:v', 'hvc1'],
    'av1_nvenc': ['-c:v', 'av1_nvenc', '-preset', 'p5', '-tune', 'hq', '-rc', 'vbr', '-cq', '28', '-b:v', '0'],
    'h264_qsv': ['-c:v', 'h264_qsv', '-preset', 'slower', '-global_quality', '21'],
    'hevc_qsv': ['-c:v', 'hevc_qsv', '-preset', 'slower', '-global_quality', '23', '-tag:v', 'hvc1'],
    'av1_qsv': ['-c:v', 'av1_qsv', '-preset', 'slower', '-global_quality', '28'],
    'h264_amf': ['-c:v', 'h264_amf', '-quality', 'quality', '-rc', 'cqp', '-qp_i', '19', '-qp_p', '21', '-qp_b', '23'],
    'hevc_amf': ['-c:v', 'hevc_amf', '-quality', 'quality', '-rc', 'cqp', '-qp_i', '21', '-qp_p', '23', '-qp_b', '25', '-tag:v', 'hvc1'],
    'h264_videotoolbox': ['-c:v', 'h264_videotoolbox', '-q:v', '65', '-allow_sw', '0'],
    'hevc_videotoolbox': ['-c:v', 'hevc_videotoolbox', '-q:v', '60', '-allow_sw', '0', '-tag:v', 'hvc1'],
    'libsvtav1': ['-c:v', 'libsvtav1', '-crf', '30', '-preset', '8'],
}
HARDWARE_ENCODERS = tuple(name for name in ENCODERS if name != 'libx264')   # every non-default encoder (libsvtav1 runs on the CPU)
AUTO_ENCODERS = ('h264_nvenc', 'h264_qsv', 'h264_amf', 'h264_videotoolbox')   # 'auto': the first H.264 hardware encoder that works
UNTESTED_ENCODERS = ('av1_nvenc', 'av1_qsv', 'h264_amf', 'hevc_amf', 'h264_videotoolbox', 'hevc_videotoolbox')


def video_args(encoder: str = 'libx264') -> list:
    return [*COLOR_FILTER, *ENCODERS[encoder], *COLOR_TAGS]


# Delivery masters: an intra-frame .mov written beside the H.264 review copy (video.mp4), from the same frames in the
# same FFmpeg run, with 24-bit PCM sound. Browsers cannot play these codecs, so video.mp4 stays the file Studio and the
# QA checks read. No 4444 profile: the engine draws opaque frames, so there is no alpha to carry. A master whose FFmpeg
# encoder is missing is refused; it never falls back to another format.
MASTERS = {
    'prores_hq': ('prores_ks', 'yuv422p10le', ['-profile:v', 'hq', '-vendor', 'apl0']),
    'prores_422': ('prores_ks', 'yuv422p10le', ['-profile:v', 'standard', '-vendor', 'apl0']),
    'dnxhr_hq': ('dnxhd', 'yuv422p', ['-profile:v', 'dnxhr_hq']),
    'dnxhr_hqx': ('dnxhd', 'yuv422p10le', ['-profile:v', 'dnxhr_hqx']),
}
MASTER_FILE = 'master.mov'


def master_args(master: str) -> list:
    codec, pix, extra = MASTERS[master]
    return ['-vf', f'scale=out_color_matrix=bt709:out_range=tv,format={pix},'
                   'setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709',
            '-c:v', codec, *extra, *COLOR_TAGS]


@lru_cache(maxsize=None)
def _ffmpeg_encoders() -> frozenset:
    try:
        text = run(['ffmpeg', '-hide_banner', '-encoders'])
    except (OSError, RuntimeError):
        return frozenset()
    return frozenset(line.split()[1] for line in text.splitlines() if len(line.split()) > 1 and line.startswith(' '))


def master_canvas_problem(master: str | None, canvas: dict) -> str | None:
    """FFmpeg's DNxHR encoder refuses frames smaller than 256x120."""
    if master and master.startswith('dnxhr') and (canvas['w'] < 256 or canvas['h'] < 120):
        return f'master {master} needs a canvas of at least 256x120 (this one is {canvas["w"]}x{canvas["h"]}); use a ProRes master'
    return None


def master_problem(master: str) -> str | None:
    codec = MASTERS[master][0]
    return None if codec in _ffmpeg_encoders() else f'this FFmpeg has no {codec} encoder, which master {master} needs'


VIDEO_ENCODE = video_args('libx264')


def _master_paths(movie: Path, soundtrack) -> tuple[Path, Path]:
    """(master file, file FFmpeg writes first): with a copied soundtrack the picture is encoded alone, then muxed."""
    master = movie.with_name(MASTER_FILE)
    return master, (master.with_name('master.picture.mov') if soundtrack else master)


def _encode_args(source: list, canvas: dict, picture: Path, mixed: Path | None, encoder: str,
                 master: str | None = None, master_picture: Path | None = None) -> list:
    args = ['ffmpeg', '-v', 'error', *source]
    if mixed:
        args += ['-i', mixed]
    args += ['-map', '0:v:0']
    if mixed:
        args += ['-map', '1:a:0', '-c:a', 'aac', '-b:a', '256k']
    args += ['-frames:v', str(canvas['frames']), *video_args(encoder), '-movflags', '+faststart', picture]
    if master:   # a second output of the same run: the same frames, its own filter and codec
        args += ['-map', '0:v:0']
        if mixed:
            args += ['-map', '1:a:0', '-c:a', 'pcm_s24le', '-ar', '48000']
        args += ['-frames:v', str(canvas['frames']), *master_args(master), master_picture]
    return args


def _mux_soundtrack(picture: Path, soundtrack: Path, movie: Path):
    run(['ffmpeg', '-v', 'error', '-i', picture, '-i', soundtrack, '-map', '0:v:0', '-map', '1:a:0', '-c', 'copy',
         '-movflags', '+faststart', movie])
    picture.unlink()


def _mux_master(picture: Path, soundtrack: Path, master: Path):
    """The copied soundtrack goes into the master decoded to 24-bit PCM, whatever its own codec."""
    run(['ffmpeg', '-v', 'error', '-i', picture, '-i', soundtrack, '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'copy',
         '-c:a', 'pcm_s24le', master])
    picture.unlink()


def encode(frames: Path, canvas: dict, movie: Path, soundtrack: Path | None = None, mixed: Path | None = None,
           encoder: str = 'libx264', master: str | None = None):
    """Encode the rendered PNGs to exactly canvas['frames'] frames, with a copied soundtrack or a mixed WAV.
    `-frames:v` ends the whole output at the last picture, which drops the AAC packets that run a few ms past it
    (encoder padding, e.g. 1526 -> 1525 packets), so a copied soundtrack is muxed afterwards by stream copy of both
    streams with nothing limiting either; audio validation already bounds how far it may run past the picture."""
    picture = movie.with_name(movie.stem + '.picture.mp4') if soundtrack else movie
    master_file, master_picture = _master_paths(movie, soundtrack)
    run(_encode_args(['-framerate', str(canvas['fps']), '-start_number', '0', '-i', frames / '%05d.png'],
                     canvas, picture, mixed, encoder, master, master_picture))
    if soundtrack:
        _mux_soundtrack(picture, soundtrack, movie)
        if master:
            _mux_master(master_picture, soundtrack, master_file)


STDERR_TAIL = 64 * 1024   # bytes of FFmpeg's error output kept for the error message


class FrameStream:
    """Encode PNG frames piped straight into FFmpeg (image2pipe), so no frame is written to disk. Same arguments and
    soundtrack handling as encode(); frames must arrive in order. Every failure path, and abort(), ends FFmpeg, closes
    its pipes and deletes the partial output; abort() after a successful close() does nothing."""

    def __init__(self, canvas: dict, movie: Path, soundtrack: Path | None = None, mixed: Path | None = None,
                 encoder: str = 'libx264', master: str | None = None):
        self.movie, self.soundtrack, self.master = movie, soundtrack, master
        self.picture = movie.with_name(movie.stem + '.picture.mp4') if soundtrack else movie
        self.master_file, self.master_picture = _master_paths(movie, soundtrack)
        self.closed = self.ended = False
        args = _encode_args(['-f', 'image2pipe', '-framerate', str(canvas['fps']), '-c:v', 'png', '-i', '-'],
                            canvas, self.picture, mixed, encoder, master, self.master_picture)
        self.process = subprocess.Popen([str(a) for a in args], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.PIPE)
        self.tail = bytearray()
        self.reader = threading.Thread(target=self._read_errors, daemon=True)
        self.reader.start()

    def _read_errors(self):
        try:
            for chunk in iter(lambda: self.process.stderr.read1(65536), b''):
                self.tail += chunk
                del self.tail[:-STDERR_TAIL]
        except (OSError, ValueError):   # the pipe was closed by abort()
            pass

    def _failure(self):
        self.process.wait(); self.reader.join(5)
        text = bytes(self.tail).decode('utf-8', 'replace')
        return RuntimeError(f'ffmpeg failed: {text[-4000:] or "exit code " + str(self.process.returncode)}')

    def write(self, png: bytes):
        try:
            self.process.stdin.write(png)
        except (OSError, ValueError) as e:   # BrokenPipeError: FFmpeg stopped reading; ValueError: abort() closed it
            raise self._failure() from e

    def close(self):
        try:
            try:
                self.process.stdin.close()
            except OSError:
                pass
            if self.process.wait():
                raise self._failure()
            self.reader.join(5)
            if self.soundtrack:
                _mux_soundtrack(self.picture, self.soundtrack, self.movie)
                if self.master:
                    _mux_master(self.master_picture, self.soundtrack, self.master_file)
        except BaseException:
            self.abort()
            raise
        self._end()
        self.closed = True

    def _end(self):
        if self.ended:
            return
        self.ended = True
        if self.process.poll() is None:
            stop_process(self.process)
        self.process.wait()
        for handle in (self.process.stdin, self.process.stderr):
            try:
                handle.close()
            except (OSError, ValueError):
                pass
        self.reader.join(5)

    def abort(self):
        """Stop FFmpeg and delete the partial video. Safe to call more than once, and from another thread while a
        write is blocked (the write then fails)."""
        if self.closed:
            return
        self._end()
        partials = [self.picture, *([self.movie] if self.soundtrack else []),
                    *([self.master_picture, self.master_file] if self.master else [])]
        for partial in partials:
            remove_file(partial)


def stop_process(process):
    """Kill a child process. On Windows its own children too: an ffmpeg.exe installed by a package manager can be a
    shim (Chocolatey, Scoop) that runs the real FFmpeg as its child, and killing the shim alone leaves that one
    running with the output file open."""
    if os.name == 'nt':
        subprocess.run(['taskkill', '/F', '/T', '/PID', str(process.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       stdin=subprocess.DEVNULL)
    if process.poll() is None:
        process.kill()


def remove_file(path, wait=5.0):
    """Delete a file if it exists. On Windows a file can stay in use for a moment after the process that wrote it was
    stopped (a shim's child, a virus scanner reading the new file): retry for up to `wait` seconds."""
    deadline = time.monotonic() + wait
    while True:
        try:
            Path(path).unlink(missing_ok=True); return
        except PermissionError:
            if os.name != 'nt' or time.monotonic() >= deadline:
                raise
            time.sleep(.1)


def encoder_problem(name: str, width: int = 256, height: int = 144) -> str | None:
    """None when this FFmpeg and machine can encode `name` at this frame size, otherwise why not. A short test encode
    at the real size, run for each render rather than remembered: hardware encoders have size limits (NVENC refuses
    frames under about 145 px wide) as well as driver, device and session limits that change while a program runs."""
    try:
        run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'color=c=gray:s={width}x{height}:r=30', '-frames:v', '3',
             *video_args(name), '-f', 'null', '-'])
        return None
    except (RuntimeError, OSError) as e:
        lines = [line for line in str(e).splitlines() if line.strip()]
        return (lines[-1] if lines else type(e).__name__)[:300]


def choose_encoder(requested: str, width: int = 256, height: int = 144) -> tuple[str, str | None]:
    """(encoder to use, note). 'auto' takes the first H.264 hardware encoder that works (NVENC, Quick Sync, AMF,
    VideoToolbox); an unavailable encoder falls back to libx264 with the reason in the note."""
    if requested == 'libx264':
        return 'libx264', None
    candidates = list(AUTO_ENCODERS) if requested == 'auto' else [requested]
    reasons = []
    for name in candidates:
        problem = encoder_problem(name, width, height)
        if problem is None:
            return name, None
        reasons.append(f'{name}: {problem}')
    lead = 'No hardware encoder available' if requested == 'auto' else f'{requested} is not available'
    return 'libx264', lead + ' (' + '; '.join(reasons) + '); encoded with libx264'


def _flag(value, name):
    if value is None:
        return False
    if not isinstance(value, bool):
        raise ContractError(f'{name} must be true or false')
    return value


def _environment_flag(variable):
    value = os.environ[variable].strip().lower()
    if value in ('1', 'true', 'yes', 'on'):
        return True
    if value in ('0', 'false', 'no', 'off'):
        return False
    raise ContractError(f'{variable} must be 1, true, yes or on, or 0, false, no or off (it is {os.environ[variable]!r})')


def environment_options(options: dict) -> dict:
    """Fill the render options a user left out from OPENKATANA_RENDER_WORKERS, OPENKATANA_RENDER_STREAM,
    OPENKATANA_RENDER_GPU and OPENKATANA_ENCODER. Only the user-facing entry points (the CLI and render jobs) call this,
    so code that calls render() and reads the PNG frames afterwards is never switched to streaming by the environment."""
    filled = dict(options)
    for name, variable in (('workers', 'OPENKATANA_RENDER_WORKERS'), ('encoder', 'OPENKATANA_ENCODER')):
        if filled.get(name) is None and os.environ.get(variable, '').strip():
            filled[name] = os.environ[variable].strip()
    for name, variable in (('stream', 'OPENKATANA_RENDER_STREAM'), ('gpu', 'OPENKATANA_RENDER_GPU')):
        if filled.get(name) is None and os.environ.get(variable, '').strip():
            filled[name] = _environment_flag(variable)
    return filled


def render_options(workers=None, stream=None, gpu=None, encoder=None, master=None) -> dict:
    """Validate render options and fill the defaults (1 worker, PNG frames on disk, no GPU, libx264, no master).
    workers stays 'auto' here; render_settings decides the count. Jobs record this form. A master this FFmpeg cannot
    encode is refused here, before anything renders."""
    if workers is None:
        workers = 1
    if workers != 'auto':
        if isinstance(workers, str) and workers.isdigit():
            workers = int(workers)
        if isinstance(workers, bool) or not isinstance(workers, int) or not 1 <= workers <= 32:
            raise ContractError("workers must be a whole number from 1 to 32, or 'auto'")
    if encoder is None:
        encoder = 'libx264'
    if encoder not in ('libx264', 'auto', *HARDWARE_ENCODERS):
        raise ContractError(f"encoder must be one of libx264, auto, {', '.join(HARDWARE_ENCODERS)}")
    if master is not None:
        if master not in MASTERS:
            raise ContractError(f"master must be one of {', '.join(MASTERS)}")
        problem = master_problem(master)
        if problem:
            raise ContractError(problem + '; render without master, or use an FFmpeg build that has it')
    options = {'workers': workers, 'stream': _flag(stream, 'stream'), 'gpu': _flag(gpu, 'gpu'), 'encoder': encoder}
    if master is not None:   # recorded only when asked for, so jobs without one read as before
        options['master'] = master
    return options


def render_settings(workers=None, stream=None, gpu=None, encoder=None, hooks=False, master=None) -> dict:
    """Validate render options and decide the worker count. Omitted options take the defaults."""
    settings = render_options(workers, stream, gpu, encoder, master)
    if settings['workers'] == 'auto':
        # A hook may keep state between frames, so 'auto' does not split a timeline with hooks.
        settings['workers'] = 1 if hooks else min(4, max(1, (os.cpu_count() or 2) // 2))
    return settings


def browser_args(gpu: bool = False) -> list:
    """Chromium flags. The default keeps the GPU off, so frames are the same on every machine; with gpu the browser
    may rasterize on the graphics card, which changes antialiasing slightly between GPUs and drivers."""
    if not gpu:
        return ['--disable-gpu']
    args = ['--enable-gpu-rasterization', '--ignore-gpu-blocklist']
    if os.name == 'nt':
        args.append('--use-angle=d3d11')
    return args


def audio_packets(path) -> dict:
    """Packet count, summed duration and md5 of the first audio stream's packets, read without decoding."""
    packets = json.loads(run(['ffprobe', '-v', 'error', '-select_streams', 'a:0', '-show_entries', 'packet=duration_time',
                              '-of', 'json', path])).get('packets', [])
    md5 = run(['ffmpeg', '-v', 'error', '-i', path, '-map', '0:a:0', '-c', 'copy', '-f', 'md5', '-']).strip()
    return {'packets': len(packets), 'seconds': round(sum(float(p.get('duration_time', 0)) for p in packets), 6), 'md5': md5}


def soundtrack_check(source, movie):
    """Compare a copied soundtrack with its source packet for packet: (unchanged, details, problem or None)."""
    src, out = audio_packets(source), audio_packets(movie)
    details = {'source': src, 'output': out}
    if src['md5'] == out['md5']:
        return True, details, None
    lost, ms = src['packets'] - out['packets'], (src['seconds'] - out['seconds']) * 1000
    if lost > 0:
        problem = f'copied soundtrack lost {lost} of {src["packets"]} packets / {ms:.1f} ms'
    elif lost < 0:
        problem = f'copied soundtrack gained {-lost} packets / {-ms:.1f} ms over the {src["packets"]} in the source'
    else:
        problem = f'copied soundtrack changed: same {src["packets"]} packets, different bytes'
    return False, details, problem


def playwright():
    """The render runtime (Playwright drives the local browser); a clear error when it is not installed."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise RuntimeError('The render runtime (Playwright) is not installed in this environment; install OpenKatana with its '
                           'render dependencies and check `openkatana doctor`') from e
    return sync_playwright


ENGINE_GLOBALS = ('OpenKatana', 'OpenKatanaText', 'OpenKatanaFaces', 'OpenKatanaLetterforms', 'OpenKatanaGraffiti', 'OpenKatanaEffects',
                  'OpenKatanaTransitions', 'OpenKatanaStudio', 'OpenKatanaLocal', 'OpenKatanaStickers', 'OpenKatanaDecor', 'OpenKatanaHooks')


def open_engine(page, port, attempts=2):
    """Load the render page and make sure every engine script ran. A transient failure to serve one of the scripts
    (seen once under heavy load) would otherwise surface later as an unrelated ReferenceError; the page is reloaded once,
    then the error names what did not load."""
    problems = []
    page.on('requestfailed', lambda r: problems.append(f'{r.url}: {r.failure}') if '/app/' in r.url else None)
    page.on('response', lambda r: problems.append(f'{r.url}: HTTP {r.status}') if r.status >= 400 and '/app/' in r.url else None)
    page.on('pageerror', lambda e: problems.append(f'script error: {e}'))
    check = '() => ' + json.dumps(list(ENGINE_GLOBALS)) + '.filter(name => typeof window[name] === "undefined")'
    for attempt in range(attempts):
        problems.clear()
        page.goto(f'http://127.0.0.1:{port}/app/render.html')
        missing = page.evaluate(check)
        if not missing:
            return
    raise RuntimeError(f'The render page did not load its engine ({", ".join(missing)} undefined): ' + ('; '.join(problems[-6:]) or 'no failed request recorded'))


def chrome_path():
    options = [os.environ.get('OPENKATANA_CHROME'), shutil.which('google-chrome'), shutil.which('chromium'),
               shutil.which('google-chrome-stable'), shutil.which('chromium-browser'), shutil.which('msedge'),
               r'C:\Program Files\Google\Chrome\Application\chrome.exe',
               r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
               '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
               '/Applications/Chromium.app/Contents/MacOS/Chromium',
               '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge']
    for name in options:
        if name and Path(name).is_file():
            return name
    # A separate thread also works when the caller already has a Playwright event
    # loop. Querying executable_path does not install or launch a browser.
    from concurrent.futures import ThreadPoolExecutor
    def bundled():
        with playwright()() as runtime:
            return runtime.chromium.executable_path
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            name = pool.submit(bundled).result(timeout=15)
        if Path(name).is_file():
            return name
    except (ImportError, OSError, RuntimeError, TimeoutError):
        pass
    raise RuntimeError('Chrome not found. Install Chrome/Chromium, run python -m playwright install chromium '
                       'in the OpenKatana environment, or set OPENKATANA_CHROME to an installed browser executable.')


def guard_page(page, port):
    """Only the loopback project server is reachable from the render page (project hooks included); every other
    request is aborted and recorded."""
    blocked = []
    allowed = f'http://127.0.0.1:{port}/'
    def route(r):
        url = r.request.url
        if url.startswith(allowed) or url.startswith('data:') or url.startswith('blob:') or url == 'about:blank':
            r.continue_()
        else:
            blocked.append(url[:200]); r.abort()
    page.route('**/*', route)
    page.on('popup', lambda p: (blocked.append('popup: ' + p.url[:200]), p.close()))
    return blocked


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, project, **kwargs):
        self.project = project
        super().__init__(*args, **kwargs)

    def translate_path(self, path):
        path = unquote(urlsplit(path).path)
        if path.startswith('/app/'):
            base, relative = Path(__file__).parent / 'web', path[5:]
        elif path.startswith('/project/'):
            base, relative = self.project, path[9:]
        else:
            return str(self.project / '__not_found__')
        target = (base / relative).resolve()
        if not target.is_relative_to(base.resolve()):
            return str(self.project / '__not_found__')
        return str(target)

    def end_headers(self):
        self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self' data:; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; connect-src 'self'")
        super().end_headers()

    def log_message(self, *args):
        pass


GPU_RENDERER = ("() => { const g = document.createElement('canvas').getContext('webgl'); "
                "const d = g && g.getExtension('WEBGL_debug_renderer_info'); "
                "return d ? String(g.getParameter(d.UNMASKED_RENDERER_WEBGL)) : null; }")


class _Cancelled(Exception):
    """Another render worker failed; this one stops."""


STALL_SECONDS = 120   # a frame write blocked this long means FFmpeg stopped reading


class _OrderedFrames:
    """Hand-off from render workers to the output, in frame order. Each worker renders every n-th frame and hashes it;
    one writer thread writes the frames (PNG file or FFmpeg pipe) in order and outside the lock, so fail() never waits
    for a write. A worker waits rather than run more than `window` frames ahead of the writer, which bounds the frames
    held in memory."""

    def __init__(self, total, window, write, progress):
        self.total, self.window, self.write, self.progress = total, window, write, progress
        self.cond = threading.Condition()
        self.next, self.pending, self.hashes, self.trace = 0, {}, {}, {}
        self.failed, self.error, self.writing_since = False, None, None
        self.writer = threading.Thread(target=self._write_all, name='openkatana-render-writer', daemon=True)
        self.writer.start()

    def turn(self, frame):
        with self.cond:
            while frame >= self.next + self.window and not self.failed:
                self.cond.wait(.5)
            if self.failed:
                raise _Cancelled()

    def put(self, frame, png, row, sha256):
        with self.cond:
            if self.failed:
                raise _Cancelled()
            self.pending[frame] = (png, row, sha256)
            self.cond.notify_all()

    def _write_all(self):
        try:
            for frame in range(self.total):
                with self.cond:
                    while frame not in self.pending and not self.failed:
                        self.cond.wait(.5)
                    if self.failed:
                        return
                    png, row, sha256 = self.pending.pop(frame)
                    self.writing_since = time.monotonic()
                self.write(frame, png)
                self.progress(frame + 1)
                with self.cond:
                    self.hashes[f'{frame:05d}.png'] = sha256   # = digest() of the file
                    self.trace[frame] = row
                    self.next, self.writing_since = frame + 1, None
                    self.cond.notify_all()
        except BaseException as e:   # FFmpeg ended, the disk is full, ...
            with self.cond:
                self.error, self.failed = e, True
                self.cond.notify_all()

    def stalled(self):
        since = self.writing_since
        return since is not None and time.monotonic() - since > STALL_SECONDS

    def fail(self):
        with self.cond:
            self.failed = True
            self.cond.notify_all()


def _evaluate(page, script, arg, what):
    try:
        return page.evaluate(script, arg)
    except Exception as e:   # surface the renderer's own message, not the automation wrapper
        message = str(e).split('\n')[0].replace('Page.evaluate: ', '').replace('Error: Error: ', 'Error: ')
        raise RuntimeError(f'{what}: {message}') from e


def _render_worker(port, edit, picks, gpu, executable, frames):
    """One browser renders `picks` in order. Returns (blocked requests, hook assets, WebGL renderer or None)."""
    with playwright()() as p:
        browser = p.chromium.launch(executable_path=executable, headless=True, args=browser_args(gpu))
        try:
            page = browser.new_page()
            blocked = guard_page(page, port)
            open_engine(page, port)
            _evaluate(page, '(edit) => OpenKatana.boot(edit)', edit, 'Render setup failed')
            renderer = page.evaluate(GPU_RENDERER) if gpu else None
            for frame in picks:
                frames.turn(frame)
                result = _evaluate(page, '(f) => OpenKatana.render(f)', frame, f'Render failed at frame {frame}')
                row = {'frame': frame, **result['sample'], **({'transition': result['transition']} if result.get('transition') else {}),
                       **({'face': result['face']} if result.get('face') else {}), **({'text': result['text']} if result.get('text') else {}),
                       **({'pins': result['pins']} if result.get('pins') else {})}
                png = base64.b64decode(result['png'])
                frames.put(frame, png, row, hashlib.sha256(png).hexdigest())
            blocked += page.evaluate('() => OpenKatanaHooks.violations()')
            hook_assets = page.evaluate('() => OpenKatanaHooks.assets()') if edit.get('hooks') else []
        finally:
            browser.close()
    return blocked, hook_assets, renderer


def _join(threads, seconds):
    """Wait up to `seconds` in all for threads that are stopping. The workers are daemon threads, so one still inside a
    long browser call cannot keep the program from exiting."""
    deadline = time.monotonic() + seconds
    for t in threads:
        t.join(max(0.0, deadline - time.monotonic()))


def _render_frames(port, edit, workers, gpu, frames, on_fail=None):
    """Run the workers; frame k goes to worker k mod n. Every frame is a function of its index alone (time effects
    re-render the frames they need), so the split changes no pixel. on_fail runs as soon as the render fails, before
    any waiting: it ends FFmpeg, so a write blocked on a full pipe returns."""
    executable = chrome_path()
    total = edit['canvas']['frames']
    outcomes, errors = [None] * workers, []

    def run_worker(k):
        try:
            outcomes[k] = _render_worker(port, edit, range(k, total, workers), gpu, executable, frames)
        except _Cancelled:
            pass
        except BaseException as e:
            errors.append(e)
            frames.fail()

    threads = []
    try:
        for k in range(workers):
            t = threading.Thread(target=run_worker, args=(k,), name=f'openkatana-render-{k}', daemon=True)
            t.start()
            threads.append(t)
        while not frames.failed and (frames.writer.is_alive() or any(t.is_alive() for t in threads)):
            if frames.stalled():
                raise RuntimeError(f'ffmpeg stopped accepting frames: one write waited more than {STALL_SECONDS} s')
            busy = next((t for t in threads if t.is_alive()), frames.writer)
            busy.join(.25)
    except BaseException:   # a thread that would not start, a stalled encoder, Ctrl-C
        frames.fail()
        if on_fail:
            on_fail()
        _join(threads + [frames.writer], 15)
        raise
    if frames.failed:
        if on_fail:
            on_fail()
        _join(threads + [frames.writer], 15)
        raise errors[0] if errors else frames.error or RuntimeError('Render stopped')
    blocked, hook_assets, renderer = [], [], None
    for worker_blocked, worker_assets, worker_renderer in outcomes:
        blocked += worker_blocked
        hook_assets += [a for a in worker_assets if a not in hook_assets]
        renderer = renderer or worker_renderer
    return blocked, hook_assets, renderer


def _encode_frames(frames, canvas, movie, soundtrack, mixed, encoder, master=None):
    """Encode the PNG frames; if a hardware encoder fails during the real encode, encode them again with libx264.
    Returns (encoder used, note or None)."""
    extra = {'master': master} if master else {}
    try:
        encode(frames, canvas, movie, soundtrack=soundtrack, mixed=mixed, encoder=encoder, **extra)
        return encoder, None
    except RuntimeError as e:
        if encoder == 'libx264':
            raise
        lines = [line for line in str(e).splitlines() if line.strip()]
        reason = (lines[-1] if lines else 'encode failed')[:300]
    for partial in (movie, movie.with_name(movie.stem + '.picture.mp4'), *_master_paths(movie, True)):
        partial.unlink(missing_ok=True)
    encode(frames, canvas, movie, soundtrack=soundtrack, mixed=mixed, encoder='libx264', **extra)
    return 'libx264', f'{encoder} passed the test encode but failed on the frames ({reason}); encoded with libx264'


def render(timeline: Path, output_dir: Path, workers=None, stream=None, gpu=None, encoder=None, root=None,
           master=None) -> dict:
    """Render to a new directory. Never replace an earlier result.

    workers: browsers rendering at once (1..32 or 'auto'); the frames are identical for any count.
    stream: pipe PNG frames straight into FFmpeg instead of keeping them in output_dir/frames.
    gpu: let the browser use the graphics card (frames may differ slightly between machines).
    encoder: 'libx264' (default), 'auto' or a hardware encoder; an unavailable one falls back to libx264, and one that
    fails on the real frames is replaced by libx264 when the frames are on disk (a streamed render fails instead).
    Omitted options take those defaults; the CLI and render jobs first apply the environment (environment_options).
    root: the project folder media paths are relative to (default: the timeline's folder).
    master: also write master.mov (prores_hq, prores_422, dnxhr_hq or dnxhr_hqx) from the same frames in the same
    encode, with 24-bit PCM sound; the receipt's master entry describes it. video.mp4 stays the review copy."""
    playwright()

    root = Path(root).resolve() if root is not None else timeline.resolve().parent
    edit = validate(json.loads(timeline.read_text(encoding='utf-8')), root)
    from .precomp import attach as attach_comps
    edit, comps = attach_comps(edit, root)   # nested timelines play as clips of their rendered frames
    c = edit['canvas']
    settings = render_settings(workers, stream, gpu, encoder, hooks=bool(edit.get('hooks')), master=master)
    settings['workers'] = min(settings['workers'], c['frames'])
    settings.setdefault('master', None)
    if master_canvas_problem(settings['master'], c):
        raise ContractError(master_canvas_problem(settings['master'], c))
    used_encoder, encoder_note = choose_encoder(settings['encoder'], c['w'], c['h'])
    output_dir.mkdir(parents=True, exist_ok=False)
    frames = output_dir / 'frames'
    if not settings['stream']:
        frames.mkdir()
    inputs = {str(timeline.name): digest(timeline)}
    for clip in edit['clips'].values():
        if 'faces' in clip: inputs[clip['faces']]=digest(local_path(root,clip['faces']))
        for path in (clip.get('tracks') or {}).values(): inputs[path]=digest(local_path(root,path))
        for i in range(clip['n']):
            rel = str(Path(clip['frames_dir']) / (clip.get('pattern', '%05d.png') % i))
            inputs[rel] = digest(local_path(root, rel))
        if 'mask_dir' in clip:
            for i in range(clip['n']):
                rel=str(Path(clip['mask_dir'])/f'{i:05d}.png')
                inputs[rel]=digest(local_path(root,rel))
    for f in edit.get('fonts', []):
        inputs[f['url']] = digest(local_path(root, f['url']))
    for p in (edit.get('assets') or {}).get('stickers', []):
        inputs[p] = digest(local_path(root, p))
    if edit.get('hooks'):
        inputs[edit['hooks']['src']] = digest(local_path(root, edit['hooks']['src']))
    from .fx_color import lut_paths
    for lut in lut_paths(edit):
        inputs[lut] = digest(local_path(root, lut))
    from .shaders import files as shader_files
    for f in shader_files(edit, root):
        inputs[f] = digest(local_path(root, f))
    for src, folder in comps.items():   # a comp's timeline file and everything its own render read
        inputs[src] = digest(local_path(root, src))
        for rel, sha in json.loads((folder / 'render' / 'input-manifest.json').read_text(encoding='utf-8')).items():
            if rel != 'timeline.json':
                inputs.setdefault(rel, sha)
    from .audio import source_paths, mix, expanded
    for src in source_paths(expanded(edit.get('audio'), root)):
        inputs[src] = digest(local_path(root,src))
    write_json(output_dir / 'input-manifest.json', inputs)
    package = Path(__file__).parent
    implementation = {str(p.relative_to(package)): digest(p) for p in package.rglob('*') if p.suffix in ('.py', '.js', '.html')}
    write_json(output_dir / 'implementation-manifest.json', implementation)
    movie = output_dir / 'video.mp4'
    # The audio does not depend on the pictures; it is ready before the frames, so a streamed encode can take it.
    audio_mix=None
    if edit.get('audio',{}).get('mode')=='mix':
        audio_mix=mix(edit['audio'],root,output_dir/'audio.wav',c['frames']/c['fps'])
        write_json(output_dir/'audio-mix.json',audio_mix)
    soundtrack = local_path(root, edit['audio']['src']) if edit.get('audio',{}).get('mode')=='copy' else None
    mixed = output_dir/'audio.wav' if audio_mix else None
    pipe = ordered = None
    try:
        # From here on, any failure ends FFmpeg and deletes its partial output (FrameStream.abort).
        pipe = FrameStream(c, movie, soundtrack, mixed, used_encoder, settings['master']) if settings['stream'] else None
        write = (lambda f, data: pipe.write(data)) if pipe else (lambda f, data: (frames / f'{f:05d}.png').write_bytes(data))
        reported = [0.0]
        def progress(done):   # read by jobs.status; frames on disk are not a count when streaming
            if done == c['frames'] or time.monotonic() - reported[0] >= .5:
                reported[0] = time.monotonic()
                write_json(output_dir / 'progress.json', {'rendered_frames': done, 'frames': c['frames']})
        ordered = _OrderedFrames(c['frames'], max(2, 2 * settings['workers']), write, progress)
        server = LocalHTTPServer(('127.0.0.1', 0), partial(Handler, project=root))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            from .audio_react import attach   # audio-reactive values, on the page's copy only
            blocked, hook_assets, renderer = _render_frames(server.server_port, attach(edit, root), settings['workers'], settings['gpu'],
                                                            ordered, on_fail=pipe.abort if pipe else None)
        finally:
            server.shutdown(); server.server_close(); thread.join()
        trace = [ordered.trace[f] for f in range(c['frames'])]
        write_json(output_dir / 'frame-trace.json', trace)
        if hook_assets:   # images a hook's prepare() requested: known only after rendering, so the manifest is completed here
            inputs.update({p: digest(local_path(root, p)) for p in hook_assets})
            write_json(output_dir / 'input-manifest.json', inputs)
        if pipe:
            try:
                pipe.close()
            except RuntimeError as e:
                if used_encoder == 'libx264':
                    raise
                raise RuntimeError(f'{e}\n{used_encoder} passed the test encode but failed on the streamed frames, which '
                                   'were not kept; render again with encoder libx264, or without stream') from e
        else:
            used_encoder, late_note = _encode_frames(frames, c, movie, soundtrack, mixed, used_encoder, settings['master'])
            encoder_note = late_note or encoder_note
    except BaseException:
        if ordered:
            ordered.fail()
        if pipe:
            pipe.abort()
        raise
    info = probe(movie)
    video = next(s for s in info['streams'] if s['codec_type'] == 'video')
    count = int(video['nb_read_frames'])
    from fractions import Fraction
    failures = []
    if count != c['frames']:
        failures.append(f'video has {count} frames, the timeline needs {c["frames"]}')
    if (video['width'], video['height']) != (c['w'], c['h']):
        failures.append(f'video is {video["width"]}x{video["height"]}, the canvas is {c["w"]}x{c["h"]}')
    if abs(float(Fraction(video['r_frame_rate'])) - c['fps']) >= 1e-6:
        failures.append(f'video runs at {video["r_frame_rate"]} fps, the canvas is {c["fps"]}')
    audio_check = audio_copy = None
    if soundtrack:
        audio_check, audio_copy, problem = soundtrack_check(soundtrack, movie)
        if problem: failures.append(problem)
    master_report = None
    if settings['master']:
        master_report, problems = _check_master(movie.with_name(MASTER_FILE), settings['master'], c, bool(soundtrack or mixed))
        failures += problems
    ok = not failures
    from .warnings import timeline_warnings
    from .qa import render_qa
    qa = render_qa(edit, movie, trace, bool(edit.get('audio')), mix=mixed)
    hooks = {**edit['hooks'], 'sha256': inputs[edit['hooks']['src']], 'blocked_requests': blocked,
             'assets': {p: inputs[p] for p in hook_assets}} if edit.get('hooks') else None
    render_warnings = []
    if encoder_note and settings['encoder'] != 'auto':
        render_warnings.append({'code': 'encoder_fallback', 'message': f'{settings["encoder"]} was requested. {encoder_note}', 'source': 'render'})
    if edit.get('hooks') and settings['workers'] > 1:
        render_warnings.append({'code': 'parallel_hooks', 'source': 'render', 'message':
            f'hooks ran in {settings["workers"]} separate browsers; a hook that keeps state from one frame to the next '
            'draws differently when frames are split, so render with workers=1 if this output looks wrong'})
    receipt = {'ok': ok, 'warnings': timeline_warnings(edit, root) + [{**w, 'source': 'render_qa'} for w in qa['warnings']] + render_warnings, 'qa': qa, 'hooks': hooks, 'frames': count, 'width': video['width'], 'height': video['height'],
               'fps': video['r_frame_rate'], 'sha256': digest(movie), 'audio_stream_unchanged': audio_check, 'audio_copy': audio_copy,
               'contract_failures': failures, 'audio_mix':audio_mix, 'visual_review': 'not_performed', 'hosted_parity': 'not_tested', 'probe': info,
               'render_settings': {'workers': settings['workers'], 'stream': settings['stream'], 'gpu': settings['gpu'],
                                   'gpu_renderer': renderer, 'encoder': used_encoder, 'encoder_requested': settings['encoder'],
                                   'encoder_note': encoder_note},
               'frame_hashes': dict(ordered.hashes)}
    if settings['master']:   # receipts without a master read as before
        receipt['render_settings']['master'] = settings['master']; receipt['master'] = master_report
    write_json(output_dir / 'receipt.json', receipt)
    if not ok:
        raise RuntimeError('Encoded result failed its contract: ' + '; '.join(failures) + ' (see receipt.json)')
    return receipt


def _check_master(path: Path, master: str, canvas: dict, sound: bool) -> tuple[dict, list]:
    """The master as a delivery check reads it, and what is wrong with it."""
    from fractions import Fraction
    info = probe(path)
    video = next(s for s in info['streams'] if s['codec_type'] == 'video')
    audio = next((s for s in info['streams'] if s['codec_type'] == 'audio'), None)
    codec, pix, _extra = MASTERS[master]
    report = {'file': MASTER_FILE, 'format': master, 'codec': video['codec_name'], 'profile': video.get('profile'),
              'pix_fmt': video.get('pix_fmt'), 'frames': int(video['nb_read_frames']), 'fps': video['r_frame_rate'],
              'colour': [video.get('color_primaries'), video.get('color_transfer'), video.get('color_space')],
              'audio': audio and {'codec': audio['codec_name'], 'sample_rate': int(audio['sample_rate']),
                                  'channels': audio['channels']},
              'sha256': digest(path), 'bytes': path.stat().st_size}
    problems = []
    if report['frames'] != canvas['frames']:
        problems.append(f'master has {report["frames"]} frames, the timeline needs {canvas["frames"]}')
    if (video['width'], video['height']) != (canvas['w'], canvas['h']) or abs(float(Fraction(video['r_frame_rate'])) - canvas['fps']) >= 1e-6:
        problems.append('master size or frame rate differs from the canvas')
    if report['pix_fmt'] != pix or report['colour'] != ['bt709', 'bt709', 'bt709']:
        problems.append(f'master is {report["pix_fmt"]} {report["colour"]}, expected {pix} BT.709')
    if sound and not (audio and audio['codec_name'] == 'pcm_s24le'):
        problems.append('master has no 24-bit PCM sound')
    return report, problems


def prepare(source: Path, target: Path) -> dict:
    """Make lossless source frames; reject VFR rather than silently retime."""
    info = probe(source)
    video = next(s for s in info['streams'] if s['codec_type'] == 'video')
    from fractions import Fraction
    rotations = [float(x.get('rotation', 0)) for x in video.get('side_data_list', [])]
    rotations.append(float(video.get('tags', {}).get('rotate', 0)))
    if any(abs(angle) % 360 > .001 for angle in rotations):
        raise ContractError('Rotated source metadata needs explicit conformance before preparation')
    if video.get('color_transfer') in ('smpte2084', 'arib-std-b67'):
        raise ContractError('HDR source needs an explicit color conversion; this renderer is SDR')
    fps = float(Fraction(video['r_frame_rate']))
    pts = json.loads(run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_frames',
                         '-show_entries', 'frame=best_effort_timestamp_time', '-of', 'json', source]))['frames']
    times = [float(f['best_effort_timestamp_time']) for f in pts]
    if any(abs((b-a)-1/fps) > max(.0001, .01/fps) for a,b in zip(times,times[1:])):
        raise ContractError('Variable source timing detected; explicit conformance is required')
    target.mkdir(parents=True, exist_ok=False)
    # Convert to RGB explicitly (using the source's own matrix), then clear the colour tags so the PNGs carry no
    # gAMA/cHRM/cICP chunks: browsers colour-manage tagged PNGs and would darken BT.709 footage (audit F-OK-008).
    alpha = video.get('pix_fmt', '').startswith(('yuva', 'rgba', 'bgra', 'argb', 'abgr', 'gbrap', 'ya'))
    rgb = 'rgba' if alpha else 'rgb24'
    run(['ffmpeg', '-v', 'error', '-i', source, '-map', '0:v:0', '-fps_mode', 'passthrough',
         '-vf', f'format={rgb},setparams=color_primaries=unknown:color_trc=unknown:colorspace=unknown',
         '-start_number', '0', target / '%05d.png'])
    result = {'frames_dir': target.name, 'n': len(list(target.glob('*.png'))), 'fps': fps,
              'w': video['width'], 'h': video['height'], 'pattern': '%05d.png'}
    write_json(target / 'source.json', {'source_sha256': digest(source), 'clip': result, 'pts': times})
    return result
