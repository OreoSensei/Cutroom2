"""Offline A/V regressions. The fixtures and renders exist only in a temporary folder."""
from array import array
from pathlib import Path
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:  # Windows embedded Python does not add the script directory.
    sys.path.insert(0, str(HERE))
import engine
import captions
import timeline_engine as timeline


class Continuity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sandbox = tempfile.TemporaryDirectory(prefix="Cutroom-continuity-")
        cls.addClassCleanup(sandbox.cleanup)
        cls.root = Path(sandbox.name)
        tools = patch.dict(os.environ, PATH=str(HERE/"Engines")+os.pathsep+os.environ["PATH"])
        tools.start()
        cls.addClassCleanup(tools.stop)
        cls.files = {}
        for i,rate in enumerate((44100,48000)):
            # Every frame has a different luma. The swept tone makes splice
            # position and source identity observable even in short windows.
            path = cls.root/f"source{i}.mp4"
            video = "nullsrc=s=180x320:r=30:d=5,geq=lum='mod(25+N*31,208)':cb=128:cr=128"
            audio = f"aevalsrc=0.45*sin(2*PI*({197+181*i}*t+19*t*t)+0.4):s={rate}:d=5"
            engine.run(engine.ffmpeg()+["-f","lavfi","-i",video,"-f","lavfi","-i",audio,
                       "-c:v","libx264","-threads","2","-crf","16","-pix_fmt","yuv420p",
                       "-c:a","aac","-b:a","160k",path])
            cls.files[str(i)] = path
        cls.files["alias"] = Path(shutil.copyfile(cls.files["0"],cls.root/"renamed.mp4"))

    def recipe(self, passages):
        rows = [dict(source_id=sid, source_sha256=engine.digest(self.files[sid]), start=a, end=b)
                for sid,a,b in passages]
        return dict(width=180,height=320,fps=30,segments=rows,timeline_clock="sample-v2",
                    edit_permissions=["continuous","same_source","multi_source"])

    def checked(self, recipe):
        output = timeline.render(self.files,recipe,self.root/self._testMethodName/"result.mp4")
        report = timeline.review(self.files,recipe,output)
        self.assertTrue(report["passed"], [c for c in report["checks"] if not c["passed"]])
        self.assertTrue(report["needs_av_review"])
        return output,report

    def test_permissions_and_identity(self):
        r = self.recipe([("0",0,.7),("alias",.5,1)])
        with self.assertRaisesRegex(ValueError,"Repeated source"):
            timeline.timeline(self.files,r)
        r = self.recipe([("0",2,3),("alias",0,1)])
        with self.assertRaisesRegex(ValueError,"chronology"):
            timeline.timeline(self.files,dict(r,allow_reorder=True,order_reason="  "))
        r = self.recipe([("0",0,.7),("1",1,2)])
        with self.assertRaisesRegex(ValueError,"does not authorize"):
            timeline.timeline(self.files,dict(r,edit_permissions=["continuous"]))
        for change in (dict(speed=.93),dict(loop=True),dict(replay=True),dict(remove_silence=True)):
            with self.assertRaises(ValueError):
                timeline.timeline(self.files,dict(r,**change))
        r["segments"][1]["speed"]=1.1
        with self.assertRaises(ValueError):
            timeline.timeline(self.files,r)

    def test_32_passage_clock_and_legacy(self):
        recipe = self.recipe([("0",i*116/1000,(i+1)*116/1000) for i in range(32)])
        seq = timeline.timeline(self.files,recipe)
        self.assertEqual(seq[-1]["to_sample"],178176)
        self.assertEqual(seq[-1]["to_frame"],111)
        self.assertTrue(all(abs(s["output_end"]-s["audio_end"])<=1/60 for s in seq))
        self.assertEqual(timeline.audio_runs(seq),{0:31})
        recipe.pop("timeline_clock")
        self.assertEqual(timeline.timeline(self.files,recipe)[-1]["to_frame"],96)

    def test_caption_motion_sampling(self):
        q = dict(start=0,end=1.0,words=[dict(start=.1,end=.2),dict(start=.3,end=.7)])
        self.assertEqual(min(timeline.cue_indices([q],30,30,[],reveal=True)),3)
        self.assertEqual(min(timeline.cue_indices([q],30,30,[])),0)
        marks = timeline.cue_indices([q],30,30,[],pulse=True)
        self.assertIn(5,marks)   # last active frame before the word ends at .2
        self.assertIn(14,marks)  # first frame after .3 + .14 s

    def test_render_reveal_and_still_over_continuous_reframe(self):
        for style,position,accent in (("reveal","upper","rose"),("plain","middle","mint")):
            with self.subTest(style=style):
                r=self.recipe([("0",0,.441),("0",.441,1.2)])
                words=[dict(text="Final",start=.1,end=.56),dict(text="turn",start=.56,end=1.1)]
                r.update(width=540,height=960,caption_style=style,caption_position=position,
                         caption_settings=captions.settings(dict(style=style,accent=accent,font="dejavu")),
                         captions=[dict(text="Final turn",start=.1,end=1.1,words=words)])
                output=timeline.render(self.files,r,self.root/self._testMethodName/style/"result.mp4")
                report=timeline.review(self.files,r,output)
                self.assertTrue(report["passed"],[c["name"] for c in report["checks"] if not c["passed"]])
                frames=report["checks"][6]["evidence"][0]["samples"]
                self.assertTrue(all(f["passed"] for f in frames))
                self.assertTrue({12,13,17}.issubset(f["frame"] for f in frames))

    def test_no_skips_or_repeats_at_continuous_reframes(self):
        r = self.recipe([("0",i*116/1000,(i+1)*116/1000) for i in range(10)])
        output,report = self.checked(r)
        self.assertEqual(report["audio_clock"]["splice_times_s"],[])
        before = engine.gray_frames(self.files["0"],0,1.16,"null",(2,2),self.root)
        after = engine.gray_frames(output,0,1.2,"null",(2,2),self.root)
        self.assertEqual(len(after),35)
        self.assertEqual(after,before)

    def test_distinct_sources_and_cut_audio(self):
        r = self.recipe([("0",0,1.116),("1",.166,1.282),("0",1.363,2.479),("0",2.479,3.595)])
        output,report = self.checked(r)
        self.assertEqual(report["audio_clock"]["samples"],214272)
        self.assertEqual(report["audio_clock"]["splice_times_s"],[1.116,2.232])
        self.assertEqual(report["timeline"][-1]["to_frame"],134)
        pcm = engine.pcm(output,0,4.464,False)
        # The chirps have high level on both sides of each splice. Declicking
        # should pass through near zero at each discontinuity, not at a reframe.
        for at in (1.116,2.232):
            j = 2*round(at*3000)
            self.assertLess(max(map(abs,pcm[j:j+2])),1000)
        self.assertGreater(abs(pcm[2*round(3.348*3000)]),2000)
        # A dead first 20ms can hide in a valid-looking 250ms correlation.
        j = 2*round(1.116*3000)
        pcm[j:j+120] = array("h",[0])*120
        check = timeline.audio_check({"src":self.files["1"]},report["timeline"][1],pcm)
        self.assertFalse(check["passed"])
        self.assertTrue(check["boundary_dropouts_s"])

    def test_mute_and_resume_inside_a_shot(self):
        r = self.recipe([("0",0,.116),("0",.116,.232),("0",.232,.348)])
        r["segments"][1]["audio"]="silence"
        output,report = self.checked(r)
        self.assertEqual(report["audio_clock"]["splice_times_s"],[.116,.232])
        self.assertLess(max(map(abs,engine.pcm(output,.13,.09,False))),100)


if __name__ == "__main__":
    unittest.main(verbosity=2)
