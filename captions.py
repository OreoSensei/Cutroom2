"""Source-clock transcript validation, timeline mapping, and editable burned-caption tracks.

Source ranges are half-open seconds in the actual media file. Word timing is
optional; the renderer never subdivides a lyric or estimates speech timing.
"""
import html
import json
import math
import os
from pathlib import Path
import re
import struct
import unicodedata
from functools import lru_cache

STYLES = {
    "music": {"name": "Music", "size": 70, "color": "&H00F4F9FF", "accent": "&H0049D4FF", "box": False},
    "gaming": {"name": "Gaming", "size": 67, "color": "&H00FFFFFF", "accent": "&H00ECD750", "box": True},
    "reveal": {"name": "Reveal", "size": 72, "color": "&H00FFFFFF", "accent": "&H000DC6FF", "box": False},
    "plain": {"name": "Plain", "size": 65, "color": "&H00FFFFFF", "accent": "&H00FFFFFF", "box": False},
}
POSITIONS = {"upper": 575, "middle": 1040, "lower": 1445}
SPEECH = {"speech", "lyrics", "dialogue", "commentary", "spoken"}
QUIET = {"speech_free", "speech-free", "silent", "instrumental"}
EPS = 0.002
ASSETS = Path(__file__).resolve().parent

# New recipes store the resolved choices. Old ASS renders keep their original defaults.
FACES = {"dejavu": ("DejaVu Sans", ASSETS/"DejaVuSans.ttf"),
         "segoe": ("Segoe UI", Path(os.environ.get("WINDIR", "C:/Windows"))/"Fonts"/"segoeuib.ttf"),
         "verdana": ("Verdana", Path(os.environ.get("WINDIR", "C:/Windows"))/"Fonts"/"verdanab.ttf")}
PALETTE = {"gold":"FFD449","cyan":"50D7EC","mint":"70F2B8","rose":"FFADC9","white":"FFFFFF"}
PRESETS = {"music": ("segoe",86,"gold","highlight","outline"),
           "gaming": ("verdana",82,"cyan","highlight","box"),
           "reveal": ("segoe",88,"gold","reveal","outline"),
           "plain": ("segoe",76,"white","static","outline")}

def settings(plan):
    style = plan.get("style", "plain")
    font, size, accent, motion, backing = PRESETS["plain" if style=="off" else style]
    def choose(name, default, choices):
        value = plan.get(name, "auto")
        if value=="auto":return default
        if not isinstance(value,str) or value not in choices:
            raise ValueError("Unknown caption "+name)
        return value
    face=choose("font",font,FACES)
    if not FACES[face][1].is_file():
        if plan.get("font","auto")!="auto":raise ValueError("Selected font unavailable. Choose bundled DejaVu Sans.")
        face="dejavu"
    sizes={"regular":70,"large":86,"xl":96}
    return dict(font=face, size=sizes.get(choose("scale","auto",sizes),size),
                accent=choose("accent",accent,PALETTE),
                motion=choose("motion",motion,("static","highlight","reveal","pulse")),
                backing=choose("backing",backing,("box","outline")))

def resolved(style, position, config):
    d=style_info(style,position)
    if config is None:return d
    if config.get("font") not in FACES or config.get("size") not in (70,76,82,86,88,96):
        raise ValueError("Invalid subtitle font or size.")
    if config.get("motion") not in ("static","highlight","reveal","pulse") or config.get("backing") not in ("box","outline"):
        raise ValueError("Invalid subtitle motion or background.")
    color=PALETTE[config["accent"]]
    d.update(size=config["size"],font=config["font"],box=config["backing"]=="box",
             accent="&H00"+color[4:]+color[2:4]+color[:2], motion=config["motion"])
    if config["accent"]=="white" and d["motion"]!="static":
        # White focus still needs a distinct inactive state.
        d["color"]="&H00C8BEB8"
    return d

def style_info(style="plain", position=None):
    if style not in STYLES or (position or "lower") not in POSITIONS:
        raise ValueError("Choose music, gaming, reveal or plain and upper, middle or lower.")
    y = POSITIONS[position or "lower"]
    return dict(STYLES[style], position=position or "lower", anchor=[500,y],
                safe_box=[88, y-208, 912, y+16], design_size=[1080,1920])

def number(value, field):
    if isinstance(value, bool):
        raise ValueError(f"Invalid {field}")
    v = float(value)
    if not math.isfinite(v) or v < 0:
        raise ValueError(f"Invalid {field}")
    return v

def interval(obj):
    begin, end = number(obj["start"], "start"), number(obj["end"], "end")
    if end <= begin:
        raise ValueError("A cue or segment must have positive duration.")
    return begin, end

def clean_text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Empty subtitle text.")
    if any(c in value for c in "{}\\") or any(ord(c)<32 and c not in '\t\n\r' for c in value):
        raise ValueError("Subtitle contains an unsupported override or control character.")
    return " ".join(value.split())

def normalized_tokens(text):
    return [unicodedata.normalize("NFKC", w).casefold().replace("’","'") for w in clean_text(text).split()]

def checked_cues(cues):
    out = []
    end_previous = None
    for cue in cues:
        start,end = interval(cue)
        if end_previous is not None and start < end_previous-EPS:
            raise ValueError("Subtitle cues overlap or are out of order.")
        text = clean_text(cue["text"])
        item = {"start":start, "end":end, "text":text}
        if cue.get("emphasis"): item["emphasis"]=clean_text(cue["emphasis"])
        if cue.get("reveal_final") is True:
            if not cue.get("words"):
                raise ValueError("A delayed final word requires verified word timing.")
            item["reveal_final"]=True
        if cue.get("words"):
            words = []
            last = start
            for w in cue["words"]:
                a,b = interval(w)
                if not (start-EPS <= a < b <= end+EPS) or a < last-EPS:
                    raise ValueError("Word timing falls outside the phrase or overlaps another word.")
                words.append({"start":max(a,start),"end":min(b,end),"text":clean_text(w["text"])})
                last = b
            if normalized_tokens(" ".join(w["text"] for w in words)) != normalized_tokens(text):
                raise ValueError("Timed word text must match the displayed phrase, including names and punctuation.")
            item["words"] = words
        out.append(item)
        end_previous=end
    return out

def covers(ranges,start,end):
    cursor=start
    for left,right in sorted(ranges):
        a,b = number(left,"review range"), number(right,"review range")
        if b <= a: raise ValueError("Empty reviewed range.")
        if b < cursor-EPS: continue
        if a > cursor+EPS: break
        cursor=max(b,cursor)
        if cursor>=end-EPS: return True
    return False

def map_segment(row, record, start, end, offset):
    t=record.get("transcript") or {}
    kind=str(t.get("kind","")).lower()
    if not t or kind not in QUIET|SPEECH:
        return [], ["Provide a source-clock, reviewed transcript, or confirm this passage is speech-free."], []
    if t.get("verified") is not True or not str(t.get("provenance","")).strip():
        return [], ["Review the source transcript against the footage and record its provenance."], []
    if not covers(t.get("reviewed_ranges",[]),start,end):
        return [], ["The reviewed transcript does not cover this complete source interval."], []
    cues=checked_cues(t.get("cues",[]))
    if kind in QUIET:
        if any(q['end']>start+EPS and q['start']<end-EPS for q in cues):
            return [], ["Speech-free classification conflicts with timed speech in the segment."], []
        return [], [], ["Verified speech-free interval; original sound and visual story carry the passage."]
    mapped=[]
    warnings=[]
    for cue in cues:
        a,b=cue["start"],cue["end"]
        if b <= start+EPS or a >= end-EPS: continue
        words=cue.get("words",[])
        if a < start-EPS or b>end+EPS:
            if not words:
                return [], ["Cut crosses a phrase with no verified word boundaries. Adjust the cut or supply the missing word times."], []
            if any(w["start"]<edge-EPS and w["end"]>edge+EPS for w in words for edge in (start,end)):
                return [], ["Cut intersects a spoken word. Move the cut to a verified boundary."], []
            words=[w for w in words if w["start"]>=start-EPS and w["end"]<=end+EPS]
            if not words: continue
            a,b=words[0]['start'],words[-1]['end']
        q={"start":round(offset+max(a,start)-start,6), "end":round(offset+min(b,end)-start,6),
           "text":" ".join(w["text"] for w in words) if words else cue["text"]}
        if cue.get("emphasis"): q["emphasis"]=cue["emphasis"]
        if cue.get("reveal_final") and words and words[-1]==cue["words"][-1]:
            q["reveal_final"]=True
        if words:
            q["words"]=[dict(w,start=round(max(0,offset+w["start"]-start),6),end=round(offset+w["end"]-start,6)) for w in words]
        if len(q["text"])/(q["end"]-q["start"])>26:
            warnings.append(f"Fast reading pace near output {q['start']:.2f}s; check at phone size.")
        mapped.append(q)
    quiet=t.get("speech_free_ranges",[])
    if not mapped and not covers(quiet,start,end):
        return [], ["Speech is expected but no reviewed cues align with this segment."], []
    # A sparse cue list is insufficient evidence of full dialogue coverage.
    # A reviewer can record a genuine instrumental break, pause, or silence.
    prev=start
    for q in [*mapped, {"start":offset+end-start,"end":offset+end-start}]:
        a,b=start+q["start"]-offset,start+q["end"]-offset
        if a-prev>3.0+EPS and not covers(quiet,prev,a):
            return [], [f"Uncaptioned span {prev:.2f}–{a:.2f}s in speech footage. Confirm the pause or instrumental in speech_free_ranges, or supply its words."], []
        prev=b
    return mapped, [], warnings

def prepare_timeline(segments, sources, policy=None, domain=None, style=None):
    """Map checked phrases and words to 1× output time; blocked results cannot be released."""
    source_map = sources if isinstance(sources,dict) else {s["id"]:s for s in sources}
    settings=policy if isinstance(policy,dict) else {}
    domain=str(domain or "").lower()
    default={"music":"music","gaming":"gaming","comedy":"reveal"}.get(domain,"plain")
    chosen=style or settings.get("caption_style") or default
    pos=settings.get("caption_position","lower")
    style_info(chosen,pos)
    allowed=policy is not False and settings.get("captions_allowed",settings.get("allowed",True)) is not False
    out={"cues":[],"style":chosen,"recommended_style":default,"position":pos,"flags":[],"warnings":[],"segments":[],
         "blocked":False,"treatment":"burned_in" if allowed else "campaign_excludes_captions"}
    if not allowed:
        return out
    offset=0.
    for i,s in enumerate(segments):
        sid=s.get("source_id")
        a,b=interval({"start":s.get("start",s.get("source_start")),"end":s.get("end",s.get("source_end"))})
        record=source_map.get(sid,{})
        start_out=number(s.get("output_start",offset),"output start")
        end_out=number(s.get("output_end",start_out+b-a),"output end")
        if start_out<offset-EPS or end_out<=start_out:
            raise ValueError("Output segment boundaries are inconsistent.")
        try:
            qs,errors,warnings=map_segment(s,record,a,b,start_out)
            for q in qs:
                if q["end"]>end_out:
                    q["end"]=round(end_out,6)
                    for w in q.get("words",[]):
                        w["end"]=min(w["end"],q["end"])
                layout(q["text"], style_info(chosen,pos))
            qs=checked_cues(qs)
        except (TypeError,ValueError,KeyError) as ex:
            qs,errors,warnings=[],[str(ex)],[]
        out["cues"].extend(qs)
        out["flags"].extend(f"Segment {i+1} ({sid}): {e}" for e in errors)
        out["warnings"].extend(warnings)
        out["segments"].append({"source_id":sid,"source_start":a,"source_end":b,"output_start":round(start_out,6),
                                "output_end":round(end_out,6),"cue_count":len(qs),
                                "kind":record.get("transcript",{}).get("kind","unknown"),
                                "provenance":record.get("transcript",{}).get("provenance",""),"errors":errors})
        offset=end_out
    out["blocked"]=bool(out["flags"])
    if not out["cues"] and not out["blocked"]: out["treatment"]="verified_speech_free"
    return out

@lru_cache(maxsize=3)
def font_metrics(face="dejavu"):
    """Read only the selected typeface's cmap and advance widths. No font installs."""
    data=FACES[face][1].read_bytes()
    u16=lambda n:struct.unpack_from(">H",data,n)[0]
    u32=lambda n:struct.unpack_from(">I",data,n)[0]
    tabs={}
    for i in range(u16(4)):
        rec=12+16*i
        tabs[data[rec:rec+4].decode('ascii')]=u32(rec+8)
    units=u16(tabs["head"]+18); nmetrics=u16(tabs["hhea"]+34)
    widths=tuple(u16(tabs["hmtx"]+4*i)/units for i in range(nmetrics))
    cmap=tabs["cmap"]
    for i in range(u16(cmap+2)):
        rec=cmap+4+8*i;sub=cmap+u32(rec+4)
        if u16(sub)==12:
            lut={}
            for j in range(u32(sub+12)):
                lo,hi,glyph=struct.unpack_from(">III",data,sub+16+12*j)
                for cp in range(lo,hi+1):
                    lut[cp]=widths[min(len(widths)-1,glyph+cp-lo)]
            return lut
    # Segoe UI Bold and Verdana Bold ship with BMP format-4 tables on Windows.
    for i in range(u16(cmap+2)):
        rec=cmap+4+8*i;sub=cmap+u32(rec+4)
        if u16(sub)!=4:continue
        lut={}
        count=u16(sub+6)//2
        stop=sub+14
        begin=stop+2*count+2
        for j in range(count):
            delta=u16(begin+2*count+2*j)
            offset=begin+4*count+2*j
            skip=u16(offset)
            lo=u16(begin+2*j)
            for cp in range(lo,u16(stop+2*j)+1):
                glyph=u16(offset+skip+2*(cp-lo)) if skip else cp
                if skip and not glyph:continue
                glyph=(glyph+delta)&65535
                if glyph:lut[cp]=widths[min(len(widths)-1,glyph)]
        return lut
    raise ValueError("Subtitle font is missing a supported Unicode width table.")

def advance(text, size, face="dejavu"):
    lut=font_metrics(face)
    return size*sum(lut.get(ord(c),.95) for c in text)

def layout(text, style):
    """Prefer a single line, otherwise balance two lines within the phone-safe width."""
    words=clean_text(text).split()
    face=style.get("font","dejavu")
    def width(tokens, size):
        return advance(" ".join(tokens),size,face)
    for size in range(style['size'],63 if "font" in style else 49,-3):
        if width(words,size)<=782: return [words],size
        choices=[]
        for split in range(1,len(words)):
            a,b=words[:split],words[split:]
            wa,wb=width(a,size),width(b,size)
            # Avoid stranding articles/prepositions at the end of the top line.
            penalty=0
            if "font" in style:
                if a[-1].casefold() in {"a","an","the","of","to","my","your","and","in","for"}:penalty+=size*2
                if a[-1].endswith((",","?","!",".","—")):penalty-=size
            if max(wa,wb)<=782: choices.append((abs(wa-wb)+penalty,[a,b]))
        if choices: return min(choices,key=lambda pair:pair[0])[1],size
    raise ValueError("Phrase is too long for two legible phone-safe lines; split it at a verified boundary.")

def assay_clock(t):
    centis=round(t*100)
    return f"{centis//360000}:{centis//6000%60:02d}:{centis//100%60:02d}.{centis%100:02d}"

def srt_clock(t):
    ms=round(t*1000)
    return f"{ms//3600000:02d}:{ms//60000%60:02d}:{ms//1000%60:02d},{ms%1000:03d}"

def paint(lines, words, start, style, accent, color, emphasis="", reveal_final=False, motion=None, span=0):
    rendered=[]
    index=0
    for ln in lines:
        tokens=[]
        for token in ln:
            word=words[index] if words else None
            index+=1
            waiting = word and word["start"]>start+1e-6
            is_final = word and word["start"]==words[-1]["start"]
            if waiting and (motion=="reveal" or (motion is None and style=="reveal") or (reveal_final and is_final)):
                # Retain the final phrase's geometry before its reveal. Never paint future ink.
                if motion:tokens.append(r"{\alpha&HFF&}"+token+r"{\alpha&H00&}")
                continue
            phrase_emphasis = (not words and style=="music" and emphasis and token.casefold().strip(".,!?;:") == emphasis.casefold())
            active=(motion!="static" if motion else style in ("music","reveal"))
            if phrase_emphasis or (word and word["start"]-1e-6<=start<word["end"]-1e-6 and active):
                # A small, single glow settles toward the selected accent, without scaling the line.
                pulse=(r"\3c&H36271B&\t(0,"+str(min(140,max(1,round(span*1000))))+r",\3c&H1A1310&\1c"+accent+"&)"
                       if motion=="pulse" else "")
                tokens.append(r"{\c"+("&H00FFFFFF" if pulse else accent)+pulse+"}"+token+r"{\c"+color+(r"\3c&H1A1310&" if pulse else "")+"}")
            else: tokens.append(token)
        if tokens:rendered.append(" ".join(tokens))
    return r"\N".join(rendered)

def ass_events(cues, style="plain",position=None,editorial=False,config=None):
    desc=resolved(style,position,config)
    motion=desc.get("motion")
    result=[]
    for q in checked_cues(cues):
        lines,size=layout(q["text"],desc)
        words=q.get("words",[])
        # One word record can describe a multi-word name. Expand its boundaries
        # only for display; every part shares the exact provided onset and offset.
        single=[dict(w,text=part) for w in words for part in w['text'].split()]
        a,b=q['start'],q['end']
        breaks={a,b}
        if q.get("reveal_final") and single:
            breaks.add(single[-1]["start"])
        if (motion!="static" if motion else style in ("music","reveal")) and single and not editorial:
            breaks.update(k for w in single for k in (w['start'],w['end']) if a<k<b)
        x,y=desc['anchor']
        if editorial: y=238; size=min(size,52)
        base_color=desc['color'];accent=desc['accent'];event_style="Editorial" if editorial else "Subtitle"
        for left,right in zip(sorted(breaks),sorted(breaks)[1:]):
            if assay_clock(left)==assay_clock(right):continue
            if motion=="reveal" and single and left+1e-6<single[0]["start"]:continue
            text=paint(lines,single,left,style,accent,base_color,q.get("emphasis",""),q.get("reveal_final",False),motion,right-left)
            if not text:continue
            override=r"{\an2\q2\pos("+f"{x},{y}"+r")\fs"+str(size)+"}"
            result.append(f"Dialogue: {1 if editorial else 2},{assay_clock(left)},{assay_clock(right)},{event_style},,0,0,0,,{override}{text}")
    return result

def write_ass(recipe,path):
    style=recipe.get("caption_style") or "plain"; pos=recipe.get("caption_position") or "lower"
    config=recipe.get("caption_settings")
    d=resolved(style,pos,config)
    events=ass_events(recipe.get('captions',[]),style,pos,config=config)
    events.extend(ass_events(recipe.get('editorial_cues',[]),"plain",pos,editorial=True))
    # libass color channels are AABBGGRR. The near-black double outline/small
    # shadow and optional dark box preserve contrast on bright and dark source frames.
    edge="&H00101118" if style!='gaming' else "&H001C2415"
    if style=='music':edge="&H00182A36"
    bg="&H200B111A"
    stylevals=f"DejaVu Sans,{d['size']},{d['color']},{d['accent']},{edge},{bg},-1,0,0,0,100,100,0,0,{3 if d['box'] else 1},{7 if d['box'] else 5},2,2,95,138,230,1"
    if config:
        name=FACES[d["font"]][0]
        edge="&H001A1310"
        stylevals=f"{name},{d['size']},{d['color']},{d['accent']},{edge},&H60070504,-1,0,0,0,100,100,0,0,{3 if d['box'] else 1},{9 if d['box'] else 6},2,2,95,138,230,1"
    header=("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 2\nScaledBorderAndShadow: yes\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Subtitle,{stylevals}\nStyle: Editorial,DejaVu Sans,52,&H00FFFFFF,&H00FFFFFF,&H00131518,&H40050505,-1,0,0,0,100,100,0,0,1,3,1,2,95,138,230,1\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    ratio=recipe.get("width",1080)/recipe.get("height",1920)
    if ratio>=1:
        canvas=1080 if ratio==1 else 1920
        header=header.replace("PlayResX: 1080",f"PlayResX: {canvas}").replace("PlayResY: 1920","PlayResY: 1080")
        def adjust(m):
            y=float(m[2]);return r"\pos("+str(canvas//2)+","+str(round(y*1080/1920))+r")\fs"+str(round(float(m[3])*.8))
        events=[re.sub(r"\\pos\((\d+),(\d+)\)\\fs(\d+)",adjust,event) for event in events]
    p=Path(path);p.write_text(header+"\n".join(events)+"\n",encoding="utf-8");return p

def write_srt(recipe,path):
    """SRT carries the same content/reveal timing. ASS preserves styling and emphasis."""
    chunks=[]
    style=recipe.get("caption_style") or "plain"; pos=recipe.get("caption_position") or "lower"
    desc=resolved(style,pos,recipe.get("caption_settings"))
    for cue in checked_cues(recipe.get("captions",[])):
        words=cue.get('words',[])
        if desc.get("motion",style)=="reveal" and words:
            for i,w in enumerate(words):
                end=words[i+1]['start'] if i+1<len(words) else cue['end']
                if end>w['start']:
                    text=" ".join(x['text'] for x in words[:i+1])
                    chunks.append((w['start'],end,text))
        elif cue.get("reveal_final") and words:
            reveal=words[-1]["start"]
            prefix=" ".join(w["text"] for w in words[:-1])
            if prefix and reveal>cue["start"]:
                chunks.append((cue["start"],reveal,prefix))
            chunks.append((reveal,cue["end"],cue["text"]))
        else: chunks.append((cue['start'],cue['end'],cue['text']))
    entries=[]
    for i,(a,b,text) in enumerate(chunks,1):
        lines,_=layout(text,desc)
        entries.append(f"{i}\n{srt_clock(a)} --> {srt_clock(b)}\n"+"\n".join(" ".join(l) for l in lines))
    p=Path(path);p.write_text("\n\n".join(entries)+("\n" if entries else ""),encoding='utf-8');return p

def sidecars(directory,cues,style="plain",position="lower"):
    recipe={'captions':cues,'caption_style':style,'caption_position':position}
    return [write_srt(recipe,Path(directory)/'captions.srt'),write_ass(recipe,Path(directory)/'captions.ass')]

def parse_clock(value):
    fields=value.replace(",",".").split(":")
    if len(fields) not in (2,3) or not re.fullmatch(r"\d{2}\.\d{3}",fields[-1]):
        raise ValueError(f"Invalid subtitle timestamp: {value}")
    hours=0 if len(fields)==2 else int(fields[0]); minutes=int(fields[-2]);seconds=float(fields[-1])
    if hours<0 or not 0<=minutes<60 or not 0<=seconds<60: raise ValueError("Subtitle timestamp component is out of range.")
    return hours*3600+minutes*60+seconds

def parse_timed_text(contents):
    """Read SRT, WebVTT (including inline timestamps), or timed source cue JSON."""
    if not isinstance(contents,str) or len(contents)>8_000_000:raise ValueError("Expected a text subtitle track under 8 MB.")
    contents=contents.removeprefix("\ufeff").replace("\r\n","\n").replace("\r","\n")
    if contents.lstrip().startswith(("[","{")):
        data=json.loads(contents)
        if isinstance(data,dict):data=data.get("cues")
        if not isinstance(data,list) or not data or not all(isinstance(c,dict) for c in data):
            raise ValueError("Provide a non-empty array of timed cues.")
        try:return checked_cues(data)
        except (KeyError,TypeError,AttributeError) as e:raise ValueError("Each cue and word needs start, end and text.") from e
    cues=[]
    for block in re.split(r"\n\s*\n",contents.strip()):
        lines=block.splitlines()
        if lines and lines[0].startswith(("NOTE","STYLE","REGION")):continue
        i=next((i for i,line in enumerate(lines) if "-->" in line),None)
        if i is None:continue
        parts=lines[i].split("-->")
        if len(parts)!=2 or any(not part.strip() for part in parts):
            raise ValueError("Invalid subtitle cue timing.")
        a,b=(parse_clock(part.strip().split()[0]) for part in parts)
        raw=" ".join(lines[i+1:])
        pieces=re.split(r"<((?:\d+:)?\d{2}:\d{2}\.\d{3})>",raw)
        strip=lambda s:html.unescape(re.sub(r"<[^>]*>", "",s)).strip()
        if len(pieces)==1:
            cues.append(dict(start=a,end=b,text=clean_text(strip(raw))))
        else:
            times=[a]+[parse_clock(t) for t in pieces[1::2]]+[b]
            words=[]
            for j,part in enumerate(pieces[::2]):
                value=strip(part)
                if times[j]>times[j+1] or (value and times[j]==times[j+1]):
                    raise ValueError("Check the order of inline WebVTT timestamps.")
                if value:words.append(dict(start=times[j],end=times[j+1],text=clean_text(value)))
            cues.append(dict(start=a,end=b,text=" ".join(w["text"] for w in words),words=words))
    if not cues:raise ValueError("No readable timed cues in the source subtitle track.")
    return checked_cues(cues)

def discover_transcript(media_path,kind="speech",metadata=None):
    """Read adjacent or embedded text subtitles. An import is a draft until reviewed.

    A neighboring <stem>.transcript.json supports source-clock cue and silence records.
    Reviewed metadata may be supplied explicitly; an unmatched source hash invalidates it.
    """
    import engine
    p=Path(media_path).resolve()
    meta=dict(metadata or {})
    filename=p.with_suffix(".transcript.json")
    if filename.is_file():
        file_meta=json.loads(filename.read_text(encoding="utf-8-sig"))
        if not isinstance(file_meta,dict):raise ValueError("Expected a transcript metadata object.")
        meta={**file_meta,**meta}
    kind=str(meta.get("kind",kind))
    if "cues" in meta or kind in QUIET:
        cues=checked_cues(meta.get("cues",[]))
        source_note=filename.name if filename.is_file() else "Supplied source transcript"
    else:
        candidates=[p.with_suffix(s) for s in (".srt",".vtt",".en.srt",".en.vtt")]
        side=next((x for x in candidates if x.is_file()),None)
        if side is not None:
            if side.stat().st_size>8_000_000: raise ValueError("Source subtitles exceed 8 MB.")
            cues=parse_timed_text(side.read_text(encoding="utf-8-sig"))
            source_note="Adjacent "+side.name
        else:
            streams=engine.probe(p).get("streams",[])
            text_streams=[s for s in streams if s.get('codec_type')=='subtitle' and s.get('codec_name') in ('ass','ssa','mov_text','subrip','text','webvtt')]
            if not text_streams:return None
            chosen=next((s for s in text_streams if s.get("tags",{}).get("language") in ("eng","en")),text_streams[0])
            body=engine.run([*engine.ffmpeg(),'-i',p,'-map',f"0:{chosen['index']}",'-c:s','srt','-f','srt','pipe:1']).decode('utf-8-sig')
            cues=parse_timed_text(body)
            source_note=f"Embedded {chosen['codec_name']} subtitle stream {chosen['index']} in {p.name}"
    expected=meta.get('source_sha256')
    if expected and expected.lower()!=engine.digest(p):raise ValueError("Transcript metadata names a different source fingerprint.")
    verified=meta.get("verified") is True and bool(meta.get("provenance")) and bool(meta.get("reviewed_ranges"))
    return {**meta,"kind":kind,"cues":cues,"verified":verified,"provenance":meta.get("provenance") or source_note,
            "reviewed_ranges":meta.get("reviewed_ranges",[]),"import_source":source_note}

def transcribe_local(media,local_model,kind="speech"):
    """Optional draft using an already-installed faster-whisper and offline model directory."""
    import engine
    model_dir=Path(local_model).resolve()
    if not (model_dir.is_dir() and (model_dir/'model.bin').is_file()):
        raise ValueError("Supply an existing local CTranslate2 Whisper model directory.")
    try:
        from faster_whisper import WhisperModel
    except ImportError as ex:
        raise ValueError("The optional faster-whisper runtime is not installed. Import a source SRT/VTT or a reviewed transcript instead.") from ex
    model=WhisperModel(str(model_dir),device="cpu",compute_type="int8",local_files_only=True)
    chunks,info=model.transcribe(str(Path(media).resolve()),beam_size=5,word_timestamps=True)
    cues=[]
    for c in chunks:
        if not c.text.strip():continue
        cues.append({"start":round(c.start,3),"end":round(c.end,3),"text":clean_text(c.text)})
    return {"kind":kind,"verified":False,"provenance":f"Local faster-whisper ASR draft with {model_dir.name}. Check names, lyrics and timing against the authorized sound before approval.","reviewed_ranges":[],"source_sha256":engine.digest(media),"language":info.language,"cues":cues}

if __name__=="__main__":
    import argparse
    ap=argparse.ArgumentParser(description="Prepare a private offline transcription draft for source review.")
    ap.add_argument("media");ap.add_argument("local_model");ap.add_argument("output")
    ap.add_argument("--kind",default="speech",choices=sorted(SPEECH))
    args=ap.parse_args()
    dst=Path(args.output)
    if dst.exists():ap.error("Choose a new draft path.")
    dst.write_text(json.dumps(transcribe_local(args.media,args.local_model,args.kind),indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
