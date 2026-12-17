"""Transcript-based editing (transcript_edit) on a synthetic recording: each word is a tone of its own pitch over a frame
of its own colour, so the cut can be checked by ear (FFT) and eye (pixels)."""
import json
import shutil
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np
from PIL import Image

from openkatana.contracts import ContractError

WORDS = ['Hello', 'there,', 'this', 'is', 'a', 'test.', 'Um', 'we', 'cut', 'words.']
FPS, RATE, TOTAL = 30, 48000, 6.8


def timing():
    out, t = [], .3
    for i in range(len(WORDS)):
        out.append((round(t, 3), round(t + .3, 3))); t += .3 + (1.5 if i == 5 else .2)
    return out


def tone(i):
    return 300 + 100 * i


def _tools():
    try:
        from openkatana.render import chrome_path
        return bool(chrome_path()) and bool(shutil.which('ffmpeg'))
    except Exception:
        return False


def recording(workspace):
    """A project `p` in `workspace` with the synthetic recording imported and its words.json. (root, api, asset id)."""
    from openkatana import projects
    from openkatana.agent_api import AgentAPI
    src = workspace / 'src'; (src / 'f').mkdir(parents=True)
    times = timing()
    n = round(TOTAL * FPS)
    for f in range(n):
        t = (f + .5) / FPS
        k = next((i for i, (a, b) in enumerate(times) if a <= t < b), None)
        Image.new('RGB', (64, 36), (20 * k + 20, 60, 60) if k is not None else (0, 0, 0)).save(src / 'f' / f'{f:05d}.png')
    x = np.zeros(round(TOTAL * RATE), np.float32); s = np.arange(len(x)) / RATE
    for i, (a, b) in enumerate(times):
        m = (s >= a) & (s < b); x[m] = .4 * np.sin(2 * np.pi * tone(i) * s[m])
    with wave.open(str(src / 'a.wav'), 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE); w.writeframes((x * 32767).astype('<i2').tobytes())
    subprocess.run(['ffmpeg', '-v', 'error', '-framerate', str(FPS), '-i', str(src / 'f' / '%05d.png'), '-i', str(src / 'a.wav'),
                    '-c:v', 'libx264', '-crf', '12', '-pix_fmt', 'yuv420p', '-c:a', 'pcm_s16le', '-shortest', str(src / 'talk.mov')], check=True)
    root = workspace / 'p'; projects.create(root, 'talk')
    api = AgentAPI(workspace)
    asset = api.call('import_media', {'project_id': 'p', 'source': str(src / 'talk.mov')})['id']
    (root / 'words.json').write_text(json.dumps({'words': [{'start': a, 'end': b, 'word': w} for w, (a, b) in zip(WORDS, times)]}))
    return root, api, asset


@unittest.skipUnless(_tools(), 'needs Chromium and FFmpeg')
class TranscriptEditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root, cls.api, cls.asset = recording(Path(cls.tmp.name))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def edit(self, **kw):
        return self.api.call('transcript_edit', {'project_id': 'p', 'words': 'words.json', 'asset': self.asset, **kw})

    def render(self, timeline, name):
        from openkatana.render import render
        (self.root / f'{name}.json').write_text(json.dumps(timeline))
        render(self.root / f'{name}.json', self.root / name)
        raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(self.root / name / 'video.mp4'), '-ac', '1', '-ar', str(RATE), '-f', 'f32le', '-'],
                             capture_output=True, check=True).stdout
        return np.frombuffer(raw, np.float32), self.root / name / 'frames'

    def pitch(self, audio, t):
        w = audio[round((t - .08) * RATE):round((t + .08) * RATE)] * np.hanning(round(.16 * RATE))
        return np.argmax(np.abs(np.fft.rfft(w))) * RATE / len(w)

    def test_listing_numbers_lines(self):
        result = self.edit()
        self.assertEqual([(l['first'], l['last']) for l in result['lines']], [(0, 5), (6, 9)])
        self.assertEqual(result['lines'][1]['text'], 'Um we cut words.')

    def test_text_edit_deletes_and_reorders_with_sound_and_picture_together(self):
        result = self.edit(text='We cut words. Hello there, this is a test.')
        times = timing()
        self.assertEqual([s['words'] for s in result['segments']], [[7, 9], [0, 5]])
        self.assertEqual((result['cuts'], result['words_kept'], result['words_cut']), (1, 9, 1))
        timeline = result['timeline']
        self.assertEqual(self.api.call('get_project', {'project_id': 'p'})['timeline'], None, 'proposed, not saved')
        audio, frames = self.render(timeline, 'r1')
        words = json.loads(Path(result['words_file']).read_text())['words']
        self.assertEqual([w['word'] for w in words], WORDS[7:] + WORDS[:6])
        for w, i in zip(words, [7, 8, 9, 0, 1, 2, 3, 4, 5]):
            mid = (w['start'] + w['end']) / 2
            self.assertAlmostEqual(w['end'] - w['start'], times[i][1] - times[i][0], delta=.002)
            self.assertAlmostEqual(self.pitch(audio, mid), tone(i), delta=12, msg=f'sound of {WORDS[i]}')
            px = np.asarray(Image.open(frames / f'{int(mid * FPS):05d}.png').convert('RGB'))[18, 32]
            self.assertAlmostEqual(int(px[0]), 20 * i + 20, delta=10, msg=f'picture of {WORDS[i]}')
        with self.assertRaisesRegex(ContractError, 'not in the recording.*banana'):
            self.edit(text='Hello banana')

    def test_fillers_and_long_pauses_are_cut(self):
        full = self.edit(ranges=[[0, 9]])
        self.assertEqual(full['cuts'], 0)
        self.assertAlmostEqual(full['duration'], 6.48 - .22, delta=1 / FPS)   # silence before and after, past pad, is trimmed
        tight = self.edit(ranges=[[0, 9]], remove_fillers=True, max_gap=.5)
        self.assertEqual([s['words'] for s in tight['segments']], [[0, 5], [7, 9]])
        self.assertEqual(tight['fillers_cut'], 1)
        self.assertAlmostEqual(tight['duration'], (3.1 + .08 - .22) + (6.4 + .08 - 5.02), delta=2 / FPS)
        split = self.edit(ranges=[[0, 5]], max_gap=.1, pad=.05)
        self.assertEqual(len(split['segments']), 6)
        self.assertTrue(all(abs((s['frames'][1] - s['frames'][0]) / FPS - .4) <= 1 / FPS for s in split['segments']))
        same = self.edit(text='Hello there, this is a test. we cut words.', remove_fillers=True, max_gap=.5)
        self.assertEqual(same['segments'], tight['segments'])
        for bad, error in (({'ranges': [[3, 1]]}, 'last before first'), ({'ranges': [[0, 99]]}, 'ranges'),
                           ({'text': 'x', 'ranges': [[0, 1]]}, 'not both'), ({'fillers': ['you know']}, 'single words')):
            with self.subTest(bad), self.assertRaisesRegex(ContractError, error):
                self.edit(**bad)


@unittest.skipUnless(_tools(), 'needs Chromium and FFmpeg')
class StudioTranscriptTests(unittest.TestCase):
    def test_a_project_folder_whose_name_is_not_a_project_id_works(self):
        """Studio opens any folder; its transcript panel must not need the folder name to be a tool project_id."""
        import threading
        import urllib.request
        from openkatana.studio import StudioServer
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        root, _api, asset = recording(Path(tmp.name))
        spaced = root.with_name('My Film'); root.rename(spaced)
        server = StudioServer(('127.0.0.1', 0), spaced.resolve())
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(5)))
        body = json.dumps({'words': 'words.json', 'asset': asset, 'text': 'Hello there, this is a test.'}).encode()
        request = urllib.request.Request(f'http://127.0.0.1:{server.server_port}/api/transcript-edit', body,
                                         {'Content-Type': 'application/json'})
        with urllib.request.urlopen(request, timeout=60) as r:
            result = json.loads(r.read())
        self.assertGreaterEqual(len(result['timeline']['shots']), 1)

    def test_the_panel_builds_a_cut_from_edited_text(self):
        import threading
        import time
        from functools import partial
        from openkatana import projects
        from openkatana.http_runtime import LocalHTTPServer
        from openkatana.render import chrome_path, playwright
        from openkatana.studio import Studio
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        root, _api, asset = recording(Path(tmp.name))
        folder = root / '.openkatana' / 'transcripts' / 'one'; folder.mkdir(parents=True)
        (folder / 'words.json').write_text((root / 'words.json').read_text())
        projects.save(root, projects.plan(root, [asset], seconds=1, width=64, height=36)['timeline'], None)
        server = LocalHTTPServer(('127.0.0.1', 0), partial(Studio, project=root.resolve())); server.mutation_lock = threading.Lock()
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(5)))
        pw = playwright()().start(); self.addCleanup(pw.stop)
        browser = pw.chromium.launch(executable_path=chrome_path(), headless=True, args=['--disable-gpu']); self.addCleanup(browser.close)
        page = browser.new_page(viewport={'width': 1400, 'height': 1000}); errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.goto(f'http://127.0.0.1:{server.server_port}/')
        def until(expression, timeout=20):
            end = time.monotonic() + timeout
            while not page.evaluate(expression):
                if time.monotonic() > end:
                    self.fail(f'timed out waiting for {expression}; page errors: {errors}')
                time.sleep(.05)
        until("typeof canon !== 'undefined' && canon !== null")
        page.evaluate("showView('studio')")
        page.click('#transcriptPanel summary')
        until("document.getElementById('transcriptWords').options.length === 1")
        page.click('#transcriptLoad')
        until("document.getElementById('transcriptText').value.split('\\n').length === 2")
        self.assertEqual(page.input_value('#transcriptText').split('\n')[1], 'Um we cut words.')
        page.fill('#transcriptText', 'Um we cut words.\nHello there, this is a test.')
        page.check('#transcriptFillers')
        page.click('#transcriptBuild')
        until('dirty === true && edit.shots.length === 2')
        self.assertAlmostEqual(page.evaluate('edit.shots[0].src'), 5.02, delta=.01)   # "Um" was cut with the fillers
        self.assertIn('2 pieces', page.inner_text('#transcriptReport'))
        self.assertEqual(len(projects.state(root)['timeline']['shots']), 1, 'built in Studio, not saved')
        self.assertEqual(errors, [])


if __name__ == '__main__':
    unittest.main()
