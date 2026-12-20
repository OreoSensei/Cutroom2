"""Continuous, source-speed cuts with file-bound technical checks. Uses FFmpeg and ffprobe."""
from array import array
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap

ASSETS = Path(__file__).resolve().parent


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def run(args, cwd=None):
    process = subprocess.run([str(a) for a in args], cwd=cwd, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, timeout=1800)
    if process.returncode:
        raise ValueError(process.stderr.decode("utf-8", "replace").strip()[-1800:]
                         or f"{args[0]} exited with code {process.returncode}")
    return process.stdout


def probe(path):
    return json.loads(run(["ffprobe", "-v", "error", "-show_streams", "-show_format",
                           "-of", "json", Path(path).resolve()]))


def streams(info):
    return {kind: next((s for s in info["streams"] if s["codec_type"] == kind), {})
            for kind in ["video", "audio"]}


def ffmpeg():
    return ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror",
            "-filter_threads", "1", "-threads", "2"]


def ass_time(value):
    cs = round(100 * value)
    return f"{cs // 360000}:{cs // 6000 % 60:02}:{cs // 100 % 60:02}.{cs % 100:02}"



def brand_assets(source, recipe, duration, w, h):
    """Construct an optional split-screen identity panel from a pinned local photograph."""
    photo, events, regions = None, [], {}
    def line(text, x, y, font_size, max_width, name, box):
        if not text:
            return
        if not isinstance(text, str) or any(ord(c) < 32 or c in "{}\\" for c in text):
            raise ValueError("Expected plain campaign display text")
        wrapped = textwrap.wrap(text.strip(), max_width)
        if not 1 <= len(wrapped) <= 2:
            raise ValueError(f"Shorten the {name} to fit the vertical display")
        style = f"{{\\an5\\pos({x},{y})\\fs{font_size}}}"
        events.append(f"Dialogue: 0,0:00:00.00,{ass_time(duration)},Caption,,0,0,0,,"
                      + style + r"\N".join(wrapped))
        regions[name] = box

    companion = recipe.get("companion")
    if companion:
        if recipe.get("layout", "fit") != "fit":
            raise ValueError("The companion photograph requires fit framing")
        base = Path(source).resolve().parent
        name = Path(companion["file"])
        photo = (base / name).resolve()
        if name.is_absolute() or not photo.is_relative_to(base) or photo.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
            raise ValueError("Choose a local JPEG or PNG next to the source")
        expected = str(companion.get("sha256", "")).lower()
        if not expected or digest(photo) != expected:
            raise ValueError("The approved companion photo hash is missing or changed")
        line(companion.get("label"), 705, 432, 60, 15, "photo_label", (.40,.15,.96,.29))
        regions["approved_photo"] = (.09,.147,.35,.297)
    line(recipe.get("header"),540,112,60,27,"header",(.03,.0,.97,.112))
    if recipe.get("disclosure_position")=="upper" and recipe.get("disclosure"):
        # Stay above upper captions and below the opening title. Never shorten disclosure time.
        value=recipe["disclosure"]
        if not isinstance(value,str) or any(ord(c)<32 or c in "{}\\" for c in value):
            raise ValueError("Expected plain campaign display text")
        import captions
        lines,size=captions.layout(value,{"size":50})
        text=r"\N".join(" ".join(words) for words in lines)
        events.append(f"Dialogue: 0,0:00:00.00,{ass_time(duration)},Caption,,0,0,0,,"
                      +r"{\an4\q2\pos(96,310)\fs"+str(size)+r"\b1\bord5\3c&H1A1310&}"+text)
        regions["disclosure"]=(.035,.127,.92,.195)
    else:
        line(recipe.get("disclosure"),540,1713,43,38,"disclosure",(.02,.81,.98,.96))
    return photo, events, regions


def plan(source, recipe):
    rate = Fraction(str(recipe.get("fps", 30)))
    w, h = recipe.get("width", 1080), recipe.get("height", 1920)
    if not (1 <= rate <= 60 and all(type(i) is int and 144 <= i <= 4096 and i % 2 == 0 for i in (w,h))):
        raise ValueError("Invalid frame rate or canvas")
    start, end = float(recipe["start"]), float(recipe["end"])
    duration = end - start
    if not (0 <= start < end and 0.25 <= duration <= 180.01):
        raise ValueError("Expected one continuous cut of 0.25–180 seconds")
    metadata = probe(source)
    media = streams(metadata)
    if not all(media.values()):
        raise ValueError("A video stream and source audio are required")
    if end > float(metadata["format"]["duration"]) + 0.5/float(rate):
        raise ValueError("End exceeds available source footage")
    if duration + 0.001 < float(recipe.get("min_duration", 0)) or duration > float(recipe.get("max_duration",180.01)) + 0.001:
        raise ValueError("Cut does not meet the recipe's destination duration limits")
    if recipe.get("layout","fit") not in ("fit","crop"):
        raise ValueError("Choose fit or crop")
    if recipe.get("speed", 1) != 1 or any(recipe.get(k) for k in ("segments","replay","reorder","remove_silence","transformations")):
        raise ValueError("This renderer supports continuous 1× cuts only")
    # Preserve any original AV offset by keeping input timestamps on a common clock.
    prefix = [f"fps={rate}:start_time=0", "scale=trunc(iw*sar/2)*2:ih", "setsar=1"]
    if recipe.get("layout", "fit") == "crop":
        prefix += [f"scale={w}:{h}:force_original_aspect_ratio=increase:force_divisible_by=2",f"crop={w}:{h}"]
    else:
        prefix += [f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2",
                   f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black"]
    prefix += ["setsar=1","format=yuv420p"]
    cap = recipe.get("captions", [])
    events, last_end = [], 0
    for cue in cap:
        left, right = float(cue["start"]), float(cue["end"])
        if not (last_end <= left < right <= duration + 0.002) or right-left < 1/float(rate):
            raise ValueError("Cue times must be ordered, disjoint and within the cut")
        caption = cue["text"].strip()
        if not caption or any(c in caption for c in "{}\\\r") or any(ord(c)<32 for c in caption if c!="\n"):
            raise ValueError("Expected readable plain caption text")
        lines = [part for line in caption.splitlines() for part in textwrap.wrap(line, width=25)]
        if len(lines) > 2:
            raise ValueError("Shorten or split captions exceeding two lines")
        content = r"\N".join(lines)
        # Coordinates on the skill's 1080 × 1920 authored canvas, away from bottom/right controls.
        events.append(f"Dialogue: 0,{ass_time(left)},{ass_time(right)},Caption,,0,0,0,,"
                      + r"{\an2\pos(495,1450)}" + content)
        last_end = right
    photo, identity, regions = brand_assets(source, recipe, duration, w, h)
    if photo and media["video"]["width"]/media["video"]["height"] < 1.4:
        raise ValueError("Companion panel needs a landscape source with upper matte")
    return {"photo":photo, "identity":identity, "regions":regions,
            "start": start, "duration": duration, "rate": rate, "width":w, "height":h,
            "base":",".join(prefix), "events":events, "captions":cap, "media":media}


@contextmanager
def workspace(p, parent=None):
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        work = Path(tmp)
        if p["photo"]:
            shutil.copyfile(p["photo"], work / ("photo" + p["photo"].suffix.lower()))
        if p["events"] or p["identity"]:
            shutil.copyfile(ASSETS / "DejaVuSans.ttf", work / "DejaVuSans.ttf")
            template = (ASSETS / "captions.ass").read_text(encoding="utf-8").rstrip()
            for name, lines in [("cues.ass", p["events"]), ("identity.ass", p["identity"])]:
                (work / name).write_text(template+"\n"+"\n".join(lines)+"\n", encoding="utf-8")
        yield work


def input_args(path, start, duration):
    return [*ffmpeg(), "-ss", f"{start:.9f}", "-t", f"{duration+0.5:.9f}", "-i", str(Path(path).resolve()),
            "-t", f"{duration:.9f}"]


def source_video(p, with_captions=True, with_brand=True):
    graph = p["base"]
    if p["photo"] and with_brand:
        size = 2 * round(p["width"] * 0.25 / 2)
        x, y = 2 * round(p["width"] * .1 / 2), 2 * round(p["height"] * .15 / 2)
        ext = p["photo"].suffix.lower()
        graph += (f"[footage];movie=filename=photo{ext}:format_name=image2,"
                  f"scale={size}:{size}:force_original_aspect_ratio=decrease,setsar=1[photo];"
                  f"[footage][photo]overlay={x}:{y}:eof_action=repeat")
    if p["identity"] and with_brand:
        graph += ",ass=identity.ass:fontsdir=."
    if p["events"] and with_captions:
        graph += ",ass=cues.ass:fontsdir=."
    return graph


def render(source, recipe, output):
    """Render to a new MP4. The caller owns job lifecycle and file-version creation."""
    src, dest = Path(source).resolve(), Path(output).resolve()
    if dest.suffix.lower() != ".mp4" or dest.exists():
        raise ValueError("Choose a new MP4 destination")
    if recipe.get("source_sha256") and digest(src) != recipe["source_sha256"].lower():
        raise ValueError("Source hash differs from recipe")
    p = plan(src, recipe)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with workspace(p, dest.parent) as tmp:
        run([*input_args(src,p["start"],p["duration"]), "-map","0:v:0","-map","0:a:0",
             "-vf", source_video(p), "-af","aresample=48000:async=1:first_pts=0",
             "-c:v","libx264","-pix_fmt","yuv420p","-crf","18","-preset","veryfast","-threads","2",
             "-fps_mode","cfr","-c:a","aac","-b:a","192k","-movflags","+faststart","result.mp4"],tmp)
        # Publish only a complete, new result. Hard links supported by NTFS.
        os.link(tmp / "result.mp4", dest)
    return dest


def gray_frames(path, start, duration, filters, size, tmp):
    w,h = size
    command = input_args(path,start,duration)
    raw = run([*command,"-map","0:v:0","-an","-vf",filters+f",scale={w}:{h}:flags=area,format=gray",
               "-fps_mode","passthrough","-f","rawvideo","-threads","1","pipe:1"], tmp)
    stride = w*h
    if not raw or len(raw) % stride:
        raise ValueError("Incomplete frame signature stream")
    return [raw[i:i+stride] for i in range(0,len(raw),stride)]


def pcm(path, start, duration, reference):
    rate = 3000
    chain = (["aresample=48000:async=1:first_pts=0"] if reference else []) + [f"aresample={rate}"]
    raw = run([*input_args(path,start,duration),"-map","0:a:0","-vn","-af",",".join(chain),
               "-ac","2","-ar",str(rate),"-f","s16le","pipe:1"])
    data = array("h")
    data.frombytes(raw)
    if sys.byteorder != "little":
        data.byteswap()
    return data


def sound_alignment(src, out, p):
    # Compare both channels of every quarter-second, including onset and tail. Small AAC
    # quantization differences are expected. Local outages and timeline drift fail closed.
    ref = pcm(src,p["start"],p["duration"],True)
    observed = pcm(out,0,p["duration"],False)
    length = min(len(ref),len(observed))
    mismatches, informative, coefficients = [], 0, []
    for offset in range(0,length,1500):
        a, b = ref[offset:min(offset+1500,length)], observed[offset:min(offset+1500,length)]
        if len(a)<120:
            continue
        aa = sum(x*x for x in a)
        bb = sum(y*y for y in b)
        if max(aa,bb)/len(a) < 20**2:
            continue
        informative += 1
        corr = sum(x*y for x,y in zip(a,b))/math.sqrt(aa*bb) if aa and bb else 0
        coefficients.append(corr)
        gain = math.sqrt(bb/aa) if aa else 1000
        if corr < 0.83 or not (0.74<=gain<=1.35):
            mismatches.append(round(offset/6000,3))
    duration_gap = abs(len(ref)-len(observed))/6000
    passed = bool(informative and not mismatches and duration_gap < 0.055)
    return passed, {"informative_250ms_windows":informative,"lowest_waveform_correlation":round(min(coefficients,default=0),4),
                    "failed_window_starts_s":mismatches[:24], "failed_count":len(mismatches),
                    "end_difference_s":round(duration_gap,4)}


def picture_alignment(src,out,p,tmp):
    # Compare all frames, independent of compressed bitstream or scene deduplication.
    # Include local regions, because vertical mattes can dominate whole-frame averages.
    size = (36,64)
    ref = gray_frames(src,p["start"],p["duration"],source_video(p),size,tmp)
    got = gray_frames(out,0,p["duration"],"null",size,tmp)
    bad,unexpected_black,unexpected_freeze = [],[],[]
    prev,prev_expected = None,None
    for i,(expected,actual) in enumerate(zip(ref,got)):
        differences = bytes(abs(x-y) for x,y in zip(expected,actual))
        mean = sum(differences)/len(differences)
        # Exceeding regional threshold requires 3% of the sample to disagree.
        if mean > 4.0 or sum(x>17 for x in differences) > len(differences)*0.03:
            bad.append(i)
        if max(actual) < 12 and max(expected) > 40:
            unexpected_black.append(i)
        if prev is not None and actual == prev and sum(abs(x-y) for x,y in zip(expected,prev_expected))/len(actual)>1.4:
            unexpected_freeze.append(i)
        prev,prev_expected = actual,expected
    fps=float(p["rate"])
    def stamp(indices):
        return [round(i/fps,3) for i in indices[:16]]
    return not (bad or unexpected_black or unexpected_freeze) and len(ref)==len(got), {
        "compared_frames":min(len(ref),len(got)),"expected_frames":len(ref),"observed_frames":len(got),
        "mismatched_count":len(bad),"mismatch_times_s":stamp(bad),"new_black_frames_s":stamp(unexpected_black),
        "unexpected_held_frames_s":stamp(unexpected_freeze),"reference":"source cut at 1× with recipe framing and cues"}


def caption_proof(src,out,p,tmp):
    if not p["events"]:
        return True, {"authored_cues":0,"scope":"No added cues. Readability of any words in the source needs audiovisual review."}
    rate=float(p["rate"])
    ids = set()
    for cue in p["captions"]:
        # ASS events use centiseconds. FFmpeg presents frame i at i/fps.
        first = math.ceil(round(cue["start"]*100) * rate / 100 - 1e-8)
        last = math.ceil(round(cue["end"]*100) * rate / 100 - 1e-8) - 1
        last = min(last, round(p["duration"]*rate)-1)
        if first > last:
            return False, {"reason":"An intended cue has no displayed frame", "start_s":cue["start"]}
        ids.update((first, (first+last)//2, last))
    ids = sorted(ids)
    select = "select='" + "+".join(f"eq(n,{idx})" for idx in ids) + "'"
    size=(270,480)
    # Select AFTER composition so ASS still sees the original timing.
    span = min(p["duration"], (ids[-1]+2)/rate)
    clean=gray_frames(src,p["start"],span,source_video(p,False)+","+select,size,tmp)
    intended=gray_frames(src,p["start"],span,source_video(p)+","+select,size,tmp)
    actual=gray_frames(out,0,span,select,size,tmp)
    samples=[]
    for idx,ref,exp,got in zip(ids,clean,intended,actual):
        pixels=[j for j in range(len(exp)) if abs(ref[j]-exp[j])>28]
        recovered=sum(abs(got[j]-exp[j])<abs(got[j]-ref[j]) for j in pixels)/max(1,len(pixels))
        xs=[j%size[0] for j in pixels]
        ys=[j//size[0] for j in pixels]
        box=[min(xs),min(ys),max(xs),max(ys)] if pixels else None
        safe=bool(box and box[0]>=8 and box[2]<=size[0]-12 and box[1]>=24 and box[3]<=size[1]-70)
        samples.append({"time_s":round(idx/rate,3),"ink_pixels":len(pixels),"mask_recovery":round(recovered,4),
                        "bounds_on_270x480":box,"passed":len(pixels)>=12 and recovered>=0.85 and safe})
    return len(samples)==len(ids) and all(s["passed"] for s in samples), {
        "authored_cues":len(p["captions"]),"samples":samples,
        "scope":"First, middle and final intended frames per cue, including measured glyph bounds. Wording and readability require editorial playback."}


def brand_proof(src, out, p, tmp):
    if not p["regions"]:
        return True, {"required_elements":[]}
    size=(270,480)
    # Each expected element must leave independently detectable pixels in its own region.
    select=",select='eq(n,0)'"
    span = min(p["duration"], 2 / float(p["rate"]))
    clean=gray_frames(src,p["start"],span,source_video(p,with_brand=False)+select,size,tmp)[0]
    intended=gray_frames(src,p["start"],span,source_video(p)+select,size,tmp)[0]
    actual=gray_frames(out,0,span,"null"+select,size,tmp)[0]
    results={}
    for name,(left,top,right,bottom) in p["regions"].items():
        pixels=[y*size[0]+x for y in range(int(top*size[1]),int(bottom*size[1]))
                for x in range(int(left*size[0]),int(right*size[0]))]
        mask=[j for j in pixels if abs(clean[j]-intended[j])>28]
        recovered=sum(abs(actual[j]-intended[j]) < abs(actual[j]-clean[j]) for j in mask)/max(1,len(mask))
        results[name]={"changed_pixels":len(mask),"mask_recovery":round(recovered,4),
                       "passed":len(mask)>=12 and recovered>=.85}
    return all(e["passed"] for e in results.values()), {"elements":results,"sample_frame":0,
                 "companion_sha256":digest(p["photo"]) if p["photo"] else None}


def review(source, recipe, output):
    """Review physical bytes. Failure or missing evidence always yields passed=False."""
    src,out=Path(source).resolve(),Path(output).resolve()
    report={"passed":False,"sha256":None,"needs_av_review":True,"checks":[],
            "recipe_sha256":hashlib.sha256(json.dumps(recipe,sort_keys=True,ensure_ascii=False).encode()).hexdigest(),
            "intentional_transformations":["Continuous source-speed excerpt",recipe.get("layout","fit")+" framing",
                                           f"{len(recipe.get('captions',[]))} authored caption cues"]}
    def check(name,passed,evidence):
        report["checks"].append({"name":name,"passed":bool(passed),"evidence":evidence})
    try:
        report["sha256"]=digest(out)
        report["source_sha256"]=digest(src)
        check("Source identity",not recipe.get("source_sha256") or report["source_sha256"]==recipe["source_sha256"].lower(),
              {"sha256":report["source_sha256"],"pinned_in_recipe":bool(recipe.get("source_sha256"))})
        p=plan(src,recipe)
        if p["photo"]:
            report["intentional_transformations"].append("Pinned companion photograph in the upper matte")
        if p["identity"]:
            report["intentional_transformations"].append("Persistent campaign text")
        report["engine"]=run(["ffmpeg","-version"]).decode().splitlines()[0]
        report["font_sha256"]=digest(ASSETS/"DejaVuSans.ttf") if p["events"] or p["identity"] else None
        tracks=streams(probe(out))
        v,a=tracks["video"],tracks["audio"]
        rate=float(p["rate"])
        expected=p["duration"]
        tolerance=max(0.045,1.1/rate)
        times=[float(s.get("duration",-1)) for s in (v,a)]
        zeros=[float(s.get("start_time",-99)) for s in (v,a)]
        format_ok=(v.get("codec_name")=="h264" and a.get("codec_name")=="aac"
                   and (v.get("width"),v.get("height"))==(p["width"],p["height"])
                   and Fraction(v.get("avg_frame_rate","0"))==p["rate"] and v.get("pix_fmt")=="yuv420p"
                   and all(abs(t-expected)<=tolerance for t in times)
                   and all(abs(t)<=tolerance for t in zeros) and abs(times[0]-times[1])<=tolerance)
        check("Container, dimensions, rate and AV boundaries",format_ok,{"size":[v.get("width"),v.get("height")],
              "codecs":[v.get("codec_name"),a.get("codec_name")],"pixel_format":v.get("pix_fmt"),"fps":v.get("avg_frame_rate"),
              "expected_duration_s":expected,"video_audio_duration_s":times,"stream_starts_s":zeros,"tolerance_s":tolerance})
        run([*ffmpeg(),"-i",out,"-map","0:v:0","-map","0:a:0","-f","null","-"])
        check("Complete picture and sound decode",True,{"mode":"ffmpeg -xerror through EOF"})
        with workspace(p) as tmp:
            for name,fn,args in [("Source-aligned audio and sync",sound_alignment,(src,out,p)),
                                 ("Source-aligned picture, repeats, freezes and blacks",picture_alignment,(src,out,p,tmp)),
                                 ("Burned-in caption evidence",caption_proof,(src,out,p,tmp)),
                                 ("Campaign artwork, header and disclosure",brand_proof,(src,out,p,tmp))]:
                check(name,*fn(*args))
        check("Reviewed bytes stable",report["sha256"]==digest(out) and report["source_sha256"]==digest(src),
              {"output_sha256":report["sha256"]})
        report["passed"]=all(record["passed"] for record in report["checks"])
    except (OSError,ValueError,KeyError,ArithmeticError,subprocess.SubprocessError) as exc:
        check("Technical review incomplete",False,str(exc))
    return report
