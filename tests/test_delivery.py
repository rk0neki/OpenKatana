"""Delivery masters: ProRes and DNxHR .mov files written beside video.mp4 from the same frames."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

from openkatana.contracts import ContractError

HAVE_FFMPEG = bool(shutil.which('ffmpeg'))


def ffmpeg(*args):
    subprocess.run(['ffmpeg', '-v', 'error', '-y', *map(str, args)], check=True, capture_output=True, stdin=subprocess.DEVNULL)


def luma(movie, index, w, h):
    """The Y plane of one frame in 10-bit code values, read straight from the file (no RGB conversion in between)."""
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(movie), '-vf', f'select=eq(n\\,{index})', '-frames:v', '1',
                          '-f', 'rawvideo', '-pix_fmt', 'yuv444p16le', '-'], check=True, capture_output=True, stdin=subprocess.DEVNULL).stdout
    return np.frombuffer(raw, np.uint16)[:w * h].reshape(h, w).astype(np.float64) / 64


def expected_luma(png):
    """BT.709 limited-range Y of an RGB frame, in 10-bit code values."""
    rgb = np.asarray(Image.open(png).convert('RGB'), np.float64)
    return (16 + 219 * (rgb @ [.2126, .7152, .0722]) / 255) * 4


@unittest.skipUnless(HAVE_FFMPEG, 'needs ffmpeg')
class DeliveryMasterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root = Path(self.tmp.name)

    def project(self, w, h, frames=12, audio=None):
        (self.root / 'f').mkdir(exist_ok=True)
        rng = np.random.default_rng(3)
        base = np.zeros((h, w, 3), np.uint8)
        base[..., 0] = np.linspace(0, 255, w)[None, :]; base[..., 1] = np.linspace(255, 0, h)[:, None]; base[..., 2] = 90
        for i in range(frames):   # a gradient with a moving block, so frames differ and chroma is exercised
            im = base.copy(); x = (i * 13) % (w - 40); im[20:60, x:x + 40] = (230, 40, 160)
            im[rng.integers(0, h, 50), rng.integers(0, w, 50)] = 255
            Image.fromarray(im).save(self.root / 'f' / f'{i:05d}.png')
        edit = {'canvas': {'w': w, 'h': h, 'fps': 30, 'frames': frames},
                'clips': {'A': {'frames_dir': 'f', 'n': frames, 'fps': 30, 'w': w, 'h': h}},
                'shots': [{'f0': 0, 'f1': frames, 'clip': 'A'}]}
        if audio:
            edit['audio'] = audio
        (self.root / 't.json').write_text(json.dumps(edit))
        return self.root / 't.json'

    def test_prores_hq_master_from_frames_on_disk_with_a_mix(self):
        from openkatana.render import render
        ffmpeg('-f', 'lavfi', '-i', 'sine=frequency=330:sample_rate=44100', '-t', '1', self.root / 'tone.wav')
        timeline = self.project(320, 180, audio={'mode': 'mix', 'tracks': [{'src': 'tone.wav'}]})
        receipt = render(timeline, self.root / 'out', master='prores_hq')
        self.assertTrue(receipt['ok'], receipt['contract_failures'])
        m = receipt['master']
        self.assertEqual((m['file'], m['codec'], m['profile'], m['pix_fmt'], m['frames']), ('master.mov', 'prores', 'HQ', 'yuv422p10le', 12))
        self.assertEqual(m['colour'], ['bt709', 'bt709', 'bt709'])
        self.assertEqual(m['audio'], {'codec': 'pcm_s24le', 'sample_rate': 48000, 'channels': 2})
        self.assertEqual(receipt['render_settings']['master'], 'prores_hq')
        movie = self.root / 'out' / 'master.mov'
        self.assertTrue((self.root / 'out' / 'video.mp4').is_file())   # the review copy is still there
        for i in (0, 7):   # each master frame is that frame, in BT.709 limited range
            error = luma(movie, i, 320, 180) - expected_luma(self.root / 'out' / 'frames' / f'{i:05d}.png')
            self.assertLess(abs(error.mean()), .25)
            self.assertLess(np.abs(error).mean(), 1)
            other = luma(movie, i, 320, 180) - expected_luma(self.root / 'out' / 'frames' / f'{i + 1:05d}.png')
            self.assertGreater(np.abs(other).mean(), 5 * np.abs(error).mean())
        self.assertFalse(list((self.root / 'out').glob('*.picture.*')))

    def test_dnxhr_master_streamed_at_9_16_with_a_copied_soundtrack(self):
        from openkatana.render import render
        ffmpeg('-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000', '-t', '0.42', '-c:a', 'aac', '-b:a', '128k', self.root / 'track.m4a')
        timeline = self.project(360, 640, audio={'src': 'track.m4a', 'mode': 'copy'})
        receipt = render(timeline, self.root / 'out', stream=True, master='dnxhr_hq')
        self.assertTrue(receipt['ok'], receipt['contract_failures'])
        m = receipt['master']
        self.assertEqual((m['codec'], m['pix_fmt'], m['frames']), ('dnxhd', 'yuv422p', 12))
        self.assertIn('HQ', m['profile'])
        self.assertEqual(m['audio']['codec'], 'pcm_s24le')
        self.assertTrue(receipt['audio_stream_unchanged'])   # the review copy still carries the untouched AAC packets
        self.assertFalse((self.root / 'out' / 'frames').exists())
        self.assertFalse(list((self.root / 'out').glob('*.picture.*')))
        error = luma(self.root / 'out' / 'master.mov', 5, 360, 640) - luma(self.root / 'out' / 'video.mp4', 5, 360, 640)
        self.assertLess(np.abs(error).mean(), 4)   # the same picture as the review copy (both lossy, 8-bit)

    def test_every_master_format_carries_its_profile_and_pixel_format(self):
        from openkatana.render import MASTERS, render
        timeline = self.project(320, 180, frames=3)
        expected = {'prores_hq': ('prores', 'HQ'), 'prores_422': ('prores', 'Standard'),
                    'dnxhr_hq': ('dnxhd', 'DNXHR HQ'), 'dnxhr_hqx': ('dnxhd', 'DNXHR HQX')}
        self.assertEqual(set(expected), set(MASTERS))
        for name, (codec, profile) in expected.items():
            with self.subTest(name):
                receipt = render(timeline, self.root / name, stream=True, master=name)
                m = receipt['master']
                self.assertEqual((m['codec'], m['profile'], m['pix_fmt'], m['frames']), (codec, profile, MASTERS[name][1], 3))
                self.assertIsNone(m['audio'])
                error = luma(self.root / name / 'master.mov', 1, 320, 180) - luma(self.root / name / 'video.mp4', 1, 320, 180)
                self.assertLess(np.abs(error).mean(), 4)

    def test_options_are_refused_rather_than_changed(self):
        from openkatana import render as module
        with self.assertRaisesRegex(ContractError, 'master must be one of prores_hq'):
            module.render_options(master='prores_4444')
        with mock.patch.object(module, '_ffmpeg_encoders', return_value=frozenset({'libx264'})), \
             self.assertRaisesRegex(ContractError, 'no prores_ks encoder'):
            module.render_options(master='prores_hq')
        timeline = self.project(160, 90, frames=2)
        with self.assertRaisesRegex(ContractError, 'at least 256x120'):
            module.render(timeline, self.root / 'small', master='dnxhr_hqx')
        self.assertFalse((self.root / 'small').exists())   # refused before anything was written


class DeliveryJobTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        from openkatana.projects import create, save
        self.root = Path(self.tmp.name) / 'p'; create(self.root, 'master test')
        (self.root / 'f').mkdir(); Image.new('RGB', (320, 180), (20, 30, 40)).save(self.root / 'f' / '00000.png')
        edit = {'canvas': {'w': 320, 'h': 180, 'fps': 30, 'frames': 2}, 'clips': {'A': {'frames_dir': 'f', 'n': 1, 'fps': 30, 'w': 320, 'h': 180}},
                'shots': [{'f0': 0, 'f1': 2, 'clip': 'A', 'speed': 0}]}
        from openkatana.projects import state
        save(self.root, edit, state(self.root)['revision'])
        patcher = mock.patch('openkatana.jobs.subprocess.Popen'); self.popen = patcher.start(); self.addCleanup(patcher.stop)
        self.popen.return_value.pid = 999999

    def test_a_reused_request_id_refuses_another_master_and_the_job_records_it(self):
        from openkatana import jobs
        with mock.patch('openkatana.render.master_problem', return_value=None):
            first = jobs.start(self.root, 'r', {'master': 'prores_hq'})
            self.assertEqual(first['render']['master'], 'prores_hq')
            self.assertEqual(jobs.start(self.root, 'r', {'master': 'prores_hq'})['id'], first['id'])
            with self.assertRaisesRegex(ContractError, r"master: 'prores_hq' recorded, 'dnxhr_hq' given"):
                jobs.start(self.root, 'r', {'master': 'dnxhr_hq'})

    def test_hosted_renders_never_ask_for_a_master(self):
        import inspect
        from openkatana.agent_api import AgentAPI
        from openkatana.hosted.dispatch import HostedAPI
        self.assertIn('master', inspect.signature(AgentAPI.start_render).parameters)
        self.assertNotIn('master', inspect.signature(HostedAPI.start_render).parameters)
        with mock.patch.object(AgentAPI, 'start_render', return_value={}) as parent:
            HostedAPI.start_render(mock.Mock(spec=HostedAPI), 'p', 'r')
        self.assertIsNone(parent.call_args.kwargs['master'])


if __name__ == '__main__':
    unittest.main()
