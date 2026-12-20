import core as c, connect, editor, youtube
from urllib.parse import parse_qs
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from urllib.parse import urlsplit,unquote
import json,os,sys,re,threading,shutil,traceback,webbrowser,subprocess,time,urllib.request,xml.etree.ElementTree as XML
from pathlib import Path
PORT=int(os.getenv("CUTROOM_PORT","8775"))
HOST="127.0.0.1:"+str(PORT)
URL="http://"+HOST
ACTIVE=('Analyzing','Queued','Rendering')
def feeds():
    day=c.stamp()[:10]
    sources=c.read(c.ROOT/'watch.json',[])
    for item in sources:
        path=c.ROOT/'references'/day/(item['channel']+'.json')
        if path.exists() and (not c.read(path).get('error') or time.time()-path.stat().st_mtime<10800):continue
        try:
            addr='https://www.youtube.com/feeds/videos.xml?channel_id='+item['channel']
            with urllib.request.urlopen(addr,timeout=12) as resp:root=XML.fromstring(resp.read(2000000))
            rows=[]
            for entry in root.findall('{*}entry')[:12]:
                vid=entry.findtext('{*}videoId','')
                if re.fullmatch('[A-Za-z0-9_-]{11}',vid):
                    stat=entry.find('.//{*}statistics')
                    rows.append(dict(title=entry.findtext('{*}title','')[:150],video=vid,posted=entry.findtext('{*}published',''),views=stat.get('views') if stat is not None else None))
            if not rows:raise ValueError('Empty public feed')
            for prev in sorted((c.ROOT/'references').glob('*/'+path.name),reverse=True):
                if prev==path:continue
                prior={r['video']:r for r in c.read(prev).get('items',[])}
                if prior:
                    for r in rows:
                        old=prior.get(r['video'],{})
                        if old.get('views') and r.get('views'):r['delta']=int(r['views'])-int(old['views'])
                    break
            c.save(path,dict(at=c.stamp(),channel=item['channel'],domain=item['domain'],items=rows))
        except Exception as e:c.save(path,dict(at=c.stamp(),channel=item['channel'],domain=item['domain'],items=[],error=str(e)[:160]))
def daily():
    due=0
    while True:
        try:
            with c.LOCK:connect.consume();editor.collect()
            if time.monotonic()>=due:
                due=time.monotonic()+600
                c.learn()
                threading.Thread(target=remote,daemon=True).start()
        except Exception:traceback.print_exc()
        time.sleep(40)
REMOTE=threading.Lock()
def remote(force=False):
    if not REMOTE.acquire(False):return
    try:
        youtube.sync(force)
        feeds()
        editor.study_batch()
    finally:REMOTE.release()
def listing():
    ps=[{k:p[k] for k in ('id','name','domain','platform','profile','channel','ratio','created','status','message')}|dict(count=len(p['sources']),versions=len(p['versions'])) for p in c.jobs()]
    watch=c.read(c.ROOT/'watch.json',[])
    day=c.stamp()[:10]
    for item in watch:item.update(c.read(c.ROOT/'references'/day/(item['channel']+'.json'),{}))
    return dict(projects=ps,stats=c.learn(),tools=c.check(),watch=watch,data=editor.current(),google=youtube.status())
def action(d):
    act=d['action']
    if act=='new':
        p=c.new(d);return p
    if act=='refresh':return c.learn(True)
    if act=='sync':
        connect.consume();editor.collect()
        threading.Thread(target=remote,args=(True,),daemon=True).start()
        return {}
    if act=='login-status':return dict(state=editor.login_state())
    if act=='google':return dict(url=youtube.authorize(d['client'],URL))
    if act=='disconnect':youtube.disconnect(d['channel']);return {}
    if act=='watch':
        rows=c.read(c.ROOT/'watch.json',[])
        tag=d['channel'].strip()
        if not re.fullmatch('UC[A-Za-z0-9_-]{22}',tag):raise ValueError('Use the 24-character public YouTube channel ID starting with UC.')
        connect.register_feed(tag,tag,d['domain'].strip()[:60])
        threading.Thread(target=feeds,daemon=True).start()
        return {}
    p=c.fetch(d['id'])
    if p['status'] in ACTIVE:raise ValueError('Processing this project. Please wait.')
    if act=='analyze':
        if not p['sources']:raise ValueError('Choose at least one source.')
        if p['plan'] is not None:raise ValueError('Create a new project to change the source set.')
        c.enqueue(p,'analyze')
    elif act in ('save','render'):
        if not p['plan']:raise ValueError('Analyze sources first.')
        plan=d['plan']
        if not isinstance(plan.get('segments'),list) or any(s['source'] not in {x['id'] for x in p['sources']} for s in plan['segments']):raise ValueError('Check the timeline sources.')
        if len(plan.get('segments',[]))>32:raise ValueError('Up to 32 segments per edit.')
        p['plan']=plan
        c.state(p,'Ready','Saved on this laptop')
        if act=='render':c.enqueue(p,'render')
    elif act=='restore':
        p['plan']=c.read(c.project(p['id'])/'versions'/c.valid(d['version'])/'edit.json')['plan']
        c.state(p,'Ready','Restored a copy of this edit')
    elif act=='ai':editor.enqueue(p);editor.collect()
    elif act=='suggestion':editor.collect();return editor.response(p)
    elif act=='apply-ai':return editor.apply(p)
    elif act=='link':connect.link(p['id'],d['version'],d['post']);c.learn(True)
    elif act=='record':c.record(p,d)
    elif act=='packet':return dict(path=c.packet(p))
    else:raise ValueError('Unknown action.')
    return p
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def end_headers(self):
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob:; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
        super().end_headers()
    def reply(self,data,status=200):
        body=json.dumps(data,ensure_ascii=False,allow_nan=False).encode('utf8')
        self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    def sendfile(self,path,kind,download=False):
        if not path.is_file():return self.send_error(404)
        size=path.stat().st_size
        a,b=0,size-1
        r=re.fullmatch(r'bytes=(\d+)-(\d*)',self.headers.get('Range',''))
        if r:
            a=int(r[1]);b=min(int(r[2]),b) if r[2] else b
            if a>b:return self.send_error(416)
        self.send_response(206 if r else 200)
        if r:self.send_header('Content-Range',f'bytes {a}-{b}/{size}')
        self.send_header('Accept-Ranges','bytes')
        self.send_header('Content-Length',str(b-a+1));self.send_header('Content-Type',kind)
        if download:self.send_header('Content-Disposition','attachment; filename="'+('cutroom-'+path.parent.name+'.mp4' if path.name=='cut.mp4' else path.name)+'"')
        self.end_headers()
        left=b-a+1
        with path.open('rb') as f:
            f.seek(a)
            while left>0:
                chunk=f.read(min(left,256*1024))
                if not chunk:break
                self.wfile.write(chunk);left-=len(chunk)
    def do_GET(self):
        try:
            if self.headers.get('Host')!=HOST:return self.send_error(403)
            path=urlsplit(self.path).path
            if path=='/':path='/index.html'
            if path in ('/index.html','/style.css','/ui.js'):
                return self.sendfile(c.BASE/path[1:],{'/index.html':'text/html; charset=utf-8','/style.css':'text/css','/ui.js':'application/javascript; charset=utf-8'}[path])
            if path=='/oauth/youtube':
                try:channel=youtube.finish(parse_qs(urlsplit(self.path).query))
                except Exception:return self.reply({'error':'Could not connect. Reopen Connections and try again.'},400)
                threading.Thread(target=youtube.sync,args=(True,),daemon=True).start()
                self.send_response(303);self.send_header('Location','/#system');self.end_headers();return
            if path=='/api':return self.reply(listing())
            if path=='/health':return self.reply({'app':'Cutroom','version':2,'root':str(c.BASE)})
            if re.fullmatch('/p/[a-f0-9]{16}',path):return self.reply(c.fetch(path[3:]))
            m=re.fullmatch('/words/([a-f0-9]{16})/([a-f0-9]{16})',path)
            if m:
                d=c.sig(c.fetch(m[1]),m[2])
                return self.reply({k:d[k] for k in ['words','cuts','warnings']})
            m=re.fullmatch('/media/([a-f0-9]{16})/(sources|versions)/([a-f0-9]{16})/(proxy.mp4|[a-f0-9]{16}.jpg|cut.mp4|captions.ass|captions.srt|checks.json|edit.json)',path)
            if m:
                file=c.project(m[1])/m[2]/m[3]/m[4]
                return self.sendfile(file,{'.jpg':'image/jpeg','.mp4':'video/mp4','.ass':'text/plain','.srt':'text/plain','.json':'application/json'}[file.suffix],urlsplit(self.path).query=='download')
            self.send_error(404)
        except (ConnectionAbortedError,BrokenPipeError,ConnectionResetError):pass
        except Exception as e:self.reply(dict(error=str(e)),400)
    def do_POST(self):
        try:
            if self.headers.get('Host')!=HOST or self.headers.get('Origin') not in (URL,None) or self.headers.get('X-Cutroom')!='1':return self.send_error(403)
            length=int(self.headers['Content-Length'])
            if self.path=='/api' and 0<length<16000000:
                d=json.loads(self.rfile.read(length))
                with c.LOCK:return self.reply(action(d))
            m=re.fullmatch('/import/([a-f0-9]{16})',self.path)
            if not m:return self.send_error(400)
            p=c.fetch(m[1]);name=Path(unquote(self.headers.get('X-Name','source.mp4'))).name[:200]
            if p['status']!='Importing':raise ValueError('Source list is locked.')
            if length<=0 or length>shutil.disk_usage(c.ROOT).free-2**30:raise ValueError('Insufficient disk space or empty file.')
            sid=c.uid();folder=c.project(p['id'])/'sources'/sid
            folder.mkdir(parents=True)
            with (folder/'original').open('xb') as out:
                while length:
                    chunk=self.rfile.read(min(length,2**20))
                    if not chunk:raise ValueError('Incomplete file.')
                    out.write(chunk);length-=len(chunk)
            with c.LOCK:
                p=c.fetch(m[1]);p['sources'].append({'id':sid,'name':name});c.update(p)
            self.reply({'id':sid})
        except Exception as e:self.reply({'error':str(e) or 'Invalid request.'},400)
def serve():
    try:server=ThreadingHTTPServer(('127.0.0.1',PORT),Handler)
    except OSError:
        try:
            with urllib.request.urlopen(URL+'/health',timeout=2) as f:
                if json.load(f).get('root')!=str(c.BASE):raise ValueError('Another copy owns this port. Close it or set CUTROOM_PORT.')
        except Exception:raise RuntimeError('Port busy. Close the other copy or set CUTROOM_PORT to a free port.')
        if '--open' in sys.argv:webbrowser.open(URL)
        return
    connect.initialize()
    with c.LOCK:connect.consume();editor.collect()
    for p in c.jobs():
        if p['status'] in ACTIVE:c.state(p,'Needs attention','Interrupted. Run analysis or export again.')
    threading.Thread(target=c.worker,daemon=True).start()
    if '--check' not in sys.argv and not os.getenv('CUTROOM_DATA'):threading.Thread(target=daily,daemon=True).start()
    print('Cutroom running at '+URL+'  |  Keep this window open. Ctrl+C stops the server.',flush=True)
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    with urllib.request.urlopen(URL+'/health',timeout=5) as f:
        if json.load(f).get('root')!=str(c.BASE):raise RuntimeError('Unexpected server location')
    for path in ['/','/ui.js','/style.css','/api']:
        with urllib.request.urlopen(URL+path,timeout=5) as f:
            if not f.read():raise RuntimeError('Startup failed on '+path)
    print('Local files and API ready.',flush=True)
    if '--check' in sys.argv:
        server.shutdown()
        server.server_close()
        return
    if '--open' in sys.argv:webbrowser.open(URL)
    try:
        while thread.is_alive():thread.join(1)
    except KeyboardInterrupt:server.shutdown()
    finally:server.server_close()
if __name__=='__main__':serve()
