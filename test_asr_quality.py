"""Regression tests for local speech timing and quality flags."""
import io
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
import asr_quality as aq


def word(text, start, end, p=.99):
    return dict(text=text, start=start, end=end, p=p)


def model(*words):
    seg = SimpleNamespace(words=[SimpleNamespace(word=w['text'], start=w['start'],
                                                end=w['end'], probability=w['p'])
                                 for w in words],
                          avg_logprob=-.1, no_speech_prob=.1, compression_ratio=1)
    return SimpleNamespace(transcribe=lambda *args, **kwargs: ([seg], None))


class QualityTests(unittest.TestCase):
    def test_sample_grid(self):
        x = np.ones(17*aq.RATE + 17, dtype='<f4')
        x[7*aq.RATE:7*aq.RATE+aq.RATE//2] = 0
        blocks = list(aq.audio_blocks(io.BytesIO(x.tobytes()), seconds=8))
        self.assertEqual([a for a, _ in blocks], [0, 7.25, 15.25])
        np.testing.assert_array_equal(np.concatenate([b for _, b in blocks]), x)
        exact = io.BytesIO(x[:8*aq.RATE].tobytes())
        self.assertEqual(len(list(aq.audio_blocks(exact, seconds=8))), 1)

    def test_misaligned_tokens(self):
        x = np.full(aq.RATE*2, .01, dtype='f')
        x[:aq.RATE//4] = 0
        mock = model(word('invented', .02, .15), word('beat', .3, 1.1),
                     word('text', .9, 1.4, .3), word('end', 1.5, 2.05),
                     word('bad', 2.1, 2.5), word('bad', np.nan, 2))
        warnings = []
        words = aq.decode(mock, x, 240, 'Mixed', warnings)
        self.assertEqual([w['text'] for w in words], ['beat','text','end'])
        self.assertEqual(words[1]['start'], 241.1)
        self.assertEqual(words[-1]['end'], 242)
        self.assertIn('low_confidence', words[1]['flags'])
        self.assertEqual(len(warnings), 3)

    def test_sound_clock(self):
        x = np.zeros(aq.RATE, dtype='f')
        x[aq.RATE//2:] = .1
        got = aq.decode(model(word('action', 0, 1)), x, 20, 'Voice', [])
        self.assertTrue(20.40 < got[0]['start'] <= 20.5)
        self.assertEqual(got[0]['model_start'], 20)
        self.assertIn('timing_review', got[0]['flags'])

    def test_attack_requires_sustained_energy(self):
        self.assertIsNone(aq.acoustic_start(np.zeros(aq.RATE, dtype='f'), True))
        x = np.full(aq.RATE, .01, dtype='f')
        x[aq.RATE//2] = .4
        self.assertIsNone(aq.acoustic_start(x, True))
        rng = np.random.default_rng(12)
        x = rng.normal(0, .002, size=aq.RATE).astype('f')
        x[aq.RATE//2:] *= 10
        self.assertTrue(.40 < aq.acoustic_start(x, True) < .51)
        self.assertIsNone(aq.acoustic_start(x, False))

    def test_alternative_without_rewriting(self):
        main = [word('one', 5, 5.5), word('to', 5.5, 5.8, .12), word('three', 5.8, 6)]
        other = [word('One', 0, .5), word('two', .5, .8), word('three.', .8, 1)]
        aq._compare(main, other, 5)
        self.assertEqual(main[1]['alternative'], 'two')
        self.assertEqual(main[1]['text'], 'to')
        self.assertIn('context_disagreement', main[1]['flags'])
        main[1] = word('to', 5.5, 5.8, .1)
        other[-1]['text'] = 'four'
        aq._compare(main, other, 0)
        self.assertNotIn('alternative', main[1])
        self.assertFalse(aq.summarize(main, 'english', 'Performance', [])['verified'])
        self.assertNotIn('verified', aq.summarize([], 'silent', 'Performance', []))

    def test_sustained_note_and_silent_gap(self):
        rng = np.random.default_rng(12)
        sound = rng.normal(0, .1, size=aq.RATE*2).astype('f')
        first = word('slow', 0, .9)
        second = word('down', 1.4, 1.9)
        aq.extend_note(first, sound, second)
        self.assertGreater(first['end'], 1.0)
        self.assertLess(first['end'], second['start'])
        self.assertEqual(first['model_end'], .9)
        self.assertIn('timing_review', first['flags'])
        sound[round(aq.RATE*.9):round(aq.RATE*1.4)] = 0
        first = word('slow', 0, .9)
        aq.extend_note(first, sound, second)
        self.assertEqual(first['end'], .9)

    def test_vowel_continuity_checks_harmonics(self):
        t = np.arange(2 * aq.RATE) / aq.RATE
        x = np.sin(2 * np.pi * t * 220)
        self.assertGreater(aq.sustained_vowel(x, .9, .6), .3)
        x[aq.RATE:] = np.sin(2 * np.pi * t[aq.RATE:] * 440)
        self.assertLess(aq.sustained_vowel(x, .9, .6), .15)
        x[aq.RATE:] = 0
        self.assertLess(aq.sustained_vowel(x, .9, .6), .15)

    def test_agreement_does_not_replace_a_draft(self):
        x = np.ones(aq.RATE*18, dtype='f') * .01
        mock = model(word('hello', 8, 8.5, .15), word('again', 9, 9.2, .93))
        words = aq.decode(mock, x, 220, 'Performance', [])
        self.assertEqual([w['text'] for w in words], ['hello','again'])
        self.assertNotIn('alternative', words[0])
        self.assertEqual(words[0]['start'], 228)
        self.assertIn('low_confidence', words[0]['flags'])


if __name__ == '__main__':
    unittest.main()
