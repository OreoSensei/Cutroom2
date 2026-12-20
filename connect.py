"""Local, append-only observations. No login cookies. Inbox files are data, never programs."""
import json,csv,hashlib,os,re,math,statistics,datetime as dt,threading,subprocess,shutil
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
from decimal import Decimal, InvalidOperation
import core as c,rank
ROOT=c.ROOT
SHARED=ROOT/'TestExchange' if os.getenv('CUTROOM_DATA') else c.BASE/'Exchange'
def paths():return [SHARED]
def now():return c.stamp()
def day():return now()[:10]
def digest(s):return hashlib.sha256(json.dumps(s,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
def date(t):
    d=dt.datetime.fromisoformat(t)
    if d.tzinfo is None:raise ValueError('Observation needs time zone')
    return d.timestamp()
def string(x,n=140):
    if not isinstance(x,str) or not x.strip() or len(x)>n:raise ValueError('Expected text up to '+str(n)+' characters')
    return x.strip()
def vid(s):
    if s.startswith('https://'):
        u=urlsplit(s)
        if u.hostname=='youtu.be':s=u.path.strip('/')
        elif u.hostname in ('youtube.com','www.youtube.com','m.youtube.com'):
            s=u.path.split('/')[-1] if u.path.startswith('/shorts/') else parse_qs(u.query).get('v',[''])[0]
    if not re.fullmatch('[a-zA-Z0-9_-]{11}',s):raise ValueError('Invalid YouTube post reference')
    return s
def number(x,cap=1e12):
    v=float(x)
    if not 0<=v<=cap:raise ValueError('Invalid quantity')
    return v
def money(x):
    d=Decimal(str(x))
    if not d.is_finite() or d<0 or d>10**9 or d.as_tuple().exponent< -4:raise ValueError('Invalid amount')
    return str(d)
def clean(r):
    r=dict(r);k=r['kind'];stamp=r['at'];date(stamp)
    row={'kind':k,'at':stamp}
    if k in ['studio','analytics','reference']:
        row.update(video=vid(r['video']),channel=string(r['channel']),title=string(r['title'],250))
        if not re.fullmatch('UC[A-Za-z0-9_-]{22}',row['channel']):raise ValueError('Invalid YouTube channel')
        key=[k,row['channel'],row['video']]
        if k=='studio' and r.get('export'):
            row['export']=c.valid(r['export'])
        if 'handle' in r:row['handle']=string(r['handle'])
        for a in ('views','engaged','exposure','duration','retention','stay'):
            if r.get(a) not in [None,'']:row[a]=number(r[a],100 if a=='stay' else 1e12)
        if r.get('published'):row['published']=dt.date.fromisoformat(r['published'][:10]).isoformat()
        row['period']=string(r.get('period','lifetime'),55)
        if k!='reference':key.append(row['period'])
        if k=='reference':
            row.update(domain=string(r['domain']),inspection=string(r['inspection']),opening=string(r['opening'],400),payoff=string(r['payoff'],400),test=string(r['test'],550))
            if row['inspection'] not in ['frames','video','video_audio']:raise ValueError('Metadata is not visual evidence')
            row['marks']=[number(x,600) for x in r['marks']]
            if len(set(row['marks']))<2:raise ValueError('At least two timestamps required')
            if 'peer' in r:row['peer']=vid(r['peer'])
    elif k=='payout':
        provider=string(r['provider'],60)
        post=string(r['video'],180)
        if r.get('network','youtube')=='youtube':post=vid(post)
        row.update(provider=provider,network=string(r.get('network','youtube')),campaign=string(r['campaign'],180),video=post,
           status=string(r['status']).lower(),currency=string(r['currency'],3).upper(),submission=string(r.get('submission',post),180))
        if not re.fullmatch('[A-Z]{3}',row['currency']):raise ValueError('Currency must be an ISO code')
        if row['status'] not in ('pending','approved','rejected','reversed','deleted'):raise ValueError('Unknown approval status')
        if r.get('terms_at'):date(r['terms_at']);row['terms_at']=r['terms_at']
        if r.get('threshold') is not None:row['threshold']=int(number(r['threshold']))
        for field in ('received','pending','estimated','reversed','cpm','minimum','cap','after_budget','earned_before_budget'):
            if r.get(field) not in ('',None):row[field]=money(r[field])
        if r.get('tracked') not in (None,''):row['tracked']=number(r['tracked'])
        for field in ('reason','expected','receipt'):
            if r.get(field):row[field]=string(r[field],250)
        key=[k,provider.casefold(),row['network'],row['campaign'],post,row['submission']]
    elif k=='campaign':
        row.update(provider=string(r['provider']),campaign=string(r['campaign'],180),brief=string(r['brief'],3400),domain=string(r['domain']),url=string(r['url'],800))
        if not row['url'].startswith('https://'):raise ValueError('Use an official campaign URL')
        key=[k,row['provider'],row['campaign']]
    elif k=='health':
        row.update(service=string(r['service']),message=string(r['message'],420),ok=r['ok'] is True)
        key=[k,row['service']]
    else:raise ValueError('Unknown record kind')
    row['key']=digest(key)
    return row
def ingest(rows,origin):
    cleaned=[clean(r) for r in rows]
    path=ROOT/'events'/(digest(cleaned)+'.json')
    if not path.exists():c.save(path,{'origin':Path(origin).name,'items':cleaned})
    return len(cleaned)
def latest():
    bykey={};terms={}
    for f in (ROOT/'events').glob('*.json'):
        for row in c.read(f)['items']:
            ident=row['key']
            if row.get('terms_at') and (ident not in terms or date(terms[ident]['terms_at'])<date(row['terms_at'])):
                terms[ident]={k:row[k] for k in ('cpm','minimum','cap','threshold','terms_at','receipt') if k in row}
            if ident not in bykey or date(bykey[ident]['at'])<date(row['at']) or (row['at']==bykey[ident]['at'] and len(row)>len(bykey[ident])):bykey[ident]=row
    for k,t in terms.items():bykey[k].update(t)
    return sorted(bykey.values(),key=lambda r:date(r['at']),reverse=True)
def reconcile():
    rows=latest()
    pay=[x for x in rows if x['kind']=='payout']
    posts={x['video']:x for x in rows if x['kind']=='studio' and x['period']=='lifetime'}
    grouped={};video_pay={}
    for x in pay:
        key=(x['provider'],x['campaign'],x['currency'])
        g=grouped.setdefault(key,dict(provider=key[0],campaign=key[1],currency=key[2],pending=Decimal('0'),received=Decimal('0'),known=0,approved=0,rejected=0,waiting=0,clips=0,settled=0,disputed=0,thresholds=[],high=None,qualified=0))
        g['clips']+=1
        if x['status']=='approved':g['approved']+=1
        if x['status']=='rejected':g['rejected']+=1
        if x['status']=='pending':g['waiting']+=1
        if 'threshold' in x and x.get('tracked') is not None and x['status'] in ('pending','approved'):
            g['thresholds'].append(x['threshold'])
            g['high']=max(g['high'] or 0,x['tracked'])
            x['gap']=max(0,x['threshold']-x['tracked'])
            if not x['gap']:g['qualified']+=1
        if 'received' in x:
            g['known']+=1
            g['received']+=Decimal(x['received'])-Decimal(x.get('reversed','0'))
            if Decimal(x['received'])>0 and x['status']=='approved' and Decimal(x.get('pending','0'))==0 and Decimal(x.get('reversed','0'))==0:g['settled']+=1
        if x['status']=='approved':g['pending']+=Decimal(x.get('pending','0'))
        if x.get('reason') and re.search('bot|fraud|invalid traffic',x['reason'],re.I):g['disputed']+=1
        if x['network']=='youtube':video_pay.setdefault(x['video'],[]).append(x)
    groups=[]
    for g in grouped.values():
        thresholds=g.pop('thresholds')
        g.update(terms_count=len(thresholds),threshold=thresholds[0] if len(set(thresholds))==1 else None)
        g.update(pending=str(g['pending']),per_settled=str(round(g['received']/g['settled'],2)) if g['settled'] else None,received=str(g['received']))
        groups.append(g)
    return posts,video_pay,groups,rows
def linkage():
    return c.read(ROOT/'links.json',{})
def link(pid,v,post):
    pid=c.valid(pid);v=c.valid(v);post=vid(post)
    p=c.fetch(pid);ver=next(y for y in p['versions'] if y['id']==v)
    row=next(y for y in latest() if y['kind']=='studio' and y['video']==post)
    if not ver['passed'] or ver['status']!='Reviewed':raise ValueError('Review the finished export first.')
    if row.get('handle','').casefold().lstrip('@')!=p['channel'].casefold().lstrip('@') and p['channel']!=row['channel']:raise ValueError('Channel mismatch. Use your exact handle or channel ID.')
    links=linkage()
    if post in links or any(x['hash']==ver['hash'] for x in links.values()):raise ValueError('Post or edit already linked.')
    links[post]={'id':pid,'version':v,'hash':ver['hash'],'scope':rank.scope(p),'profile':p['profile'],'features':ver['features'],'at':now()}
    c.save(ROOT/'links.json',links)
def training():
    posts,pay,groups,rows=reconcile()
    clips=[];revenue={};links=linkage()
    for video,ref in links.items():
        if video not in posts:continue
        payment=pay.get(video,[])
        if any(x['status'] in ('rejected','reversed','deleted') or x.get('reason') for x in payment):continue
        met=next((x for x in rows if x.get('video')==video and x['kind']=='studio' and x.get('period')=='24h' and x['channel']==posts[video]['channel'] and all(k in x for k in ('stay','retention')) and ('engaged' in x or 'exposure' in x)),None)
        if met:clips.append(dict(ref,**{k:met[k] for k in ('exposure','engaged','stay','retention') if k in met},post=video,created=posts[video].get('published',met['at'][:10])+'T00:00:00+05:30'))
        if len(payment)!=1:continue
        x=payment[0]
        if x['status']=='approved' and 'received' in x and Decimal(x.get('pending','0'))==0 and Decimal(x['received'])>0 and not Decimal(x.get('reversed','0')):
            cohort=(ref['scope'],x['provider'],x['campaign'],x['currency'])
            revenue.setdefault(cohort,[]).append((float(x['received']),ref['features'],posts[video].get('published',x['at'][:10])+'T00:00:00+05:30'))
    experiments=[]
    for key,obs in revenue.items():
        obs.sort(key=lambda x:date(x[2]))
        tip=dict(scope=key[0],provider=key[1],campaign=key[2],currency=key[3],n=len(obs),active=False)
        if len(obs)>=12:
            train=obs[:-4];test=obs[-4:]
            sortedrows=sorted(train,key=lambda x:x[0]);n=len(train)//2
            if sortedrows[n-1][0]<sortedrows[-n][0]:
                diffs=[rank.mean([r[1][i] for r in sortedrows[-n:]])-rank.mean([r[1][i] for r in sortedrows[:n]]) for i in range(len(rank.KEYS))]
                i=max(range(len(diffs)),key=lambda k:abs(diffs[k]))
                wins=sum((a[0]-b[0])*(a[1][i]-b[1][i])*diffs[i]>0 for j,a in enumerate(test) for b in test[j+1:])
                tip.update(signal=rank.KEYS[i],direction='more' if diffs[i]>0 else 'less',held_out=wins,active=wins>=5 and abs(diffs[i])>=.1)
        experiments.append(tip)
    return sorted(clips,key=lambda r:date(r['created'])),experiments
def insight(p):
    posts,pay,groups,rows=reconcile()
    dom=p['domain'].casefold();handle=p['channel'].casefold().lstrip('@')
    def same(x):return x.get('domain','').casefold()==dom
    comparable=[x for x in rows if x['kind']=='reference' and same(x) and 0<=date(now())-date(x['at'])<30*86400]
    _,exp=training()
    return dict(watched_examples=comparable[:6],campaigns=[x for x in rows if x['kind']=='campaign' and same(x)][:4],
        paid_patterns=[x for x in exp if x['scope']==rank.scope(p) and x['active'] and x['campaign']==p.get('campaign') and x['provider']==p.get('provider')],
        decisions=[x for x in groups if any(y['provider']==x['provider'] and y['campaign']==x['campaign'] and posts.get(y['video'],{}).get('handle','').casefold().lstrip('@')==handle for arr in pay.values() for y in arr)][:5],
        cautions='Treat observations as hypotheses. Never copy a sequence. Do not train on rejected traffic, expected money, missing values or cross-channel comparisons.')
def register_feed(tag,name,domain):
    if not re.fullmatch(r'UC[A-Za-z0-9_-]{22}',tag):raise ValueError('Check channel ID.')
    with c.LOCK:
        rows=c.read(ROOT/'watch.json',[])
        if not any(r['channel']==tag and r['domain'].casefold()==domain.casefold() for r in rows):
            rows.append(dict(channel=tag,name=string(name),domain=string(domain)))
            c.save(ROOT/'watch.json',rows)
def initialize():
    for d in ('Inbox','Jobs','Answers','References','Providers'):(SHARED/d).mkdir(parents=True,exist_ok=True)
def csvrows(file,spec):
    fields=spec['fields']
    with file.open(encoding='utf-8-sig',newline='') as f:
        for line in csv.DictReader(f):
            r={k:line[v].strip() for k,v in fields.items()}
            r.update(kind='payout',provider=spec['provider'],network=spec.get('network','youtube'))
            r['status']=spec.get('states',{}).get(r['status'],r['status'])
            yield r
def consume():
    index=c.read(ROOT/'imports.json',{});changes=False;issues=[]
    for base in paths():
        for file in (base/'Inbox').glob('*.json'):
            key=file.name+':'+str(file.stat().st_mtime_ns)
            if key in index:continue
            try:
                if file.stat().st_size>5000000:raise ValueError('Too large')
                data=c.read(file);n=ingest(data['items'],file)
                for y in data.get('feeds',[]):register_feed(y['channel'],y['name'],y['domain'])
                index[key]=n;changes=True
            except Exception as ex:issues.append(file.name+' · '+str(ex)[:100])
        for spec in (base/'Providers').glob('*/map.json'):
            for file in spec.parent.glob('*.csv'):
                key=spec.parent.name+':'+file.name+':'+str(file.stat().st_mtime_ns)
                if key in index:continue
                try:
                    n=ingest(list(csvrows(file,c.read(spec))),file)
                    index[key]=n;changes=True
                except Exception as ex:issues.append(file.name+' · '+str(ex)[:100])
    if changes:c.save(ROOT/'imports.json',index)
    links=linkage()
    candidates=[x for x in latest() if x['kind']=='studio' and x.get('export') and x['video'] not in links]
    for x in candidates:
        matches=[(p['id'],v['id']) for p in c.jobs() for v in p['versions'] if v['id']==x['export'] and v['status']=='Reviewed']
        if len(matches)==1:
            try:link(*matches[0],x['video']);changes=True
            except Exception as e:issues.append('Match '+x['video']+' / '+str(e)[:80])
    if changes:c.learn(True)
    if issues!=c.read(ROOT/'errors.json',[]):c.save(ROOT/'errors.json',issues)
    return issues
