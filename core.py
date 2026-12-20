from pathlib import Path
from datetime import datetime,timezone,timedelta
import importlib.util
import os, json, re, threading, subprocess, uuid, shutil, sys, traceback, queue, math, time
import engine, timeline_engine as timeline, captions, caption_timing, rank
BASE=Path(__file__).resolve().parent
ROOT=Path(os.getenv("CUTROOM_DATA",BASE/"Vault")).resolve()
ASR=BASE/"Engines"
os.environ['PATH']=str(ASR)+os.pathsep+os.environ['PATH']
RUNTIME=Path(sys.executable)
MODEL=ASR/"models"/"small.en"
IST=timezone(timedelta(hours=5,minutes=30))
SIZE={'9:16':(1080,1920),'1:1':(1080,1080),'16:9':(1920,1080)}
LOCK=threading.RLock()
TASKS=queue.Queue()
def stamp():return datetime.now(IST).isoformat(timespec='seconds')
def uid():return uuid.uuid4().hex[:16]
def save(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(uid()+'.tmp')
    temp.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False,indent=1),encoding='utf-8')
    os.replace(temp,path)
def read(path,empty=None):return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else empty
def valid(id):
    if not re.fullmatch('[0-9a-f]{16}',str(id)):raise ValueError('Invalid reference.')
    return id
def project(id):return ROOT/'projects'/valid(id)
def fetch(id):
    p=read(project(id)/'project.json')
    if not p:raise ValueError('Choose a project.')
    return p
def update(p):
    with LOCK:save(project(p['id'])/'project.json',p)
def learn(force=False):
    with LOCK:
        today=stamp()[:10]
        report=read(ROOT/'insights.json',{})
        if not force and report.get('day')==today:return report
        import connect
        auto,paid=connect.training()
        seen={r['hash'] for r in auto}
        records=[r for r in read(ROOT/'results.json',[]) if r.get('hash') not in seen]+auto
        report=dict(day=today,updated=stamp(),counts=len(records),paid=paid,models=rank.learn(records),labels=rank.KEYS)
        save(ROOT/'insights.json',report);save(ROOT/'history'/(today+'.json'),report)
        return report
def jobs():
    return sorted([read(f) for f in (ROOT/'projects').glob('*/project.json')],key=lambda p:p['created'],reverse=True)
def speech_ready():
    return importlib.util.find_spec('faster_whisper') is not None and all(
        (MODEL / f).is_file() for f in ('model.bin','config.json','tokenizer.json','vocabulary.txt'))
def check():
    return dict(ffmpeg=bool(shutil.which('ffmpeg')),ffprobe=bool(shutil.which('ffprobe')),runtime=RUNTIME.exists(),english=speech_ready(),scenes=importlib.util.find_spec('scenedetect') is not None,space=round(shutil.disk_usage(BASE).free/2**30,1))
def new(data):
    p={k:str(data.get(k,'')).strip()[:limit] for k,limit in dict(name=90,campaign=180,provider=60,domain=70,channel=90,platform=60,profile=16,ratio=6,brief=3500,mode=9,structure=12,disclosure=70).items()}
    if not all(p[k] for k in ('name','domain','channel','platform')):raise ValueError('Give the project, niche, account and destination a name.')
    if p['mode'] not in ['english','visual'] or p['profile'] not in rank.BASE or p['ratio'] not in SIZE or p['structure'] not in ('continuous','same_source','multi_source'):raise ValueError('Check project preferences.')
    p['target']=int(data['target'])
    if not 3<=p['target']<=180:raise ValueError('Target must be 3–180 seconds.')
    p.update(id=uid(),created=stamp(),sources=[],drafts=[],status='Importing',message='Waiting for files',versions=[],plan=None)
    model=learn()['models'].get(rank.scope(p),{})
    p['weights']=model.get('weights',rank.BASE[p['profile']]);p['adapted']=model.get('active',False)
    for signal in learn().get('paid',[]):
        if signal['active'] and (signal['provider'],signal['campaign'],signal['scope'])==(p['provider'],p['campaign'],rank.scope(p)):
            w=p['weights'][:];i=rank.KEYS.index(signal['signal'])
            w[i]=max(0,w[i]+(2 if signal['direction']=='more' else -2))
            p['weights']=[round(100*x/sum(w),3) for x in w];p['adapted']=True;p['paid_signal']=signal
            break
    update(p);return p
def state(p,status,message):
    p.update(status=status,message=message);update(p)
def inspect(p,s):
    path=project(p['id'])/'sources'/s['id']
    media=path/'original'
    st=engine.probe(media);av=engine.streams(st)
    if not av['video']:raise ValueError('No video track in '+s['name'])
    duration=min(float(st['format']['duration']),float(av['video'].get('duration') or st['format']['duration']))
    if not math.isfinite(duration) or duration<.3:raise ValueError('Unsupported source length.')
    mode=p['mode'] if av['audio'] else 'silent'
    fingerprint=engine.digest(media)
    s.update(duration=duration,sha=fingerprint,audio=bool(av['audio']),width=av['video']['width'],height=av['video']['height'])
    if any(x.get('sha')==fingerprint and x['id']!=s['id'] for x in p['sources']):raise ValueError('Duplicate source. Choose unique files for a new project.')
    namespace='v2-'+p['profile']+'-' if mode=='english' else 'v1-'
    cache=ROOT/'cache'/(namespace+fingerprint+'-'+mode)
    cache.mkdir(parents=True,exist_ok=True)
    if not (cache/'signals.json').exists():
        if not RUNTIME.exists() or (mode=='english' and not speech_ready()):raise ValueError('Check the local Python environment and optional speech model. See README.md for setup.')
        cmd=[str(RUNTIME),'-B','-X','utf8',str(BASE/'analyze.py'),str(media),str(MODEL),str(cache/'analysis.tmp'),mode,p['profile']]
        with (cache/'analysis.log').open('w',encoding='utf8') as log:
            proc=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=log,text=True,encoding='utf8')
            for line in proc.stdout:state(p,'Analyzing',s['name']+' · '+line.strip())
            if proc.wait():raise ValueError('Analysis error. '+(cache/'analysis.log').read_text(encoding='utf8',errors='replace')[-400:])
        os.replace(cache/'analysis.tmp',cache/'signals.json')
    d=read(cache/'signals.json')
    s.update(scenes=len(d['cuts'])+1,words=len(d['words']),warning=len(d['warnings']),weak=sum(w['p']<.55 or bool(w.get('flags')) for w in d['words']),cv=d['cv_version'],detector=d['scene_version'])
    save(path/'signals.json',d)
    state(p,'Analyzing','Making a review copy · '+s['name'])
    if not (cache/'proxy.mp4').is_file():
        engine.run(engine.ffmpeg()+['-y','-i',media,'-map','0:v:0','-map','0:a:0?','-vf','scale=960:720:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1','-c:v','libx264','-preset','veryfast','-crf','24','-threads','3','-pix_fmt','yuv420p','-c:a','aac','-b:a','96k','-movflags','+faststart',cache/'temp.mp4'])
        os.replace(cache/'temp.mp4',cache/'proxy.mp4')
    for name in ('proxy.mp4',):
        dest=path/name
        if not dest.exists():
            try:os.link(cache/name,dest)
            except OSError:shutil.copyfile(cache/name,dest)
    leads=rank.shortlist(d,duration,p['target'],p['weights'])
    for j,lead in enumerate(leads):
        lead.update(source=s['id'],id=uid())
        engine.run(engine.ffmpeg()+['-ss',min(duration-.15,lead['start']+.35),'-i',path/'proxy.mp4','-frames:v','1','-vf','scale=384:216:force_original_aspect_ratio=increase,crop=384:216','-q:v','3',path/(lead['id']+'.jpg')])
    s['ready']=True
    return leads
def analyze(p):
    p['drafts']=[]
    for s in p['sources']:
        state(p,'Analyzing','Inspecting '+s['name'])
        p['drafts'].extend(inspect(p,s))
    p['drafts'].sort(key=lambda c:-c['score'])
    if not p['drafts']:raise ValueError('No valid windows in these files.')
    chosen=p['drafts'][0]
    domain=p['domain'].strip().casefold()
    preset='gaming' if re.search(r'\b(gaming|gameplay|games|streamer|esports)\b',domain) else (
        'music' if p['profile']=='Performance' or re.search(r'\b(music|lyrics|freestyle|rap)\b',domain) else 'plain')
    p['plan']=dict(title='',segments=[{k:chosen[k] for k in ['source','start','end']}],style=preset if p['mode']=='english' else 'off',position='lower',layout='soft',opener='',corrections={})
    import editor
    try:editor.enqueue(p)
    except Exception as e:p['review_error']=str(e)[:150]
    state(p,'Ready',str(len(p['drafts']))+' candidate windows')
def source(p,sid):return next(s for s in p['sources'] if s['id']==sid)
def sig(p,sid):return read(project(p['id'])/'sources'/valid(sid)/'signals.json')
def packet(p):
    out=project(p['id'])/'editorial.json'
    brief={k:p[k] for k in ('name','domain','channel','brief','disclosure','platform','ratio','structure','target')}
    picks=[]
    first=[next(x for x in p['drafts'] if x['source']==s['id']) for s in p['sources'] if any(x['source']==s['id'] for x in p['drafts'])]
    for c in (first+[x for x in p['drafts'] if x not in first])[:max(12,len(first))]:
        picks.append({k:c[k] for k in ['source','start','end','text','why']})
    ids={x['id']:x['name'] for x in p['sources']}
    context=[]
    for feed in (ROOT/'references'/stamp()[:10]).glob('*.json'):
        ref=read(feed)
        if ref.get('domain','').casefold()==p['domain'].casefold():
            context.extend(ref.get('items',[])[:3])
    prior=[]
    for saved in jobs():
        if saved['channel'].casefold()!=p['channel'].casefold():continue
        for version in saved['versions']:
            if version['status']!='Reviewed':continue
            old=read(project(saved['id'])/'versions'/version['id']/'edit.json',{})
            for seg in old.get('recipe',{}).get('segments',[]):
                if any(s['sha']==seg['source_sha256'] for s in p['sources']):
                    prior.append([version['title'],seg['source_id'],seg['start'],seg['end']])
    job={'project':brief,'sources':ids,'candidates':picks,'version':2,
         'source_access':'Each source ID points to sources/<ID>/proxy.mp4 and sources/<ID>/signals.json relative to this file. Use original for final judgement.',
         'reviewed_edits_to_compare':prior[:40],'reference_metadata_only':context[:8],
         'current_learning':learn()['models'].get(rank.scope(p),{}),'active_edit':p['plan']['segments']}
    import connect,editor
    job.update(evidence=connect.insight(p),campaign=p.get('campaign'),provider=p.get('provider'),
         studies=[r for r in editor.studies() if r['domain'].casefold()==p['domain'].casefold()][:4],
         hashes={s['id']:s['sha'] for s in p['sources']},corrections=p['plan'].get('corrections',{}),timings=p['plan'].get('timings',{}))
    save(out,job)
    return str(out)
def cue_list(p,plan,seq):
    return caption_timing.assemble(plan,seq,lambda sid:sig(p,sid))

def title_track(plan, duration):
    # Keep the saved pilot's opener and attribution intact on a round trip.
    start=plan.get('opener','').strip()
    second=plan.get('second_card','').strip()
    credit=plan.get('end_credit','').strip()
    if len(credit)>54:raise ValueError('Shorten the end credit to 54 characters.')
    final_start=round(max(0,duration-2.4),6) if credit else duration
    cues=[]
    if start:
        stop=min(5.88 if second else 2.6,final_start)
        if stop<.25:raise ValueError('Allow room for both the opening and end credit.')
        cues.append(dict(start=0,end=stop,text=captions.clean_text(start)))
    if second and final_start>=6.45:
        cues.append(dict(start=6.2,end=final_start,text=captions.clean_text(second)))
    if credit:
        cues.append(dict(start=final_start,end=duration,text=captions.clean_text(credit)))
    return captions.checked_cues(cues)

def duration_limits(p):
    # Legacy projects can store a hard campaign limit only on a version's
    # recipe. Keep those limits on a fresh render. Target is an editorial aim.
    keys=('min_duration','max_duration')
    limits={key:float(p[key]) for key in keys if p.get(key) is not None}
    for version in p.get('versions',[]):
        if len(limits)==len(keys):break
        saved=read(project(p['id'])/'versions'/valid(version['id'])/'edit.json',{}).get('recipe',{})
        for key in keys:
            if key not in limits and saved.get(key) is not None:
                limits[key]=float(saved[key])
    return limits

def recipe(p,plan):
    segs=plan['segments']
    if not 1<=len(segs)<=32:raise ValueError('Select 1–32 passages.')
    for entry in [plan, *segs]:
        if entry.get('speed',1)!=1 or any(entry.get(k) for k in ('loop','replay','remove_silence')):
            raise ValueError('Keep the original 1× playback speed and use each passage once.')
    if plan['style'] not in ['music','reveal','plain','gaming','off'] or plan['position'] not in captions.POSITIONS:raise ValueError('Choose a caption treatment.')
    w,h=SIZE[p['ratio']]
    permissions=['continuous','same_source','multi_source']
    r=dict(width=w,height=h,fps=30,timeline_clock='sample-v2',caption_settings=captions.settings(plan),segments=[],edit_permissions=permissions[:permissions.index(p['structure'])+1],caption_style=plan['style'] if plan['style']!='off' else 'plain',caption_position=plan['position'])
    r.update(duration_limits(p))
    paths={};xs=[]
    for s in segs:
        sid=valid(s['source']);m=source(p,sid);paths[sid]=project(p['id'])/'sources'/sid/'original'
        a,b=float(s['start']),float(s['end'])
        if not 0<=a<b<=m['duration']+.001 or b-a<.1:raise ValueError('Edit outside source or shorter than 0.1 s.')
        r['segments'].append(dict(source_id=sid,source_sha256=m['sha'],start=a,end=b,layout=s.get('layout') or plan['layout'],anchor=float(s.get('anchor',.5)),audio='original' if m['audio'] else 'silence'))
        crop=s.get('crop') or (plan.get('source_crop') if len(p['sources'])==1 else None)
        if crop:r['segments'][-1]['crop']=crop
        if s.get('protected_regions'):r['segments'][-1]['protected_regions']=s['protected_regions']
        xs.append(rank.feats(sig(p,sid),a,b)[0])
    seq=timeline.timeline(paths,r)
    r['captions'],warnings=cue_list(p,plan,seq)
    if p['disclosure']:
        if p['ratio']!='9:16':raise ValueError('Fixed on-screen disclosure currently needs portrait format.')
        r['disclosure']=p['disclosure']
        pos=plan.get('disclosure_position','upper')
        if pos not in ('upper','legacy'):raise ValueError('Invalid disclosure placement.')
        r['disclosure_position']=pos
    cards=title_track(plan,seq[-1]['output_end'])
    if cards:r['editorial_cues']=cards
    if p['profile']=='Performance' and any(not plan.get('tracks',{}).get(x['source_id']) for x in seq) and r['captions']:
        warnings.insert(0,'Lyrics from speech recognition are drafts. Check each line and its timing against the original sound.')
    feats=[round(rank.mean(z),4) for z in zip(*xs)]
    return r,paths,feats,warnings
def render(p):
    plan=p['plan'];r,paths,x,warnings=recipe(p,plan)
    vid=uid();folder=project(p['id'])/'versions'/vid
    save(folder/'edit.json',dict(recipe=r,plan=plan,created=stamp(),signals=x))
    out=timeline.render(paths,r,folder/'cut.mp4')
    state(p,'Rendering','Checking picture, audio, frame count and subtitle pixels')
    review=timeline.review(paths,r,out)
    save(folder/'checks.json',review)
    v=dict(id=vid,created=stamp(),title=plan.get('title','') or 'Edit '+str(len(p['versions'])+1),passed=review['passed'],checks=[m['name'] for m in review['checks'] if not m['passed']],warnings=warnings[:80],features=x,score=rank.score(x,p['weights']),duration=round(sum(s['end']-s['start'] for s in r['segments']),2),cues=len(r['captions']),status='Awaiting review',hash=review['sha256'])
    p['versions'].insert(0,v)
    state(p,'Ready','Export complete · review this exact file')
def record(p,d):
    v=next(v for v in p['versions'] if v['id']==d['version'])
    if not v['passed']:raise ValueError('Check the failed technical checks before logging this version.')
    if d.get('review'):
        if engine.digest(project(p['id'])/'versions'/v['id']/'cut.mp4')!=v['hash']:raise ValueError('File changed.')
        v['status']='Reviewed';update(p);return
    if v['status']!='Reviewed':raise ValueError('Review the export first.')
    rows=read(ROOT/'results.json',[])
    post=str(d['post']).strip()
    if not post or any(r['post']==post or r['hash']==v['hash'] for r in rows):raise ValueError('Supply a new post ID. Duplicate posts and exports are excluded.')
    exposure,stay,retention=int(d['exposure']),float(d['stay']),float(d['retention'])
    if exposure<0 or not 0<=stay<=100 or not 0<=retention<=1000:raise ValueError('Check the analytics values.')
    rows.append(dict(scope=rank.scope(p),profile=p['profile'],project=p['id'],version=v['id'],post=post,hash=v['hash'],features=v['features'],predicted=v['score'],exposure=exposure,stay=stay,retention=retention,created=stamp()))
    save(ROOT/'results.json',rows);learn(True)
    v['logged']=True;update(p)
def enqueue(p,task):
    if p['status'] in ('Analyzing','Rendering','Queued'):raise ValueError('Already processing this project.')
    state(p,'Queued','Waiting for local processor')
    TASKS.put((p['id'],task))
def worker():
    while True:
        pid,task=TASKS.get()
        try:
            p=fetch(pid)
            if task=='analyze':analyze(p)
            else:
                state(p,'Rendering','Rendering original footage at 1×')
                render(p)
        except Exception as exc:
            traceback.print_exc()
            state(fetch(pid),'Needs attention',str(exc)[:600] or 'Check input settings and source files.')
        finally:TASKS.task_done()
