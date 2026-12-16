"""Lyric alignment (lyrics.py) and make_captions with lyrics. The lyrics here are written for these tests."""
import json
import tempfile
import unittest
from pathlib import Path

from openkatana.contracts import ContractError
from openkatana.lyrics import align

LYRICS = """City lights are calling out my name,
Running through the rain again tonight

[Chorus]
We were young and we were burning"""
# What a recogniser might hear: "train" for "rain", "to night" for "tonight", an ad lib, and one word missed
HEARD = ['city', 'lights', 'are', 'calling', 'out', 'my', 'name', 'running', 'through', 'the', 'train', 'again', 'to', 'night',
         'uh', 'we', 'were', 'young', 'and', 'were', 'burning']


def heard_words():
    return [(1 + .4 * k, 1.3 + .4 * k, w) for k, w in enumerate(HEARD)]


class LyricsTests(unittest.TestCase):
    def test_lyrics_take_the_heard_timings_and_keep_their_own_spelling(self):
        r = align(heard_words(), LYRICS)
        words = {w['word']: w for w in r['words']}
        self.assertEqual((words['rain']['start'], words['rain']['end'], words['rain']['heard']), (5.0, 5.3, 'train'))
        self.assertEqual((words['tonight']['start'], words['tonight']['end'], words['tonight']['heard']), (5.8, 6.5, 'to night'))
        self.assertEqual(words['name,']['heard'], 'name')
        missed = [w for w in r['words'] if not w['matched']]
        self.assertEqual([w['word'] for w in missed], ['we'])
        self.assertTrue(8.5 <= missed[0]['start'] < missed[0]['end'] <= 8.6)   # in the gap between "and" and "were"
        self.assertEqual(r['lines'], [[0, 6], [7, 12], [13, 19]])   # [Chorus] and the blank line are skipped
        self.assertEqual([x['text'] for x in r['line_report']],
                         ['City lights are calling out my name,', 'Running through the rain again tonight', 'We were young and we were burning'])
        self.assertEqual(r['unused_heard_words'], 1)   # the ad lib
        starts = [w['start'] for w in r['words']]
        self.assertEqual(starts, sorted(starts))

    def test_lyrics_with_no_match_are_spread_over_the_heard_span_and_flagged(self):
        r = align([(2, 2.5, 'zzz'), (3, 3.5, 'qqq')], 'one two\nthree')
        self.assertEqual([x['matched'] for x in r['line_report']], [0, 0])
        self.assertEqual((r['words'][0]['start'], r['words'][-1]['end']), (2, 3.5))

    def test_refusals(self):
        for text, error in (('', 'lyric text'), ('[Intro]\n\n(x2)', 'no words')):
            with self.subTest(text), self.assertRaisesRegex(ContractError, error):
                align(heard_words(), text)
        with self.assertRaisesRegex(ContractError, 'too large'):
            align([(k, k + .5, 'la') for k in range(5000)], ' '.join(['la'] * 1000))

    def test_make_captions_makes_one_caption_per_lyric_line(self):
        from openkatana.agent_api import AgentAPI
        from openkatana.projects import create
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp); create(ws / 'p', 'lyrics')
            (ws / 'words.json').write_text(json.dumps({'words': [{'start': a, 'end': b, 'word': w} for a, b, w in heard_words()]}))
            result = AgentAPI(ws).make_captions('p', str(ws / 'words.json'), 'Inter', style='karaoke', lyrics=LYRICS)
            self.assertEqual([e['text'] for e in result['events']],
                             ['City lights are calling out my name,', 'Running through the rain again tonight', 'We were young and we were burning'])
            karaoke = result['events'][1]['karaoke']['words']
            self.assertEqual([k['text'] for k in karaoke][-2:], ['again', 'tonight'])
            self.assertAlmostEqual(karaoke[-1]['t0'] + result['events'][1]['f0'] / 30, 5.8, delta=1 / 30)
            self.assertEqual(result['lyrics']['matched'], .95); self.assertEqual(result['lyrics']['check'], [])
            again = AgentAPI(ws).make_captions('p', result['lyrics']['words_file'], 'Inter')   # the aligned file is a words file
            self.assertEqual(len(again['events']), 3)
            bad = ws / 'bad.json'; bad.write_text(json.dumps({'words': [[0, 1, 'a'], [1, 2, 'b']], 'lines': [[0, 0]]}))
            with self.assertRaisesRegex(ContractError, 'cover every word'):
                AgentAPI(ws).make_captions('p', str(bad), 'Inter')


if __name__ == '__main__':
    unittest.main()
