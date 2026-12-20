"""Interpretable signal ranking. No probability or payout claims."""
import math,statistics as stats, bisect
from collections import defaultdict
KEYS=['Movement','Visual detail','Scene change','Voice coverage','Sound lift','Clean entry','Complete ending']
BASE={'Mixed':[15,12,8,15,12,18,20],'Voice':[4,5,3,26,8,25,29],'Performance':[9,9,5,14,23,18,22],'Visual':[30,23,17,0,12,10,8]}
def mean(a):return sum(a)/max(1,len(a))
def unit(x):return min(1,max(0,x))
def view(d):
    return [w['end'] for w in d['words']], [w['start'] for w in d['words']]
def feats(d,a,b,ix=None):
    ends,starts=ix or view(d)
    ws=d['words'][bisect.bisect_right(ends,a):bisect.bisect_left(starts,b)]
    i,j=int(a*4),math.ceil(b*4)
    fs=d['frames'][i:j];db=d['db'][i:j]
    cuts=bisect.bisect_left(d['cuts'],b)-bisect.bisect_left(d['cuts'],a)
    move=unit(mean([f[0] for f in fs])/20)
    detail=unit(mean([f[1] for f in fs])/50)
    sound=0 if not db else unit((max(db)-stats.median(db))/16)*unit((max(db)+48)/30)
    coverage=unit(sum(w['end']-w['start'] for w in ws)/(b-a))
    begin=unit(1-abs(a-ws[0]['start'])/1.1) if ws else float(any(abs(x-a)<.26 for x in d['cuts']) or a==0)
    end=(float(ws[-1]['text'].endswith(('.','?','!')))*.6+.4*unit(1-abs(b-ws[-1]['end'])/1.1)) if ws else float(any(abs(x-b)<.26 for x in d['cuts']) or b>=len(d['frames'])/4-.25)
    return [round(x,4) for x in (move,detail,unit(cuts*3/(b-a)),coverage,sound,begin,end)],ws
def score(x,w):return round(sum(a*b for a,b in zip(x,w)),2)
def scope(p):return ' • '.join(str(p[k]).strip().lower() for k in ('domain','channel','platform','profile','ratio'))
def learn(rows):
    groups=defaultdict(list)
    for r in rows:
        groups[r['scope']].append(r)
    models={}
    for key,items in groups.items():
        by_feed=[r for r in items if r.get('exposure',0)>=200]
        by_engaged=[r for r in items if r.get('engaged',0)>=200]
        basis='feed appearances' if len(by_feed)>=len(by_engaged) else 'engaged views'
        valid=by_feed if basis=='feed appearances' else by_engaged
        w=BASE[items[0]['profile']];adjusted=w[:]
        report=dict(basis=basis,total=len(items),eligible=len(valid),weights=w,active=False,note=f'Need 12 distinct posts with 200+ {basis} each at 24 hours.')
        if len(valid)>=12:
            train,test=valid[:-4],valid[-4:]
            def quality(r):return (r['stay']+min(100,r['retention']))/2
            mid=stats.median(map(quality,train))
            hi=[r for r in train if quality(r)>mid]
            lo=[r for r in train if quality(r)<=mid]
            if len(hi)>=3 and len(lo)>=3:
                delta=[mean([r['features'][i] for r in hi])-mean([r['features'][i] for r in lo]) for i in range(len(w))]
                raw=[max(0,v+max(-3,min(3,12*x))) for x,v in zip(delta,w)]
                adjusted=[round(x*100/sum(raw),3) for x in raw]
                def hits(ww):
                    return sum((quality(a)-quality(b))*(score(a['features'],ww)-score(b['features'],ww))>0 for i,a in enumerate(test) for b in test[i+1:])
                old,new=hits(w),hits(adjusted)
                use=new>old and new>=4
                report.update(active=use,weights=adjusted if use else w,note=f'Last four posts held aside. Baseline {old}/6 pairs, proposed {new}/6. '+('Small adjustment applied to new projects.' if use else 'Baseline retained.'))
            else:report['note']='Too little variation in the training outcomes.'
        models[key]=report
    return models
def shortlist(d,duration,target,weights):
    width=min(duration,float(target)); ix=view(d)
    pool={0.,max(0.,duration-width)}
    step=max(2,width/3)
    pool.update(i*step for i in range(int(duration/step)+1))
    pool.update(d['cuts'])
    ends=[]
    for i,w in enumerate(d['words']):
        if i==0 or d['words'][i-1]['text'].endswith(('?','!','.')) or w['start']-d['words'][i-1]['end']>.42:
            pool.add(max(0,w['start']-.09))
        if w['text'].endswith(('?','!','.')):ends.append(min(duration,w['end']+.1))
    possible=[]
    for a in sorted(pool):
        if duration-a<width*.72:continue
        b=min(duration,a+width)
        k=bisect.bisect_left(ends,b)
        nearby=[v for v in ends[max(0,k-1):k+1] if abs(v-b)<width*.22 and v-a>width*.7]
        if nearby:b=min(nearby,key=lambda v:abs(v-b))
        x,ws=feats(d,a,b,ix)
        if ws and ws[0]['start']<a: a=max(0,ws[0]['start']-.02)
        if ws and ws[-1]['end']>b: b=min(duration,ws[-1]['end']+.02)
        if b-a>180:b=a+180
        x,ws=feats(d,a,b,ix)
        order=sorted(range(len(x)),key=lambda i:x[i]*weights[i],reverse=True)
        possible.append(dict(start=round(a,3),end=round(b,3),score=score(x,weights),features=x,
          why=[KEYS[h] for h in order[:2] if x[h]*weights[h]>0],text=' '.join(w['text'] for w in ws)[:350]))
    out=[]
    for c in sorted(possible,key=lambda c:-c['score']):
        if all(c['end']<=v['start'] or c['start']>=v['end'] for v in out):out.append(c)
        if len(out)>=8:break
    return out
