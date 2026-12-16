"""Deterministic HTML/CSS/SVG/Canvas page rendering (audit F-RT-001). A project page defines
`window.openkatanaPage = {width, height, fps, frames, render(t, f)}`; frame f is drawn by `render(f / fps, f)` and captured
as PNG. Before capture, sample frames are rendered forward and then in reverse and must match (the page must not
depend on call order or wall-clock time). The page runs in the headless render browser with a same-origin CSP
(inline scripts allowed for the page itself), every request outside the loopback project server is aborted, and
Math.random is seeded per frame. The result is a clip (frames_dir, n, fps, w, h) to use in a timeline."""
import json
import threading
from functools import partial
from .http_runtime import LocalHTTPServer
from pathlib import Path

from .contracts import ContractError, local_path, number
from .render import Handler, chrome_path, digest, guard_page, write_json

PAGE_CSP = "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; media-src 'self'"
SEED = """() => { let a = 0x9E3779B9; window.__okSeed = f => { a = (f * 2654435761 + 97) >>> 0; };
  Math.random = () => { a = (a + 0x6D2B79F5) >>> 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
  window.__okViolations = []; document.addEventListener('securitypolicyviolation', e => window.__okViolations.push(`${e.violatedDirective}: ${String(e.blockedURI).slice(0, 200)}`)); }"""


class PageHandler(Handler):
    def end_headers(self):
        self.send_header('Content-Security-Policy', PAGE_CSP)
        super(Handler, self).end_headers()


MAX_WORKERS = 16


def workers_option(workers, frames):
    """Browsers to draw with: 1..16 (default 1), never more than frames."""
    if isinstance(workers, bool) or not isinstance(workers, int) or not 1 <= workers <= MAX_WORKERS:
        raise ContractError(f'workers: a whole number from 1 to {MAX_WORKERS}')
    return min(workers, frames)


def in_parallel(n, job):
    """Run job(k, stop) for k = 1..n-1 in threads (each opens its own browser) while the caller does share 0. Returns a
    join() that waits for them and raises the first error; `stop` is set as soon as anything fails."""
    stop, errors, threads = threading.Event(), [], []

    def run(k):
        try:
            job(k, stop)
        except BaseException as e:
            errors.append(e); stop.set()
    for k in range(1, n):
        t = threading.Thread(target=run, args=(k,), name=f'openkatana-page-{k}', daemon=True); t.start(); threads.append(t)

    def join(own_error=None):
        if own_error is not None:
            stop.set()
        for t in threads:
            t.join()
        if own_error is not None:
            raise own_error
        if errors:
            raise errors[0]
    return stop, join


def render_page(root, page, out, frames=None, fps=None, sample=5, workers=1):
    """`workers` browsers draw the frames (frame f goes to browser f mod workers). Each extra browser first draws one of
    the determinism sample frames and must match it, so a page that differs between browser sessions is refused."""
    root = Path(root).resolve(); out = Path(out).resolve()   # both resolved: a short (8.3) or linked temp path still compares
    src = local_path(root, page)
    if src.suffix.lower() not in ('.html', '.htm') or not src.is_file():
        raise ContractError('page: an existing .html file inside the project')
    workers_option(workers, 1)
    from .render import playwright
    sync_playwright = playwright()
    out.mkdir(parents=True, exist_ok=False); (out / 'frames').mkdir()
    server = LocalHTTPServer(('127.0.0.1', 0), partial(PageHandler, project=root))
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    rel = src.relative_to(root).as_posix()

    def open_page(pw):
        browser = pw.chromium.launch(executable_path=chrome_path(), headless=True, args=['--disable-gpu'])
        page_ = browser.new_page(viewport={'width': 64, 'height': 64})
        blocked = guard_page(page_, server.server_port)
        page_.add_init_script(f'({SEED})()')
        page_.goto(f'http://127.0.0.1:{server.server_port}/project/{rel}')
        info = page_.evaluate("""() => { const p = window.openkatanaPage ?? window.hfPage; window.openkatanaPage = p; if (!p || typeof p.render !== 'function') return null;
            return {width: p.width, height: p.height, fps: p.fps, frames: p.frames}; }""")
        return browser, page_, blocked, info

    def shooter(page_, W, H, fps):
        def shot(f):
            page_.evaluate('([t, f]) => { window.__okSeed(f); return window.openkatanaPage.render(t, f); }', [f / fps, f])
            return page_.screenshot(clip={'x': 0, 'y': 0, 'width': W, 'height': H}, animations='disabled')
        return shot

    try:
        with sync_playwright() as pw:
            browser, page_, blocked, info = open_page(pw)
            try:
                if not info:
                    raise ContractError(f'{rel}: the page must define window.openkatanaPage = {{width, height, fps, frames, render(t, f)}}')
                W, H = int(info['width'] or 0), int(info['height'] or 0)
                fps = fps or info['fps']; frames = frames or info['frames']
                number(W, 'openkatanaPage.width', 16, 7680, integer=True); number(H, 'openkatanaPage.height', 16, 7680, integer=True)
                number(fps, 'fps', 1, 240); number(frames, 'frames', 1, 36000, integer=True)
                n = workers_option(workers, frames)
                page_.set_viewport_size({'width': W, 'height': H})
                shot = shooter(page_, W, H, fps)

                picks = sorted({round(k * (frames - 1) / max(1, sample - 1)) for k in range(sample)})
                forward = {f: digest_bytes(shot(f)) for f in picks}
                reverse = {f: digest_bytes(shot(f)) for f in reversed(picks)}
                bad = [f for f in picks if forward[f] != reverse[f]]
                if bad:
                    raise ContractError(f'{rel}: not deterministic \u2014 frames {bad} differ when rendered in reverse order')
                extra_blocked = []

                def job(k, stop):
                    with sync_playwright() as pw_k:
                        browser_k, page_k, blocked_k, info_k = open_page(pw_k)
                        try:
                            if info_k != info:
                                raise ContractError(f'{rel}: the page declared a different size or length in another browser')
                            page_k.set_viewport_size({'width': W, 'height': H})
                            shot_k = shooter(page_k, W, H, fps); check = picks[k % len(picks)]
                            if digest_bytes(shot_k(check)) != forward[check]:
                                raise ContractError(f'{rel}: not deterministic \u2014 frame {check} differs in a fresh browser '
                                                    '(the page depends on something other than t and f, such as the time it loaded)')
                            for f in range(k, frames, n):
                                if stop.is_set():
                                    return
                                (out / 'frames' / f'{f:05d}.png').write_bytes(shot_k(f))
                            extra_blocked.extend(blocked_k + page_k.evaluate('() => window.__okViolations || []'))
                        finally:
                            browser_k.close()
                stop, join = in_parallel(n, job)
                try:
                    for f in range(0, frames, n):
                        if stop.is_set():
                            break
                        (out / 'frames' / f'{f:05d}.png').write_bytes(shot(f))
                except BaseException as e:
                    join(e)
                join()
                blocked += page_.evaluate('() => window.__okViolations || []') + extra_blocked
            finally:
                browser.close()
    finally:
        server.shutdown(); server.server_close(); thread.join()
    clip = {'frames_dir': (out / 'frames').relative_to(root).as_posix(), 'pattern': '%05d.png', 'n': frames, 'fps': fps, 'w': W, 'h': H}
    receipt = {'page': rel, 'page_sha256': digest(src), 'clip': clip, 'determinism_sample': picks, 'blocked_requests': blocked,
               'time_basis': 'render(t = f / fps, f)', **({'workers': n} if n > 1 else {})}
    write_json(out / 'page-render.json', receipt)
    return receipt


def digest_bytes(data):
    import hashlib
    return hashlib.sha256(data).hexdigest()
