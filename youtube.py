"""Optional read-only Google OAuth integration. Google project credentials stay on this PC."""
import base64,secrets,json,ctypes,os,time,hashlib,urllib.request,urllib.parse,datetime as dt,threading
from ctypes import wintypes as wt
import core as c,connect as cp
ROOT=c.ROOT/'google'
SCOPES='https://www.googleapis.com/auth/youtube.readonly https://www.googleapis.com/auth/yt-analytics.readonly'
STATE={};MUTEX=threading.Lock()
class Blob(ctypes.Structure):_fields_=[('size',wt.DWORD),('data',ctypes.POINTER(ctypes.c_ubyte))]
def dpapi(raw,encrypt=True):
    buf=ctypes.create_string_buffer(raw)
    src=Blob(len(raw),ctypes.cast(buf,ctypes.POINTER(ctypes.c_ubyte)));out=Blob()
    fn=ctypes.windll.crypt32.CryptProtectData if encrypt else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(src),None,None,None,None,1,ctypes.byref(out)):raise OSError('Windows protected storage unavailable.')
    try:return ctypes.string_at(out.data,out.size)
    finally:ctypes.windll.kernel32.LocalFree(ctypes.cast(out.data,ctypes.c_void_p))
def store(path,data):c.save(path,{'protected':base64.b64encode(dpapi(json.dumps(data).encode())).decode()})
def load(path):return json.loads(dpapi(base64.b64decode(c.read(path)['protected']),False))
def get(url,data=None,token=None):
    headers={'Authorization':'Bearer '+token} if token else {}
    request=urllib.request.Request(url,data=urllib.parse.urlencode(data).encode() if data else None,headers=headers)
    with urllib.request.urlopen(request,timeout=20) as f:return json.load(f)
def authorize(client,origin):
    app=client['installed']
    if not app['client_id'].endswith('.apps.googleusercontent.com'):raise ValueError('Choose a Google desktop OAuth client.')
    state=secrets.token_urlsafe(32);verifier=secrets.token_urlsafe(64)
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    redirect=origin+'/oauth/youtube'
    STATE.clear();STATE[state]=(time.time(),verifier,redirect,{k:app[k] for k in ['client_id','client_secret']})
    return 'https://accounts.google.com/o/oauth2/v2/auth?'+urllib.parse.urlencode(dict(client_id=app['client_id'],redirect_uri=redirect,response_type='code',access_type='offline',scope=SCOPES,state=state,prompt='select_account consent',code_challenge=challenge,code_challenge_method='S256'))
def api(route,args,token):
    base='https://youtubeanalytics.googleapis.com/v2/' if route=='reports' else 'https://www.googleapis.com/youtube/v3/'
    return get(base+route+'?'+urllib.parse.urlencode(args),token=token)
def me(access):
    who=api('channels',dict(mine='true',part='snippet,contentDetails'),access)['items']
    if len(who)!=1:raise ValueError('Authorize one channel at a time.')
    return who[0]
def finish(args):
    created,verifier,redirect,client=STATE.pop(args['state'][0])
    if time.time()-created>600:raise ValueError('Authorization expired')
    auth=get('https://oauth2.googleapis.com/token',dict(**client,grant_type='authorization_code',code=args['code'][0],redirect_uri=redirect,code_verifier=verifier))
    channel=me(auth['access_token'])
    tag=channel['id'];store(ROOT/(tag+'.token'),dict(**client,refresh_token=auth['refresh_token'],channel=tag))
    return tag
def report(ch,token,first,last):
    rows=[];index=1
    for _ in range(10):
        d=api('reports',dict(ids='channel=='+ch,startDate=str(first),endDate=str(last),metrics='views,engagedViews,averageViewPercentage,averageViewDuration',dimensions='video',sort='-views',maxResults=200,startIndex=index),token)
        names=[h['name'] for h in d['columnHeaders']]
        batch=d.get('rows',[])
        rows.extend(dict(zip(names,v)) for v in batch)
        if len(batch)<200:break
        index+=len(batch)
    return rows
def gather(cred):
    auth=get('https://oauth2.googleapis.com/token',{k:cred[k] for k in ('client_id','client_secret','refresh_token')}|{'grant_type':'refresh_token'})
    t=auth['access_token'];ch=me(t)
    if ch['id']!=cred['channel']:raise ValueError('Channel ID mismatch')
    handle=ch['snippet'].get('customUrl',ch['id'])
    uploads=ch['contentDetails']['relatedPlaylists']['uploads']
    args=dict(part='contentDetails',playlistId=uploads,maxResults=50)
    ids=[]
    for _ in range(5):
        page=api('playlistItems',args,t)
        ids.extend(row['contentDetails']['videoId'] for row in page['items'])
        if not page.get('nextPageToken'):break
        args['pageToken']=page['nextPageToken']
    records=[];at=c.stamp()
    last=dt.date.fromisoformat(at[:10])-dt.timedelta(days=4);first=last-dt.timedelta(days=27)
    metrics={r['video']:r for r in report(ch['id'],t,first,last)}
    for i in range(0,len(ids),50):
        for it in api('videos',dict(part='snippet,statistics,status',id=','.join(ids[i:i+50])),t)['items']:
            if it['status']['privacyStatus']!='public' or it['snippet']['channelId']!=ch['id']:continue
            video=it['id'];sn=it['snippet']
            values=dict(video=video,channel=ch['id'],title=sn['title'],published=sn['publishedAt'][:10],handle=handle,at=at)
            if 'viewCount' in it['statistics']:records.append(dict(values,kind='studio',views=int(it['statistics']['viewCount'])))
            if video in metrics:
                row=metrics[video]
                records.append(dict(values,kind='analytics',period=f'{first} to {last} PT',views=row['views'],engaged=row['engagedViews'],retention=row['averageViewPercentage']))
    return records
def sync(force=False):
    if not MUTEX.acquire(False):return
    try:
        for f in ROOT.glob('*.token'):
            status=f.with_suffix('.sync')
            history=c.read(status,{})
            if not force and history.get('day')==cp.day() and (history.get('ok') or time.time()-history['attempt']<10800):continue
            try:
                data=gather(load(f));cp.ingest(data,'youtube-oauth')
                out=dict(ok=True,message=str(len(data))+' public post and Analytics observations synced.')
            except Exception as ex:out=dict(ok=False,message='Read failed. Check consent, enabled APIs and connection. '+type(ex).__name__)
            c.save(status,dict(out,day=cp.day(),attempt=time.time(),at=c.stamp()))
    finally:MUTEX.release()
def status():return [dict(channel=f.stem,**c.read(f.with_suffix('.sync'),{'message':'Authorization saved. Sync pending.'})) for f in ROOT.glob('*.token')]
def disconnect(ch):
    for f in ROOT.glob('*.token'):
        if f.stem==ch:f.unlink();return
    raise ValueError('Unknown channel')

