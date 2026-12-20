"""Caption regressions using invented material. No reads/writes to the project store."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import caption_timing as timing
import captions as cc
import core
import engine


def words(text, start=.2, duration=.25):
    return [dict(start=start+i*duration, end=start+(i+1)*duration, text=w, p=.95)
            for i, w in enumerate(text.split())]


def assemble(tokens=None, clock=0, **fields):
    plan = dict(style="music")
    plan.update(fields)
    seq = [dict(source_id="s", start=0, end=3, output_start=0, audio_start=clock,
                output_end=3, audio_end=3+clock)]
    return timing.assemble(plan, seq, lambda _: dict(words=tokens or []))


class TestCaptions(unittest.TestCase):
    def test_existing_campaign_limit_survives_new_render(self):
        p=dict(id='a'*16,versions=[dict(id='c'*16),dict(id='b'*16)],target=15)
        with patch.object(core, 'read', side_effect=[{},dict(recipe=dict(min_duration=8))]):
            self.assertEqual(core.duration_limits(p),dict(min_duration=8))
        self.assertEqual(core.duration_limits(dict(target=15)),{})

    def test_continuous_reframe_inside_word(self):
        seq = [dict(source_id='s',start=0,end=.3,output_start=0,output_end=.3),
               dict(source_id='s',start=.3,end=1,output_start=.3,output_end=1,join_audio="continuous")]
        for tracks in ({}, {"s":"1\n00:00:00,200 --> 00:00:00,700\nKeep going"}):
            cues,_ = timing.assemble(dict(style="plain",tracks=tracks),seq,
                                     lambda _:dict(words=words("Keep going")))
            self.assertEqual([(c['text'],c['start'],c['end']) for c in cues],[("Keep going",.2,.7)])
            self.assertEqual(seq[0]["end"],.3)

    def test_clock_corrections_omission_and_shift(self):
        tokens = words("typo noise word")
        cues, _ = assemble(tokens, .012, corrections={"s-0":"First", "s-1":""},
                           timings={"s-0":dict(start=.3, end=.5)}, caption_shift_ms=-50)
        self.assertEqual(cues[0]["text"], "First word")
        self.assertAlmostEqual(cues[0]["start"], .262)
        self.assertEqual(tokens[0]["text"], "typo")
        for shift in (-1501,1501, float("nan"), -500):
            with self.assertRaises(ValueError):
                assemble(tokens, caption_shift_ms=shift)
        self.assertAlmostEqual(assemble(tokens, caption_shift_ms=1500)[0][0]["start"],1.7)

    def test_overlap(self):
        with self.assertRaisesRegex(ValueError, "overlap"):
            assemble(words("two words"), timings={"s-1":dict(start=.3, end=.6)})

    def test_music_clauses_and_breath(self):
        draft = words("Catch the light when it shines",duration=.22) + words("Keep going",1.9)
        cues, _ = assemble(draft)
        self.assertEqual([c["text"] for c in cues],["Catch the light","when it shines","Keep going"])

    def test_no_fictitious_timestamps(self):
        cues, warnings = assemble(tracks={"s":"1\n00:00:00,000 --> 00:00:01,200\nTwo words"})
        self.assertIn("static",warnings[0])
        self.assertNotIn("words",cues[0])
        self.assertEqual(len(cc.ass_events(cues,"music",config=cc.settings({"style":"music"}))),1)

    def test_saved_marks(self):
        track = {"s":"1\n00:00:00,200 --> 00:00:00,700\nTwo words"}
        marks = words("Two words")
        cues,_ = assemble(tracks=track,word_timing=[marks])
        self.assertEqual(cues[0]["words"][1]["text"],"words")
        for stale in ([words("Two birds")],[marks,marks], [[]]):
            with self.assertRaises(ValueError):
                assemble(tracks=track,word_timing=stale)

    def test_inline_reveal_keeps_space_without_spoiler(self):
        text="WEBVTT\n\n00:00:00.000 --> 00:00:01.700\nNew York <00:00:00.750>won"
        cues,_=assemble(tracks={"s":text},style="reveal")
        self.assertEqual(len(cues[0]["words"]),2)
        config=cc.settings({"style":"reveal"})
        events=cc.ass_events(cues,"reveal",config=config)
        self.assertEqual(len(events),2)
        self.assertIn(r"{\alpha&HFF&}won",events[0])
        self.assertNotIn(r"\alpha&HFF&",events[1])
        with tempfile.TemporaryDirectory() as temp:
            path=cc.write_srt(dict(captions=cues,caption_style="reveal",caption_settings=config),
                              Path(temp)/"test.srt")
            saved=cc.parse_timed_text(path.read_text(encoding="utf8"))
            self.assertEqual([(c["start"], c["text"]) for c in saved],[(0,"New York"),(.75,"New York won")])

    def test_colours_scale_and_pulse(self):
        cues,_=assemble(words("One shot"))
        for accent in cc.PALETTE:
            conf=cc.settings(dict(style="gaming",accent=accent,scale="xl",motion="pulse"))
            desc=cc.resolved("gaming","middle",conf)
            self.assertTrue(desc["box"])
            self.assertNotEqual(desc["color"],desc["accent"])
            events=cc.ass_events(cues,"gaming","middle",config=conf)
            self.assertIn(r"\pos(500,1040)\fs96",events[0])
            self.assertIn(r"\t(0,",events[0])
        with self.assertRaises(ValueError):
            cc.settings(dict(accent="#invalid"))

    def test_repetition_is_a_warning(self):
        cues, warnings = assemble(words("One more lap. One more lap."))
        self.assertEqual(len(cues),2)
        self.assertIn("Repeated line",warnings[0])

    def test_disclosure_and_credit(self):
        opts=dict(disclosure="Ad",disclosure_position="upper")
        _, events, regions = engine.brand_assets(None,opts,18,1080,1920)
        self.assertIn("0:00:18.00",events[0])
        self.assertLess(regions["disclosure"][3],.25)
        titles=core.title_track(dict(opener="Challenge", second_card="Player",end_credit="Venue"),18)
        self.assertEqual([t["end"] for t in titles],[5.88,15.6,18])
        self.assertEqual(titles[-1]["start"],15.6)
        self.assertEqual(core.title_track({},18),[])

    def test_unsupported_playback_instructions(self):
        for bad in (dict(speed=.8),dict(loop=True),dict(remove_silence=True),dict(replay=True)):
            for plan in (dict(segments=[bad]),dict(segments=[{}],**bad)):
                with self.assertRaisesRegex(ValueError,"1×"):
                    core.recipe({},plan)


if __name__ == "__main__":
    unittest.main()
