"""Frame- and sample-mapped private timeline renderer. Python stdlib plus FFmpeg/libass."""
from array import array
from fractions import Fraction
from pathlib import Path
import hashlib
import json
import math
import os
import shutil
import subprocess
import tempfile

import engine


AUDIO_RATE = 48000
# A 2 ms raised-cosine ramp on each side of an audio cut avoids a hard
# amplitude jump. No samples are overlapped, shifted or time-stretched.
RAMP_SAMPLES = 96


def timeline(sources, recipe):
    """Validate the authorized edit and materialize half-open output frame intervals."""
    rate = Fraction(str(recipe.get("fps", 30)))
    w, h = recipe.get("width", 1080), recipe.get("height", 1920)
    if not 1 <= rate <= 60 or any(type(n) is not int or not 144 <= n <= 4096 or n%2 for n in (w,h)):
        raise ValueError("Unsupported frame rate or output dimensions")
    sequence = recipe.get("segments") or []
    if (not sequence or recipe.get("speed", 1) != 1
            or recipe.get("loop") or recipe.get("replay") or recipe.get("remove_silence")):
        raise ValueError("A source-speed timeline needs at least one segment")
    clock = recipe.get("timeline_clock", "frame-v1")
    if clock not in ("frame-v1", "sample-v2"):
        raise ValueError("Unknown timeline clock")
    registry, history, result = {}, {}, []
    cursor = 0
    elapsed = Fraction(0)
    for entry in sequence:
        source_id = entry["source_id"]
        if source_id not in sources:
            raise ValueError(f"Source {source_id} is missing from the authorized asset map")
        path = Path(sources[source_id]).resolve()
        if path not in registry:
            registry[path] = (engine.digest(path), engine.probe(path))
        sha, info = registry[path]
        if entry.get("source_sha256") != sha:
            raise ValueError(f"Source fingerprint mismatch for {source_id}")
        left, right = float(entry["start"]), float(entry["end"])
        if not (0 <= left < right <= float(info["format"]["duration"]) + 0.5/float(rate)):
            raise ValueError(f"Unavailable source interval for {source_id}")
        if entry.get("speed",1) != 1 or any(entry.get(k) for k in ("loop","replay","remove_silence")):
            raise ValueError("This timeline supports 1× source speed and disjoint passages")
        prior = history.setdefault(sha, [])
        if any(left < b-1e-7 and a < right-1e-7 for a,b in prior):
            raise ValueError(f"Repeated source interval for {source_id}")
        reason = recipe.get("order_reason")
        if prior and left < prior[-1][1]-1e-7 and not (recipe.get("allow_reorder") is True
                and isinstance(reason, str) and reason.strip()):
            raise ValueError("A change of source chronology needs explicit permission and its editorial reason")
        prior.append((left,right))
        # Legacy recipes keep their original, per-passage frame rounding. New
        # edits snap each cumulative boundary once, so rounding cannot compound.
        timing = {}
        if clock == "sample-v2":
            first_sample = round(elapsed*AUDIO_RATE)
            elapsed += Fraction(str(right)) - Fraction(str(left))
            end_sample = round(elapsed*AUDIO_RATE)
            timing.update(from_sample=first_sample, to_sample=end_sample,
                          audio_start=first_sample/AUDIO_RATE, audio_end=end_sample/AUDIO_RATE)
            frame_count = round(elapsed*rate)-cursor
        else:
            frame_count = round((right-left)*float(rate))
        if frame_count < 1:
            raise ValueError("Segment is shorter than one output frame")
        audio = entry.get("audio","original")
        if audio not in {"original","silence"} or (audio=="original" and not engine.streams(info)["audio"]):
            raise ValueError(f"Select original sound or explicitly declared silence for {source_id}")
        start, end = cursor/float(rate), (cursor+frame_count)/float(rate)
        for name, expected in (("output_start",start),("output_end",end)):
            if name in entry and abs(float(entry[name])-expected)>0.50001/float(rate):
                raise ValueError(f"Stale {name} for {source_id}")
        derived = {"from_sample","to_sample","audio_start","audio_end","join_audio","video_start","video_end"}
        clean_entry = {k:v for k,v in entry.items() if k not in derived}
        result.append({**clean_entry,"start":left,"end":right,"audio":audio,**timing,"output_start":start,"output_end":end,
                       "from_frame":cursor,"to_frame":cursor+frame_count})
        cursor += frame_count
    actual = "continuous" if len(result)==1 else "same_source" if len(history)==1 else "multi_source"
    if recipe.get("structure", actual) != actual or actual not in recipe.get("edit_permissions",["continuous"]):
        raise ValueError(f"The campaign does not authorize this {actual} edit")
    duration = cursor/float(rate)
    lengths = [duration] + ([float(elapsed)] if clock == "sample-v2" else [])
    if not all(float(recipe.get("min_duration",0))-1e-6 <= length <= min(180.01,float(recipe.get("max_duration",180.01)))+1e-6 for length in lengths):
        raise ValueError("Assembled duration violates campaign limits")
    if clock == "sample-v2":
        for i,s in enumerate(result):
            adjacent = (i > 0 and result[i-1]["source_sha256"] == s["source_sha256"]
                        and abs(result[i-1]["end"] - s["start"]) < 1e-7)
            continuous = adjacent and result[i-1]["audio"] == s["audio"]
            s["join_audio"] = "start" if i == 0 else "continuous" if continuous else "cut"
            # A continuous reframe must sample the *same* video grid across the
            # join. Seeking independently to an off-grid crop change can skip a
            # frame and duplicate its neighbour. Never cross an actual source cut.
            if not adjacent:
                origin = s
            s["video_start"] = origin["start"] + float((s["from_frame"]-origin["from_frame"])/rate)
            if adjacent:
                result[i-1]["video_end"] = s["video_start"]
            s["video_end"] = s["end"]
    return result


def segment_plan(src, seg, recipe):
    """Keep the legacy fit/crop and pinned artwork rules in the new compositor."""
    rate = Fraction(str(recipe.get("fps",30)))
    width,height = recipe.get("width",1080),recipe.get("height",1920)
    duration = seg["output_end"]-seg["output_start"]
    style = {k:seg.get(k,recipe.get(k)) for k in ("companion","header","disclosure","disclosure_position","layout")}
    style["layout"] = style["layout"] or "fit"
    if style["layout"] not in {"fit","crop","soft"}:
        raise ValueError("Unknown layout")
    photo,identity,regions = engine.brand_assets(src,style,duration,width,height)
    prefix = []
    if recipe.get("timeline_clock") == "sample-v2":
        # Limit the actual source interval before frame conversion. Allow the
        # last in-range frame to cover a fractional frame, never the next shot.
        prefix += [f"trim=end={seg['video_end']-seg['video_start']:.9f}",
                   f"fps={rate}:start_time=0:round=down", "tpad=stop_mode=clone:stop=1"]
    else:
        prefix.append(f"fps={rate}:start_time=0")
    prefix += ["scale=trunc(iw*sar/2)*2:ih","setsar=1"]
    crop = seg.get("crop")
    if crop is not None:
        if not isinstance(crop,(list,tuple)) or len(crop)!=4 or any(type(v) is not int or v<0 for v in crop):
            raise ValueError("Crops use [left, top, width, height] integer pixels")
        x,y,w,h = crop
        stream = engine.streams(engine.probe(src))["video"]
        display_w,display_h = int(stream["width"]),int(stream["height"])
        rotation = next((m.get("rotation",0) for m in stream.get("side_data_list",[]) if "rotation" in m),0)
        if abs(rotation)%180 == 90:
            display_w,display_h=display_h,display_w
        if min(w,h)<2 or x+w>display_w or y+h>display_h:
            raise ValueError("Crop extends beyond the displayed source")
        prefix.append(f"crop={w}:{h}:{x}:{y}:exact=1")
    if style["layout"]=="crop":
        x=max(0,min(1,float(seg.get("anchor",.5))))
        prefix += [f"scale={width}:{height}:force_original_aspect_ratio=increase:force_divisible_by=2",f"crop={width}:{height}:(iw-ow)*{x}:(ih-oh)/2"]
    elif style["layout"]=="soft":
        i=seg['from_frame']
        prefix += [f"split=2[back{i}][front{i}];[back{i}]scale={width//4}:{height//4}:force_original_aspect_ratio=increase:force_divisible_by=2,crop={width//4}:{height//4},boxblur=12:2,eq=brightness=-0.16:saturation=0.75,scale={width}:{height}[blur{i}];[front{i}]scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2[main{i}];[blur{i}][main{i}]overlay=(W-w)/2:(H-h)/2:shortest=1"]
    else:
        prefix += [f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2",
                   f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2"]
    prefix += ["setsar=1","format=yuv420p",f"trim=end_frame={seg['to_frame']-seg['from_frame']}",
               f"settb={rate.denominator}/{rate.numerator}","setpts=N"]
    return {"photo":photo,"identity":identity,"regions":regions,"base":",".join(prefix),
            "events":[],"width":width,"height":height,"duration":duration,"rate":rate,
            "start":seg["video_start"] if recipe.get("timeline_clock")=="sample-v2" else seg["start"]}


def prepare(tmp,sources,segments,recipe):
    import captions
    shutil.copyfile(engine.ASSETS/"DejaVuSans.ttf",tmp/"DejaVuSans.ttf")
    captions.write_ass(recipe,tmp/"captions.ass")
    captions.write_srt(recipe,tmp/"captions.srt")
    for omit,name in (("captions","no_spoken.ass"),("editorial_cues","no_editorial.ass")):
        captions.write_ass({**recipe,omit:[]},tmp/name)
    plans=[]
    template=(engine.ASSETS/"captions.ass").read_text(encoding="utf-8").rstrip()
    for i,seg in enumerate(segments):
        src=Path(sources[seg["source_id"]]).resolve()
        p=segment_plan(src,seg,recipe)
        p.update(src=src,i=i)
        if p["identity"]:
            (tmp/f"identity{i}.ass").write_text(template+"\n"+"\n".join(p["identity"])+"\n",encoding="utf-8")
        if p["photo"]:
            shutil.copyfile(p["photo"],tmp/f"photo{i}{p['photo'].suffix.lower()}")
        plans.append(p)
    return plans


def video_part(p,brand=True):
    graph=p["base"]
    i=p["i"]
    if brand and p["photo"]:
        size=2*round(p["width"]*.25/2)
        x,y=2*round(p["width"]*.1/2),2*round(p["height"]*.15/2)
        graph+=(f"[foot{i}];movie=filename=photo{i}{p['photo'].suffix.lower()}:format_name=image2,"
                f"scale={size}:{size}:force_original_aspect_ratio=decrease,setsar=1[pic{i}];"
                f"[foot{i}][pic{i}]overlay={x}:{y}:eof_action=repeat")
    if brand and p["identity"]:
        graph+=f",ass=identity{i}.ass:fontsdir=."
    return graph


def audio_runs(segments):
    """Use one decoder across adjacent cuts of the same recording, even for reframes."""
    runs = {}
    for i,s in enumerate(segments):
        if s["join_audio"] != "continuous":
            first = i
        runs[first] = i
    return runs


def audio_part(i, last, segments, reader):
    s = segments[i]
    count = segments[last]["to_sample"] - s["from_sample"]
    if s["audio"] == "silence":
        graph = "anullsrc=r=48000:cl=stereo"
    else:
        graph = f"[{reader}:a:0]aresample=48000:async=1:first_pts=0,aformat=channel_layouts=stereo"
    graph += f",apad=whole_len={count},atrim=end_sample={count},asettb=1/48000,asetpts=N"
    if s["audio"] == "original":
        fade = min(RAMP_SAMPLES, count//2)
        if i:
            graph += f",afade=t=in:ss=0:ns={fade}:curve=hsin"
        if last < len(segments)-1:
            graph += f",afade=t=out:ss={count-fade}:ns={fade}:curve=hsin"
    return graph + f"[a{i}]"


def encode(plans,segments,tmp):
    rate=plans[0]["rate"]
    args=engine.ffmpeg()+["-filter_complex_threads","1"]
    graph,labels=[],[]
    runs = audio_runs(segments) if "from_sample" in segments[0] else {}
    extra_audio = []
    for p,s in zip(plans,segments):
        i=p["i"]
        duration = p["duration"]
        if i in runs and s["audio"] == "original":
            duration = max(duration, segments[runs[i]]["audio_end"]-s["audio_start"])
        args+=["-threads","2","-ss",f"{p['start']:.9f}","-t",f"{duration+.5:.9f}","-i",p["src"]]
        graph.append(f"[{i}:v:0]"+video_part(p)+f"[v{i}]")
        if runs:
            labels.append(f"[v{i}]")
            if i in runs:
                reader = i
                # Re-entering original sound mid-shot after an explicit mute:
                # the reframe is quantized, but the audio in-point must not be.
                if s["audio"] == "original" and abs(p["start"]-s["start"])>1e-7:
                    reader = len(plans)+len(extra_audio)
                    extra_audio.append(["-threads","2","-ss",f"{s['start']:.9f}","-t",
                                        f"{duration+.5:.9f}","-i",p["src"]])
                graph.append(audio_part(i,runs[i],segments,reader))
            continue
        sample_count=round(s["output_end"]*48000)-round(s["output_start"]*48000)
        if s["audio"]=="silence":
            audio="anullsrc=r=48000:cl=stereo"
        else:
            audio=f"[{i}:a:0]aresample=48000:async=1:first_pts=0,aformat=channel_layouts=stereo"
        graph.append(audio+f",apad=whole_len={sample_count},atrim=end_sample={sample_count},asetpts=N/SR/TB[a{i}]")
        labels.extend((f"[v{i}]",f"[a{i}]"))
    if runs:
        for extra in extra_audio:
            args.extend(extra)
        # A combined A/V concat pads the shorter audio at each video boundary.
        # Concatenate each track separately and regenerate PTS from its own clock.
        graph.append("".join(labels)+f"concat=n={len(plans)}:v=1:a=0[sequence]")
        graph.append("".join(f"[a{i}]" for i in runs)+f"concat=n={len(runs)}:v=0:a=1,asettb=1/48000,asetpts=N[sound]")
    else:
        graph.append("".join(labels)+f"concat=n={len(plans)}:v=1:a=1[sequence][sound]")
    graph.append(f"[sequence]settb={rate.denominator}/{rate.numerator},setpts=N,"
                 "ass=captions.ass:fontsdir=.[picture]")
    graph_path = tmp/"encode.ffgraph"
    graph_path.write_text(";\n".join(graph),encoding="utf-8")
    engine.run([*args,"-filter_complex_script",graph_path,"-map","[picture]","-map","[sound]",
                "-threads","2","-c:v","libx264","-crf","18","-preset","veryfast","-pix_fmt","yuv420p",
                "-r",str(rate),"-fps_mode","cfr","-c:a","aac","-b:a","192k","-movflags","+faststart","result.mp4"],tmp)


def publish_new(source, target):
    # Windows rename is atomic on the same volume and refuses an existing destination.
    # This also works on Windows filesystems without hard-link support.
    if os.name == "nt":
        os.rename(source, target)
    else:
        os.link(source, target)


def render(sources,recipe,output):
    dest=Path(output).resolve()
    if dest.suffix.lower()!=".mp4" or dest.exists():
        raise ValueError("Choose a fresh .mp4 destination")
    items=timeline(sources,recipe)
    dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as d:
        tmp=Path(d)
        plans=prepare(tmp,sources,items,recipe)
        encode(plans,items,tmp)
        # The job's MP4 appears only after both editable companions are available.
        for name in ("captions.ass","captions.srt"):
            companion = dest.parent/name
            try:
                publish_new(tmp/name,companion)
            except FileExistsError:
                if engine.digest(companion) != engine.digest(tmp/name):
                    raise ValueError("This folder contains subtitles for another cut. Choose a new job version.")
        publish_new(tmp/"result.mp4",dest)
    return dest


def expected_frames(p,s,tmp,size,indices=None,ass="captions.ass",brand=True):
    # Render this source interval independently at its mapped global caption time.
    # The reference never reads frames from the assembled export.
    g=video_part(p,brand)
    g+=f",settb={p['rate'].denominator}/{p['rate'].numerator},setpts=N+{s['from_frame']}"
    g+=f",ass={ass}:fontsdir=.,setpts=PTS-STARTPTS"
    if indices is not None:
        g+=","+selection([i-s["from_frame"] for i in indices])
    return engine.gray_frames(p["src"],p["start"],p["duration"],g,size,tmp)


def selection(indices):
    return "select='" + "+".join(f"eq(n,{i})" for i in indices) + "'"


def mismatches(ref,got):
    if len(ref)!=len(got):
        return list(range(min(len(ref),len(got)),max(len(ref),len(got))))
    bad=[]
    for i,(a,b) in enumerate(zip(ref,got)):
        diff=[abs(x-y) for x,y in zip(a,b)]
        if sum(diff)>4*len(diff) or sum(d>17 for d in diff)>.03*len(diff):
            bad.append(i)
    return bad


def audio_check(p,s,output_pcm):
    rate=3000
    at=s.get("audio_start",s["output_start"])
    end=s.get("audio_end",s["output_end"])
    a=round(at*rate)*2
    b=round(end*rate)*2
    got=output_pcm[a:b]
    expected=(engine.pcm(p["src"],s["start"],end-at,True) if s["audio"]=="original"
              else array("h",[0])*(b-a))
    count=min(len(expected),len(got))
    failed=[]; informative=0; low=1.0
    for j in range(0,count,1500):
        ref,actual=expected[j:min(j+1500,count)],got[j:min(j+1500,count)]
        if len(ref)<50:
            continue
        aa=sum(x*x for x in ref); bb=sum(x*x for x in actual)
        if max(aa,bb)<len(ref)*24**2:
            continue
        informative+=1
        # AAC and the muxer's resampling phase can differ by a fraction of a sample
        # at an independent splice. Test only the adjacent 1/3000 s on either side.
        correlations=[]
        for shift in (-2,0,2):
            left=ref[max(0,-shift):len(ref)-max(0,shift)]
            right=actual[max(0,shift):len(actual)-max(0,-shift)]
            norm=math.sqrt(sum(x*x for x in left)*sum(y*y for y in right))
            correlations.append(sum(x*y for x,y in zip(left,right))/norm if norm else 0)
        corr=max(correlations); low=min(low,corr)
        if corr<.80 or not aa or not .72<=math.sqrt(bb/aa)<=1.38:
            failed.append(round(at+j/6000,3))
    # A 250 ms correlation can conceal brief dead air at a cut. Check the
    # first and last 16 ms independently, clear of the intentional 2 ms ramps.
    outages=[]
    if "from_sample" in s and s["audio"]=="original":
        for j in sorted({18,count-114}):
            if j<0 or j+96>count:
                continue
            ref,actual=expected[j:j+96],got[j:j+96]
            aa=sum(x*x for x in ref)
            if aa>len(ref)*60**2 and sum(x*x for x in actual)<aa*.16:
                outages.append(round(at+j/6000,4))
    gap=abs(len(expected)-len(got))/6000
    tolerance=.002 if "from_sample" in s else .045
    return {"passed":not failed and not outages and gap<=tolerance and count>0,"source":s["source_id"],"treatment":s["audio"],
            "boundary_dropouts_s":outages,
            "informative_windows":informative,"min_correlation":round(low,4),"mismatch_times_s":failed[:16],
            "length_gap_s":round(gap,4),"silent_reference":informative==0}


def cue_indices(cues,rate,limit,joins,reveal=False,pulse=False):
    markers={}
    for j,c in enumerate(cues):
        delayed = reveal or (c.get("reveal_final") and len(c.get("words",[]))==1)
        visible_start = c["words"][0]["start"] if delayed and c.get("words") else c["start"]
        first=math.ceil(round(float(visible_start)*100)*rate/100 - 1e-7)
        last=min(limit-1,math.ceil(round(float(c["end"])*100)*rate/100 - 1e-7)-1)
        if not (0<=first<=last<limit):
            raise ValueError("A cue falls outside the assembled frame range")
        indices={first,(first+last)//2,last}|{k for b in joins for k in (b-1,b) if first<=k<=last}
        for word in c.get("words",[]):
            mark=math.ceil(round(float(word["start"])*100)*rate/100 - 1e-7)
            if first<=mark<=last:
                indices.add(mark)
                if (reveal or c.get("reveal_final")) and mark-1>=first: indices.add(mark-1)
                if pulse:
                    active_end = math.ceil(round(float(word["end"])*100)*rate/100 - 1e-7)-1
                    settled = math.ceil((round(float(word["start"])*100)+14)*rate/100 - 1e-7)
                    indices.add(max(mark,min(settled,active_end,last)))
        for i in indices: markers[i]=j
    return markers


def source_viewport(p,s,size):
    """Output-space bounding rectangle for the visible moving source."""
    media = engine.streams(engine.probe(p["src"]))["video"]
    w,h = int(media["width"]),int(media["height"])
    if s.get("crop"):
        w,h=s["crop"][2:]
    else:
        sar=media.get("sample_aspect_ratio","1:1")
        if sar and sar not in ("N/A","0:1"):
            w*=float(Fraction(sar.replace(":","/")))
        for side in media.get("side_data_list",[]):
            if abs(int(side.get("rotation",0)))%180==90:
                w,h=h,w
    if s.get("layout","fit")=="crop":
        return [0,0,size[0],size[1]]
    factor=min(p["width"]/w,p["height"]/h)
    dx=(p["width"]-factor*w)/p["width"]*size[0]/2
    dy=(p["height"]-factor*h)/p["height"]*size[1]/2
    return [math.floor(dx),math.floor(dy),math.ceil(size[0]-dx),math.ceil(size[1]-dy)]


def caption_checks(output,plans,segments,recipe,tmp):
    rate=float(plans[0]["rate"])
    size=(270,480)
    limit=segments[-1]["to_frame"]; joins=[s["from_frame"] for s in segments[1:]]
    results=[]
    for key,ass in (("captions","no_spoken.ass"),("editorial_cues","no_editorial.ass")):
        cues=recipe.get(key,[])
        motion = (recipe.get("caption_settings") or {}).get("motion")
        reveal = motion=="reveal" if motion else recipe.get("caption_style")=="reveal"
        markers=cue_indices(cues,rate,limit,joins,key=="captions" and reveal,key=="captions" and motion=="pulse")
        checks=[]
        for p,s in zip(plans,segments):
            ids=sorted(i for i in markers if s["from_frame"]<=i<s["to_frame"])
            if not ids: continue
            viewport=source_viewport(p,s,size)
            intended=expected_frames(p,s,tmp,size,ids)
            base=expected_frames(p,s,tmp,size,ids,ass=ass)
            exported=engine.gray_frames(output,0,segments[-1]["output_end"],selection(ids),size,tmp)
            if any(len(v)!=len(ids) for v in (intended,base,exported)):
                raise ValueError("Some caption proof frames could not be decoded")
            for frame,a,b,g in zip(ids,base,intended,exported):
                pix=[j for j,(x,y) in enumerate(zip(a,b)) if abs(x-y)>25]
                frac=sum(abs(g[j]-b[j])<abs(g[j]-a[j]) for j in pix)/max(1,len(pix))
                coords=[(j%size[0],j//size[0]) for j in pix]
                box=([min(x for x,y in coords),min(y for x,y in coords),
                      max(x for x,y in coords),max(y for x,y in coords)] if coords else [])
                safe=bool(box and box[0]>=7 and box[2]<=size[0]-10 and box[1]>=11 and box[3]<=size[1]-60)
                levels=sorted(g[y*size[0]+x] for y in range(box[1],box[3]+1)
                              for x in range(box[0],box[2]+1)) if box else []
                contrast=(levels[int((len(levels)-1)*.97)]-levels[int((len(levels)-1)*.03)]) if levels else 0
                protected=s.get("protected_regions",[])
                obstacles=[]
                for region in protected:
                    x0,y0,x1,y1=region["bounds_1080x1920"]
                    if not (0<=x0<x1<=1080 and 0<=y0<y1<=1920):
                        raise ValueError("Invalid protected display rectangle")
                    if any(x0<=4*x<x1 and y0<=4*y<y1 for x,y in coords):
                        obstacles.append(region.get("name","protected action"))
                over_picture=any(viewport[0]<=x<viewport[2] and viewport[1]<=y<viewport[3] for x,y in coords)
                # Also reject unexpected writing (e.g. a revealing word painted early).
                # Allow localized H.264 quantization noise outside the expected ink.
                caption_y = (238 if key=="editorial_cues" else
                             {"lower":1445,"upper":575,"middle":1040}[recipe.get("caption_position","lower")])
                extra=sum(abs(a[j]-b[j])<10 and abs(g[j]-b[j])>42
                          for y in range(max(0,int((caption_y-220)/4)),min(size[1],int((caption_y+25)/4)))
                          for j in range(y*size[0]+14,y*size[0]+size[0]-12))
                extra_ok = extra<=max(14,len(pix)*.08)
                checks.append({"frame":frame,"time_s":round(frame/rate,4),"cue":markers[frame],
                               "source":s["source_id"],"mask_recovery":round(frac,4),"ink_pixels":len(pix),
                               "bounds_on_270x480":box,"luma_3_to_97_span_8bit":contrast,
                               "source_picture_overlap":over_picture,"protected_region_conflicts":obstacles,
                               "unexpected_caption_region_pixels":extra,
                               "passed":len(pix)>=12 and frac>=.85 and safe and contrast>=55 and not obstacles and extra_ok})
        results.append({"track":key,"cues":len(cues),"samples":checks,"passed":all(c["passed"] for c in checks)})
    return results


def branding_checks(output,plans,segments,tmp):
    evidence=[]
    size=(270,480)
    for p,s in zip(plans,segments):
        if not p["regions"]: continue
        frame=s["from_frame"]
        clean=expected_frames(p,s,tmp,size,[frame],brand=False)[0]
        intended=expected_frames(p,s,tmp,size,[frame])[0]
        actual=engine.gray_frames(output,0,segments[-1]["output_end"],selection([frame]),size,tmp)[0]
        for name,(x0,y0,x1,y1) in p["regions"].items():
            mask=[y*size[0]+x for y in range(int(y0*size[1]),int(y1*size[1])) for x in range(int(x0*size[0]),int(x1*size[0]))
                  if abs(clean[y*size[0]+x]-intended[y*size[0]+x])>28]
            frac=sum(abs(actual[j]-intended[j])<abs(actual[j]-clean[j]) for j in mask)/max(1,len(mask))
            evidence.append({"element":name,"source":s["source_id"],"output_frame":frame,"pixels":len(mask),
                             "recovery":round(frac,4),"passed":len(mask)>=12 and frac>=.85})
    return evidence


def review(sources,recipe,output):
    """Hash and decode exactly what the reviewer downloads, with external subtitle loading disabled."""
    out=Path(output).resolve()
    checks=[]
    report={"passed":False,"needs_av_review":True,"sha256":None,"checks":checks,
            "recipe_sha256":hashlib.sha256(json.dumps(recipe,sort_keys=True,ensure_ascii=False).encode()).hexdigest()}
    def check(name,passed,evidence):
        checks.append({"name":name,"passed":bool(passed),"evidence":evidence})
    try:
        report["sha256"]=engine.digest(out)
        seq=timeline(sources,recipe)
        duration=seq[-1]["output_end"]; expected_count=seq[-1]["to_frame"]; fps=Fraction(str(recipe.get("fps",30)))
        audio_duration=seq[-1].get("audio_end",duration)
        report.update(timeline=seq,intentional_transformations=[f'{s["source_id"]} {s["start"]}–{s["end"]} s / 1× / {s["audio"]}' for s in seq],
                      engine=engine.run(["ffmpeg","-version"]).decode().splitlines()[0])
        if "from_sample" in seq[0]:
            cuts = [s["audio_start"] for s in seq if s["join_audio"]=="cut"]
            report["audio_clock"] = {"sample_rate":AUDIO_RATE,"samples":seq[-1]["to_sample"],
                                     "splice_times_s":cuts, "ramp_samples_per_original_side":RAMP_SAMPLES if cuts else 0,
                                     "max_boundary_av_delta_s":max(abs(s["output_end"]-s["audio_end"]) for s in seq)}
            if cuts:
                report["intentional_transformations"].append("2 ms ramps on original audio at discontinuous splices only")
        check("Source permissions, identity and nonrepeating intervals",True,{"files":{s["source_id"]:s["source_sha256"] for s in seq}})
        info=engine.probe(out); av=engine.streams(info); v,a=av["video"],av["audio"]
        vduration=float(v.get("duration",0)); aduration=float(a.get("duration",0))
        ok=(v.get("codec_name")=="h264" and a.get("codec_name")=="aac" and v.get("pix_fmt")=="yuv420p"
            and [v.get("width"),v.get("height")]==[recipe.get("width",1080),recipe.get("height",1920)]
            and Fraction(v["avg_frame_rate"])==fps and int(v.get("nb_frames",0))==expected_count
            and abs(vduration-duration)<=.5/float(fps) and abs(aduration-audio_duration)<=.045
            and max(abs(float(s.get("start_time",99))) for s in (v,a))<=.045
            and not any(s["codec_type"]=="subtitle" for s in info["streams"]))
        check("Plain-player video, audio, aspect, exact frame count",ok,{"video_frames":v.get("nb_frames"),"fps":str(fps),
              "duration_s":duration,"video_duration_s":vduration,"audio_duration_s":aduration,
              "streams":[s["codec_type"] for s in info["streams"]]})
        engine.run([*engine.ffmpeg(),"-i",out,"-map","0:v:0","-map","0:a:0","-sn","-f","null","-"])
        check("End-to-end decode",True,"Picture and sound decoded through EOF, subtitle streams disabled.")
        with tempfile.TemporaryDirectory() as d:
            tmp=Path(d); plans=prepare(tmp,sources,seq,recipe)
            sidecars={}
            for name in ("captions.ass","captions.srt"):
                expected=engine.digest(tmp/name); path=out.parent/name
                sidecars[name]={"sha256":expected,"matches":path.is_file() and engine.digest(path)==expected}
            check("Editable subtitles match burned recipe",all(v["matches"] for v in sidecars.values()),sidecars)
            actual=engine.gray_frames(out,0,duration,"null",(36,64),tmp)
            pcm=engine.pcm(out,0,audio_duration,False)
            pv=[]; audio=[]
            for p,s in zip(plans,seq):
                expected=expected_frames(p,s,tmp,(36,64))
                got=actual[s["from_frame"]:s["to_frame"]]
                bad=mismatches(expected,got)
                pv.append({"source":s["source_id"],"expected_frames":s["to_frame"]-s["from_frame"],"frames_checked":len(got),
                           "output_from_frame":s["from_frame"],"output_to_frame":s["to_frame"],
                           "first_matches":0 not in bad,"last_matches":len(expected)-1 not in bad,
                           "mismatch_times_s":[round((s["from_frame"]+i)/float(fps),4) for i in bad[:16]],
                           "mismatch_count":len(bad),"passed":not bad and len(expected)==s["to_frame"]-s["from_frame"]})
                audio.append(audio_check(p,s,pcm))
            check("All source frames, cut boundaries, freezes and repeats",all(r["passed"] for r in pv),pv)
            check("Mapped source sound, splice boundaries and original timing",all(r["passed"] for r in audio),audio)
            cue=caption_checks(out,plans,seq,recipe,tmp)
            check("Burned-in subtitle and editorial pixels at phone size",all(r["passed"] for r in cue),cue)
            brand=branding_checks(out,plans,seq,tmp)
            check("Approved artwork and disclosures",all(r["passed"] for r in brand),brand)
        check("File version stable",engine.digest(out)==report["sha256"] and all(engine.digest(sources[k])==h for k,h in
              {s["source_id"]:s["source_sha256"] for s in seq}.items()),{"sha256":report["sha256"]})
        report["passed"]=all(c["passed"] for c in checks)
    except (OSError,ValueError,TypeError,KeyError,IndexError,ArithmeticError,subprocess.SubprocessError) as exc:
        check("Technical review incomplete",False,str(exc))
    return report
