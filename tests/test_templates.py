"""Templates (.oktemplate) and batch renders: slots, row values, packing, safety and one queued render per row."""
import json
import os
import shutil
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

from openkatana.contracts import ContractError

ROOT = Path(__file__).resolve().parents[1]
CLEAN_ENV = {k: '' for k in ('OPENKATANA_RENDER_WORKERS', 'OPENKATANA_RENDER_STREAM', 'OPENKATANA_RENDER_GPU', 'OPENKATANA_ENCODER',
                             'OPENKATANA_MAX_RENDERS', 'OPENKATANA_QUEUE_DIR')}


def _chrome():
    try:
        from openkatana.render import chrome_path, playwright
        playwright()   # the render runtime itself, not only a browser executable
        return bool(chrome_path()) and bool(shutil.which('ffmpeg'))
    except Exception:
        return False


class TemplateCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.base = Path(self.tmp.name)
        env = mock.patch.dict(os.environ, CLEAN_ENV); env.start(); self.addCleanup(env.stop)
        self.workspace = self.base / 'ws'; self.workspace.mkdir()
        t = self.base / 'promo'; (t / 'files' / 'fonts').mkdir(parents=True)
        font = sorted((ROOT / 'openkatana' / 'fonts').rglob('*.ttf'))[0]   # the same face on every system
        shutil.copy(font, t / 'files' / 'fonts' / 'Title.ttf')
        Image.new('RGB', (64, 36), (20, 20, 20)).save(t / 'files' / 'backdrop.png')
        self.manifest = {
            'openkatana_template': 1, 'name': 'Promo', 'description': 'A titled photo',
            'params': {'title': {'type': 'text', 'max_length': 40}, 'photo': {'type': 'media', 'kinds': ['image'], 'default': 'backdrop.png'},
                       'seconds': {'type': 'number', 'min': .2, 'max': 2, 'default': .5}, 'size': {'type': 'number', 'integer': True, 'default': 8},
                       'accent': {'type': 'color', 'default': '#ff3366'}, 'tone': {'type': 'choice', 'options': ['bw', 'clean'], 'default': 'clean'}},
            'timeline': {'canvas': {'w': 64, 'h': 36, 'fps': 10, 'frames': 5}, 'fonts': [{'family': 'Title', 'url': 'fonts/Title.ttf'}],
                         'clips': {'hero': '{{photo.clip}}'}, 'look': '{{tone}}',
                         'shots': [{'clip': 'hero', 't0': 0, 't1': '{{seconds}}'}],
                         'text': [{'type': 'font', 'family': 'Title', 'text': 'Hi {{title}}!', 'f0': 0, 'f1': 5, 'size': '{{size}}',
                                   'fill': '{{accent}}', 'pos': [.5, .5], 'render_style': 'explicit', 'shadow': False}]}}
        (t / 'template.json').write_text(json.dumps(self.manifest))
        self.template = t
        for name, colour in (('red.png', (220, 30, 30)), ('blue.png', (30, 30, 220))):
            Image.new('RGB', (64, 36), colour).save(self.base / name)


class TemplateTests(TemplateCase):
    def test_check_reports_params_files_and_rows(self):
        from openkatana.oktemplate import check
        report = check(self.template)
        self.assertEqual(report['files'], ['backdrop.png', 'fonts/Title.ttf']); self.assertEqual(report['unused_params'], [])
        (self.base / 'rows.csv').write_text('id,title,photo,seconds\nred,Red one,red.png,1\nplain,Plain,,\n')
        self.assertEqual(check(self.template, rows_file=self.base / 'rows.csv')['rows'], 2)
        for rows, error in (([{'id': 'a'}], 'title: required'), ([{'title': 'x', 'colour': 'red'}], 'unknown columns colour'),
                            ([{'title': 'x', 'seconds': 9}], 'seconds'), ([{'title': 'x', 'size': '7.5'}], 'size'),
                            ([{'title': 'x', 'tone': 'neon'}], 'one of bw, clean'), ([{'title': 'x' * 41}], 'at most 40'),
                            ([{'title': 'x', 'photo': 'missing.png'}], 'missing.png is not a file')):
            with self.subTest(rows), self.assertRaisesRegex(ContractError, error):
                check(self.template, rows=rows)

    def test_bad_templates_are_refused(self):
        from openkatana.oktemplate import load
        for change, error in ((lambda m: m['timeline'].update(look='{{mood}}'), 'unknown params: mood'),
                              (lambda m: m['params'].update(Bad={'type': 'text'}), 'lowercase'),
                              (lambda m: m['params'].update(x={'type': 'slider'}), 'type'),
                              (lambda m: m.pop('openkatana_template'), 'openkatana_template'),
                              (lambda m: m['params']['tone'].update(default='neon'), 'one of')):
            m = json.loads(json.dumps(self.manifest)); change(m)
            (self.template / 'template.json').write_text(json.dumps(m))
            with self.subTest(error), self.assertRaisesRegex(ContractError, error):
                load(self.template)

    def test_packed_templates_are_read_back_and_unsafe_archives_refused(self):
        from openkatana.oktemplate import load, pack
        packed = self.base / 'promo.oktemplate'
        self.assertEqual(pack(self.template, packed)['files'], 2)
        self.assertEqual(sorted(load(packed).files), ['backdrop.png', 'fonts/Title.ttf'])
        with self.assertRaisesRegex(ContractError, 'never overwritten'):
            pack(self.template, packed)
        for name, error in (('files/../evil.txt', 'relative path'), ('files/C:/evil.txt', 'relative path'), ('notes.txt', 'only template.json'),
                            ('files/project.json', 'belongs to the project'), ('files/timeline.json', 'belongs to the project'),
                            ('files/comments.json', 'belongs to the project'), ('files/.openkatana/jobs/x.json', 'belongs to the project'),
                            ('files/history/1.json', 'belongs to the project'), ('files/media/a.png', 'belongs to the project'),
                            ('files/Timeline.JSON', 'belongs to the project')):
            bad = self.base / 'bad.oktemplate'; bad.unlink(missing_ok=True)
            with zipfile.ZipFile(bad, 'w') as z:
                z.writestr('template.json', json.dumps(self.manifest)); z.writestr(name, 'x')
            with self.subTest(name), self.assertRaisesRegex(ContractError, error):
                load(bad)

    def test_a_template_folder_cannot_hold_project_state(self):
        from openkatana.oktemplate import load
        (self.template / 'files' / 'timeline.json').write_text('{}')
        with self.assertRaisesRegex(ContractError, 'belongs to the project'):
            load(self.template)

    def test_fill_keeps_types_and_inlines_text(self):
        from openkatana.oktemplate import fill, load, values
        t = load(self.template)
        vals = values(t, {'title': 'Ana', 'size': '72', 'seconds': '1.5'}, 'row')
        asset = {'id': 'a1', 'kind': 'image', 'path': 'media/a1.png', 'clip': {'frames_dir': 'x', 'n': 1}}
        out = fill(t.manifest['timeline'], vals, {'photo': asset})
        shot = out['shots'][0]; text = out['text'][0]
        self.assertEqual((text['text'], text['size'], shot['t1'], text['fill'], out['look']), ('Hi Ana!', 72, 1.5, '#ff3366', 'clean'))
        self.assertEqual(out['clips']['hero'], asset['clip'])
        with self.assertRaisesRegex(ContractError, 'only media params'):
            fill({'x': '{{title.clip}}'}, vals, {})
        with self.assertRaisesRegex(ContractError, 'not an image or video'):
            fill({'x': '{{photo.clip}}'}, vals, {'photo': {'id': 'm', 'kind': 'audio', 'path': 'media/m.wav'}})

    def test_the_hosted_api_refuses_templates(self):
        from openkatana.hosted.dispatch import HostedAPI
        with self.assertRaisesRegex(ValueError, 'local OpenKatana install'):
            HostedAPI(self.workspace).render_batch(str(self.template), 'p', 'r', rows=[{'title': 'x'}])


@unittest.skipUnless(_chrome(), 'needs Chromium and FFmpeg')
class BatchTests(TemplateCase):
    def test_a_batch_makes_one_project_and_render_per_row(self):
        from openkatana.agent_api import AgentAPI
        api = AgentAPI(self.workspace)
        rows = [{'id': 'red', 'title': 'Red', 'photo': str(self.base / 'red.png')}, {'id': 'blue', 'title': 'Blue', 'photo': str(self.base / 'blue.png'), 'tone': 'bw'},
                {'id': 'plain', 'title': 'Plain'}]
        result = api.call('render_batch', {'template': str(self.template), 'project_prefix': 'promo', 'request_id': 'launch',
                                            'rows': rows, 'max_parallel': 1})
        self.assertEqual([j['project_id'] for j in result['jobs']], ['promo-red', 'promo-blue', 'promo-plain'])
        end = time.monotonic() + 300
        while True:
            states = [api.call('get_render', {'project_id': j['project_id'], 'job_id': j['job_id']}) for j in result['jobs']]
            if all(s['state'] in ('succeeded', 'failed') for s in states) or time.monotonic() > end:
                break
            time.sleep(.5)
        self.assertEqual([s['state'] for s in states], ['succeeded'] * 3, [s.get('message') for s in states])
        centre, queues = [], set()
        for j in result['jobs']:
            receipt = json.loads((self.workspace / j['project_id'] / '.openkatana/jobs' / j['job_id'] / 'render/receipt.json').read_text())
            frame = self.workspace / j['project_id'] / '.openkatana/jobs' / j['job_id'] / 'render/frames/00000.png'
            a = np.asarray(Image.open(frame).convert('RGB')).astype(int)
            centre.append(a[2, 2].tolist())   # a corner: 8 px text centred on 64x36 stays clear of it in any bundled font
            self.assertEqual(receipt['frames'], 5)
            job = json.loads((self.workspace / j['project_id'] / '.openkatana/jobs' / j['job_id'] / 'job.json').read_text())
            queues.add((job['queue']['queue_dir'], job['queue']['max_parallel']))
        self.assertEqual(len(queues), 1, 'the batch shares one queue')
        self.assertGreater(centre[0][0], 150)                     # the red photo
        self.assertLess(abs(centre[1][0] - centre[1][2]), 10)   # bw look on the blue row
        self.assertLess(max(centre[2]), 40)                       # the bundled backdrop
        saved = json.loads((self.workspace / 'promo-red' / 'timeline.json').read_text())
        self.assertEqual(saved['text'][0]['text'], 'Hi Red!')
        # the same request and rows: the same projects and jobs; other values for an existing project are refused
        again = api.call('render_batch', {'template': str(self.template), 'project_prefix': 'promo', 'request_id': 'launch', 'rows': rows})
        self.assertEqual([j['job_id'] for j in again['jobs']], [j['job_id'] for j in result['jobs']])
        self.assertTrue(all(j['reused'] for j in again['jobs']))
        with self.assertRaisesRegex(ContractError, 'not made from this row'):
            api.call('render_batch', {'template': str(self.template), 'project_prefix': 'promo', 'request_id': 'other',
                                      'rows': [{'id': 'red', 'title': 'Changed'}]})
        with self.assertRaisesRegex(ContractError, 'its own id'):
            api.call('render_batch', {'template': str(self.template), 'project_prefix': 'x', 'request_id': 'r',
                                      'rows': [{'id': 'a', 'title': 'a'}, {'id': 'a', 'title': 'b'}]})


if __name__ == '__main__':
    unittest.main()
