'use strict';
const $=s=>document.querySelector(s),main=$('#main'),modal=$('#modal');
let p,db,src,words=[],tracks={},tick,timer,mode='edit',ver=0,dirty=false;
const h=s=>String(s??'').replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';');
const btn=(a,t,k='',i='')=>'<button type="button" class="'+k+'" data-act="'+a+'" data-i="'+i+'">'+t+'</button>';
const options=(o,x)=>Object.entries(o).map(([v,l])=>'<option value="'+h(v)+'" '+(v===x?'selected':'')+'>'+h(l)+'</option>').join('');
const pick=(name,label,o,x)=>'<label>'+label+'<select name="'+name+'">'+options(o,x)+'</select></label>';
const input=(name,label,ph='',value='',attr='')=>'<label>'+label+'<input name="'+name+'" placeholder="'+h(ph)+'" value="'+h(value)+'" '+attr+'></label>';
const short=t=>Math.round(t*100)/100;
const clock=t=>Math.floor(t/60)+':'+('0'+Math.floor(t%60)).slice(-2);
const busy=s=>['Queued','Analyzing','Rendering'].includes(s);
const tell=m=>{let t=$('#toast');t.hidden=false;t.textContent=m;clearTimeout(timer);timer=setTimeout(()=>t.hidden=true,4500)};
const err=e=>{if(modal.open && $('#error'))$('#error').textContent=e.message;else tell(e.message)};
const api=async(path='/api',opt={})=>{const r=await fetch(path,opt);let d=await r.json();if(!r.ok)throw Error(d.error||'Request failed');return d};
const post=(action,data={})=>api('/api',{method:'POST',headers:{'X-Cutroom':'1','Content-Type':'application/json'},body:JSON.stringify({id:p?.id,action,...data})});
function popup(title,body,go,cb){
 modal.innerHTML='<form><div class="row spread"><h2>'+title+'</h2>'+btn('close','Close','subtle')+'</div><div class="gap">'+body+'</div><div id="error" class="red gap"></div><div class="row end gap">'+btn('close','Cancel')+(go?'<button class="primary" type="submit">'+go+'</button>':'')+'</div></form>';
 modal.querySelector('form').onsubmit=async e=>{e.preventDefault();const f=e.target;if(!cb)return;$('#error').textContent='';const b=f.querySelector('[type=submit]');b.disabled=true;try{await cb(Object.fromEntries(new FormData(f)),f);modal.close()}catch(x){err(x)}finally{b.disabled=false}};
 modal.showModal()
}
function art(){
 let shapes='';for(let i=0;i<52;i++){let ht=24+Math.abs(Math.sin(i*.29)*Math.cos(i*.101))*165+Math.sin(i*.64)*16;let x=14+i*10;shapes+='<rect rx="3" x="'+x+'" y="'+(138-ht/2)+'" width="6" height="'+ht+'" fill="'+(i>=13&&i<=35?'#ff855c':'#657272')+'"/>'}
 return '<svg aria-hidden="true" viewBox="0 0 560 276">'+shapes+'<rect x="138" y="27" width="235" height="222" rx="10" stroke="#ff9069" fill="#ff7944" fill-opacity=".06" stroke-width="2"/><path d="M255 18v242" stroke="white" stroke-width="2"/><path d="M247 15h16l-8 13Z" fill="white"/><text x="255" y="273" text-anchor="middle" fill="#fff" font-family="monospace" font-size="12">00:14.20</text></svg>'
}
function home(){
 main.innerHTML='<section class="hero"><div><div class="eyebrow">Local video studio</div><h1>Find the cut.</h1><p>Compare moments across your footage, shape the story and export a captioned video.</p>'+btn('new','Choose footage &nbsp; ↗','cta')+'</div>'+art()+'</section><div class="row spread"><h2>Recent projects</h2><small>'+db.projects.length+' projects · '+db.tools.space+' GB free</small></div><div class="list">'+(db.projects.map(r=>'<a href="#p/'+r.id+'" class="card entry"><div class="poster">'+r.ratio+'</div><div><h3>'+h(r.name)+'</h3><small>'+h(r.domain)+' · '+h(r.channel)+' · '+h(r.platform)+'</small></div><div class="muted">'+r.count+' sources &nbsp; / &nbsp; '+r.versions+' exports</div><span class="pill '+(r.status==='Ready'?'ok':'orange')+'">'+h(r.status)+'</span><strong>↗</strong></a>').join('')||'<div class="empty">Add your first project to start a private edit.</div>')+'</div>';
 if(db.projects.some(r=>busy(r.status)))tick=setTimeout(route,3500);
}
function create(){
 let camps=[...db.data.campaigns];for(let b of db.data.briefs)if(!camps.some(z=>z.campaign===b.campaign&&z.provider===b.provider))camps.push(b);
 let choose=pick('campaignIndex','Campaign',{'none':'Independent project',...Object.fromEntries(camps.map((z,i)=>['x'+i,z.provider+' / '+z.campaign]))},'none');
 popup('New project','<div class="grid"><div class="drop full"><label>Source videos · select one or more<input type="file" name="files" accept="video/*,.mkv,.mov,.webm,.m4v" multiple required></label><small>A local copy is saved. Local review packets include the brief and transcript. If enabled, Codex can also receive candidate frames.</small></div>'+choose+input('name','Project name','e.g. The founder interview','','required maxlength=90')+input('domain','Niche · any topic','e.g. Science, food, comedy','','required')+input('channel','Channel or client','e.g. Studio A','','required')+input('platform','Destination','e.g. Instagram Reels','YouTube Shorts','required')+pick('profile','What carries the story?',{Mixed:'Mixed · words and visuals',Voice:'Speech · interviews, lessons',Performance:'Performance · music, live shows',Visual:'Action · demos, sports, silent video'})+pick('mode','Transcript',db.tools.english?{english:'Local English transcription',visual:'Skip speech · optional SRT / VTT'}:{visual:'Skip speech · optional SRT / VTT'})+pick('ratio','Output format',{'9:16':'Vertical · 9:16','1:1':'Square · 1:1','16:9':'Landscape · 16:9'})+input('target','Target length in seconds','','20','type="number" required min=3 max=180')+'<div class="full">'+pick('structure','Permitted edits',{continuous:'One continuous passage',same_source:'Multiple passages in one file',multi_source:'Combine authorized source files'})+'</div><label class="full">Brief, audience and editing rules<textarea name="brief" placeholder="What should a viewer see or understand by the end?"></textarea></label><label class="full">Fixed disclosure · vertical only<input name="disclosure" maxlength="68" placeholder="Optional on-screen text"></label><label class="full"><input type="checkbox" required>I have permission to use these sources for this edit.</label></div><div id="upload"></div>','Analyze footage',async(d,f)=>{
 let files=[...f.elements.files.files];delete d.files;if(d.ratio!=='9:16'&&d.disclosure)throw Error('Use a vertical project for fixed disclosures.');
 let item=camps[Number(d.campaignIndex.slice(1))];if(item){d.campaign=item.campaign;d.provider=item.provider}delete d.campaignIndex;
 let job=await post('new',d);
 for(let [i,file] of files.entries()){
 $('#upload').textContent='Copying '+(i+1)+' of '+files.length+' · '+file.name;
 await api('/import/'+job.id,{method:'POST',body:file,headers:{'X-Name':encodeURIComponent(file.name),'X-Cutroom':'1'}})
 }
 await post('analyze',{id:job.id});location.hash='p/'+job.id;
 })
 let field=modal.querySelector('[name=campaignIndex]');field.onchange=()=>{let x=camps[Number(field.value.slice(1))],b=db.data.briefs.find(y=>y.provider===x?.provider&&y.campaign===x.campaign);let tx=modal.querySelector('[name=brief]');if(tx.value===tx.dataset.last)tx.value="";if(b){if(!tx.value||tx.value===tx.dataset.last){tx.value=b.brief;tx.dataset.last=b.brief}modal.querySelector('[name=domain]').value=b.domain}else if(x)tell('No verified campaign brief yet. Check the current terms.')}
}
const when=t=>h((t||'').slice(0,16).replace('T',' '))+' IST';
const num=n=>n==null?'—':Number(n).toLocaleString('en-IN');
const videoLink=(v,t)=>'<a target="_blank" rel="noopener noreferrer" href="https://www.youtube.com/watch?v='+encodeURIComponent(v)+'">'+h(t)+'</a>';
const block=(title,body,action='')=>'<div class="card panel"><div class="row spread"><h2>'+title+'</h2>'+action+'</div><div class="gap">'+body+'</div></div>';
const tag=(v,good)=>'<span class="pill '+(good?'ok':'orange')+'">'+h(v)+'</span>';
const empty=t=>'<p class="empty">'+t+'</p>';
function health(){
 return db.data.health.map(z=>'<div class="dotline"><div class="row spread"><b>'+h(z.service)+'</b>'+(!z.ok?tag('Needs attention',false):Date.now()-Date.parse(z.at)>36*3600000?tag('Stale',false):tag('Observed',true))+'</div><small>'+when(z.at)+'</small><p>'+h(z.message)+'</p></div>').join('')+db.data.issues.map(v=>'<p class="red">'+h(v)+'</p>').join('')
}
function learning(){
 const s=db.stats,d=db.data;
 let totals=d.campaigns.map(x=>'<div class="dotline"><small>'+h(x.provider)+'</small><h3>'+h(x.campaign)+'</h3><p>'+x.approved+' approved · '+x.waiting+' waiting · '+x.rejected+' rejected</p><p><b>'+h(x.currency)+' '+h(x.known?x.received:'—')+'</b> received · '+h(x.pending)+' clearing</p><small>'+x.known+' of '+x.clips+' with a confirmed received amount'+(x.disputed?' · '+x.disputed+' traffic flags excluded':'')+'</small>'+(x.threshold?'<p>'+num(x.qualified)+' of '+x.terms_count+' clips with known thresholds reached '+num(x.threshold)+' tracked views. Best observed '+num(x.high)+'.</p>'+(x.high<x.threshold?'<small>Closest clip needs '+num(x.threshold-x.high)+' more tracked views. Check budget and eligibility before another edit.</small>':''):'')+'</div>').join('');
 let postRows=d.posts.map(x=>{
 let receipts=d.receipts.filter(r=>r.video===x.video&&r.network==='youtube');
 let day=d.firstDay.find(z=>z.video===x.video);
 return '<div class="dotline"><small>'+h(x.handle)+' · '+h(x.published)+' · '+(d.links[x.video]?'Linked edit':'No export match')+'</small><h3>'+videoLink(x.video,x.title)+'</h3><p>'+num(x.views)+' Studio views · '+when(x.at)+'</p>'+receipts.map(r=>'<p>'+tag(r.status,r.status==='approved')+' '+h(r.provider)+' · '+num(r.tracked)+' tracked · '+when(r.at)+'</p>'+(r.minimum?'<small>Locked terms · '+h(r.currency)+' '+h(r.cpm)+' per 1K · '+h(r.minimum)+' minimum'+(r.gap!=null?' · '+num(r.gap)+' views to threshold':'')+'</small>':'')+(r.reason?'<p class="red">'+h(r.reason)+'</p>':'')+(r.pending?'<p>'+h(r.currency)+' '+h(r.pending)+' clearing · expected '+h(r.expected||'')+'</p>':'')).join('')+(day?'<small>24h · Views '+num(day.views)+' · Engaged '+num(day.engaged)+' · Feed '+num(day.exposure)+' · Stayed '+num(day.stay)+'% · Viewed '+num(day.retention)+'%</small>':'')+'</div>'
 }).join('');
 let models=Object.entries(s.models).map(([k,m])=>'<div class="dotline"><h3>'+h(k)+'</h3><p>'+m.eligible+' of '+m.total+' meet '+h(m.basis||'sample')+' threshold · '+(m.active?'Adjusted':'Baseline')+'</p><small>'+h(m.note)+'</small>'+s.labels.map((l,i)=>'<small>'+h(l)+' · '+short(m.weights[i])+'%</small>').join('')+'</div>').join('');
 let paid=d.paid.map(y=>'<p>'+h(y.campaign)+' · '+y.n+' fully received · '+(y.active?h(y.direction+' '+y.signal):'no change')+'</p>').join('');
 let refs=d.references.map(r=>'<div class="dotline"><small>'+h(r.domain)+' · '+h(r.inspection)+' · '+when(r.at)+'</small><h3>'+videoLink(r.video,r.title)+'</h3><p>'+h(r.opening)+'</p><p>'+h(r.payoff)+'</p><small>Sampled at '+r.marks.map(short).join('s, ')+'s '+(r.peer?' · '+videoLink(r.peer,'Comparison'):'')+'</small><p><b>Test</b> · '+h(r.test)+'</p></div>').join('');
 let channels=db.watch.map(w=>'<div class="dotline"><b>'+h(w.domain)+' · '+h(w.name||w.channel)+'</b><small>'+h(w.channel)+'</small>'+(w.error?'<p>Feed unavailable. Retrying automatically. '+h(w.error)+'</p>':w.items?'<small>'+when(w.at)+'</small>'+w.items.slice(0,4).map(v=>'<p>'+videoLink(v.video,v.title)+'<small>'+h(v.posted.slice(0,10))+' · '+num(v.views)+' views'+(v.delta!=null?' · '+num(v.delta)+' since previous snapshot':'')+'</small></p>').join(''):'<p>Waiting for today’s check.</p>')+'</div>').join('');
 main.innerHTML='<div class="title"><h1>Learning</h1><p>'+d.posts.length+' channel posts · '+d.receipts.length+' submissions · '+Object.keys(d.links).length+' linked edits</p></div><div class="side"><div class="stack">'+block('Campaign earnings',totals||empty('No confirmed submissions.'))+block('Watched examples',refs||empty('No verified visual samples yet.'))+block('Posts and submissions',postRows||empty('Waiting for channel data.'))+block('Analytics windows',d.analytics.map(r=>'<div class="dotline">'+videoLink(r.video,r.title)+'<p>'+h(r.period)+' · '+num(r.engaged)+' engaged views · '+num(r.retention)+'% viewed</p></div>').join('')||empty('No separate reporting windows yet.'))+'</div><div class="stack">'+block('Last observations',health(),btn('sync','Refresh','small'))+block('What changed',models+paid+'<p>'+s.counts+' linked or historical first-day outcomes. Engagement needs 12 comparable posts with 200+ feed appearances each or a separate group with 200+ engaged views each. Earnings need 12 cleared, linked results in one campaign. The newest four test each change.</p><small>Examples inform the editor. Traffic flags and pending money cannot lift a score.</small>')+block('Public references',channels,btn('watch','+ Channel','small'))+block('Local studies',d.studies.map(r=>'<div class="dotline"><b>'+h(r.name)+'</b><p>'+h(r.domain)+' · '+r.scenes+' scenes · '+short(r.duration)+'s</p><small>'+h(r.opening)+'</small></div>').join('')+'<p>Permitted short videos in Exchange / References / [niche] are analysed automatically.</p>'+h(d.study_error.issue||''))+'</div></div>';
 tick=setTimeout(()=>{if(!modal.open)route().catch(err)},60000)
}
function system(){
 const x=db.tools,d=db.data;
 main.innerHTML='<div class="title"><h1>Connections</h1><p>Local processing · '+x.space+' GB free</p></div><div class="grid"><div class="stack">'+block('Daily checks',health()+'<p>Refresh reads new observations and starts local feeds, reference analysis and connected Google accounts. Only configured sources are checked.</p>',btn('sync','Refresh','small'))+block('YouTube Analytics',db.google.map(y=>'<div class="dotline"><b>'+h(y.channel)+'</b><p>'+h(y.message)+'</p>'+btn('disconnect','Forget on this PC','small',y.channel)+'</div>').join('')+'<p>'+(!db.google.length?'No Google API grant on this installation. ':'')+'Local observations can be imported separately. For direct read-only reports, connect each channel with a Google desktop OAuth client. Reports cover a rolling 28-day window.</p>'+btn('google','Connect Google account'))+block('Marketplaces','<p>Content Rewards uses signed-in dashboard observations. Additional provider mappings live in Exchange / Providers. No marketplace can publish or withdraw funds through Cutroom.</p>'+d.briefs.map(z=>'<details><summary>'+h(z.campaign)+'</summary><p>'+h(z.brief)+'</p><small>'+when(z.at)+'</small></details>').join(''))+'</div><div class="stack">'+block('Editorial review','<p>Each analysis saves a local review job. Enabling the optional Codex CLI sends project details, transcripts and candidate frames to the service. You review each suggestion before it replaces a draft.</p><p>'+h(d.cli?'Codex enabled. Check sign-in below.':'External review is inactive. You can edit and export locally.')+'</p>'+btn('login-status','Check ChatGPT sign-in','small'))+block('Processing engines',Object.entries({ffmpeg:'FFmpeg',ffprobe:'FFprobe',runtime:'Offline Python environment',english:'Faster-Whisper English',scenes:'PySceneDetect'}).map(([k,t])=>'<div class="row spread dotline"><span>'+t+'</span>'+tag(x[k]?'Found':'Missing',x[k])+'</div>').join('')+'<p>Keep Vault and Exchange private. See the README for optional offline transcription.</p>')+'</div></div>'
}
async function integration(a,i){
 if(a==='login-status'){tell('ChatGPT via Codex · '+(await post('login-status')).state);return}
 if(a==='sync'){await post('sync');await route();tell('Read the inbox. Online checks continue in the background.');return}
 if(a==='disconnect'){if(confirm('Remove this channel’s saved token on this PC?')){await post(a,{channel:i});await route()}return}
 if(a==='google')return popup('Read-only Analytics','<p>Choose a downloaded Desktop app client JSON. Cutroom keeps Google credentials protected by Windows. Select the right channel on Google’s consent page.</p><input type="file" name="client" required accept=".json">','Continue to Google',async(d,f)=>{let file=f.elements.client.files[0];if(file.size>64000)throw Error('Check the client file.');let res=await post(a,{client:JSON.parse(await file.text())});location.assign(res.url)});
 if(a==='link'){
 let d=(await api()).data,version=p.versions[ver].id;
 let link=Object.entries(d.links).find(([k,r])=>r.version===version);
 if(link)return tell('Already linked to '+link[0]);
 let posts=d.posts.filter(x=>!d.links[x.video]&&[x.handle,x.channel].some(t=>t?.replace(/^@/,'').toLowerCase()===p.channel.replace(/^@/,'').toLowerCase()));
 if(!posts.length)return tell('Waiting for a matching channel post. Check the exact project handle.');
 return popup('Match a published export','<p>Usually the original filename identifies your edit. Select the exact post if you renamed the file. Metrics follow automatically.</p>'+pick('post','Published post',{'':'Choose a post',...Object.fromEntries(posts.map(r=>[r.video,r.title+' / '+r.video]))}),'Link this export',async d=>{if(!d.post)throw Error('Select a post.');await post(a,{post:d.post,version});tell('Linked to the observed post.')})
 }
 if(dirty)await save();
 if(a==='ai'){p=await post('ai');tell('Review requested. Check the recommendation here.');return project()}
 let r=await post('suggestion');
 if(!r.decision)return tell(p.review_error||'Request a review for this draft first.');
 return popup('Editorial review','<p>'+h(r.decision.toUpperCase())+' · '+h(r.reason)+'</p>'+(r.plan?'<h3>'+h(r.plan.title)+'</h3>'+r.plan.segments.map(z=>'<p>'+h(segName(z.source))+' · '+short(z.start)+'s – '+short(z.end)+'s</p>').join('')+r.warnings.map(z=>'<p>'+h(z)+'</p>').join(''):''),r.plan?'Use this draft':'',async()=>{p=await post('apply-ai');src=null;project()})
}
const segName=id=>p.sources.find(s=>s.id===id)?.name||'Missing';
const media=(id,file,kind='sources')=>'/media/'+p.id+'/'+kind+'/'+id+'/'+file;
function shell(){
 return '<a href="#home" class="crumb">← All projects</a><div class="row spread title"><div><h1>'+h(p.name)+'</h1><p>'+h(p.domain)+' · '+h(p.channel)+' · '+h(p.platform)+' &nbsp; / &nbsp; '+p.ratio+'</p></div>'+(p.plan?'<div class="tabs">'+btn('edit','Edit',mode==='edit'?'active':'')+btn('versions','Exports ('+p.versions.length+')',mode==='versions'?'active':'')+'</div>':'')+'</div>'
}
// These controls change the draft only. Existing versions keep their own recipe and subtitle files.
const subtitleLooks={
 music:  ['segoe','gold','highlight','outline',86],
 gaming: ['verdana','cyan','highlight','box',82],
 reveal: ['segoe','gold','reveal','outline',88],
 plain:  ['segoe','white','static','outline',76]
};
const presetFields=['font','accent','motion','backing','scale'];
const sampleColors={gold:'#FFD449',cyan:'#50D7EC',mint:'#70F2B8',rose:'#FFADC9',white:'#FFFFFF'};
function captionControls(plan){
 const pickAuto=(key,label,values)=>pick(key,label,{auto:'Preset',...values},plan[key]||'auto');
 return '<div class="grid captionGrid">'+
  pick('layout','Framing',{soft:'Blurred fill',fit:'Fit full frame',crop:'Crop to fill'},plan.layout)+
  pick('style','Subtitle preset',{music:'Music · lyrics',gaming:'Gaming · boxed',reveal:'Reveal · word build',plain:'Clean · still',off:'No subtitles'},plan.style)+
  '</div><div id="captionOptions" class="stack">'+
  '<div class="capSample"><div class="sampleLabel"><span>Style sample</span>'+btn('sample','Replay','small')+'</div><div id="sampleLine" aria-hidden="true"></div><div id="sampleNote"></div></div>'+
  '<div class="grid captionGrid">'+pick('position','Subtitle position',{lower:'Lower',middle:'Middle',upper:'Upper'},plan.position)+
  pickAuto('motion','Animation',{highlight:'Word highlight',reveal:'Build phrase',pulse:'Pulse',static:'Still phrase'})+'</div>'+
  '<details><summary>Font, color and timing</summary><div class="grid captionGrid gap">'+
  pickAuto('font','Bold typeface',{segoe:'Segoe UI',verdana:'Verdana',dejavu:'DejaVu Sans'})+
  pickAuto('scale','Text size',{regular:'Regular',large:'Large',xl:'Extra large'})+
  pickAuto('accent','Active word',{gold:'Gold',cyan:'Cyan',mint:'Mint',rose:'Rose',white:'White'})+
  pickAuto('backing','Contrast',{outline:'Dark outline',box:'Dark box'})+
  '</div><div class="gap">'+input('caption_shift_ms','All subtitles · shift in ms','0',plan.caption_shift_ms??0,'type="number" min="-1500" max="1500" step="1" required')+
  '<small>Negative starts earlier. Positive starts later. Source times stay unchanged.</small></div></details></div>'+
  '<details><summary>'+(p.disclosure?'Disclosure and ending':'Ending credit')+'</summary><div class="stack gap">'+
  (p.disclosure?pick('disclosure_position','Disclosure position',{upper:'Upper',legacy:'Lower · original'},plan.disclosure_position||'upper')+
   '<small>“'+h(p.disclosure)+'” remains visible throughout.</small>':'')+
  input('end_credit','Ending credit','Optional · verified show or song',plan.end_credit||'','maxlength="54"')+
  '<small>Shown at the top for the last 2.4 seconds, without extending playback.'+(plan.second_card?' Replaces “'+h(plan.second_card)+'” during that interval.':'')+'</small></div></details>'+
  '<small>'+h(p.ratio)+' · 30 fps · The player shows the source. Render to check the exact timing, appearance and placement.</small>';
}
function previewCaptions(){
 const plan=p.plan,container=$('#captionOptions');
 if(!container)return;
 container.hidden=plan.style==='off';
 if(container.hidden)return;
 const defaults=subtitleLooks[plan.style]||subtitleLooks.plain;
 const [font,accent,motion,backing,scale]=presetFields.map((k,i)=>!plan[k]||plan[k]==='auto'?defaults[i]:plan[k]);
 const face={segoe:'Segoe UI',verdana:'Verdana',dejavu:'DejaVu Sans'}[font];
 const size={regular:70,large:86,xl:96}[scale]||defaults[4],line=$('#sampleLine');
 const example={music:'Hear that harmony',gaming:'One last try',reveal:'Then it happened',plain:'Keep it simple'}[plan.style];
 const phrase=document.createElement('span');
 phrase.className='captionExample';
 phrase.dataset.motion=motion;
 phrase.dataset.backing=backing;
 phrase.style.setProperty('--ink',sampleColors[accent]);
 if(accent==='white'&&motion!=='static')phrase.style.color='#B8BEC8';
 phrase.style.fontFamily='"'+face+'",sans-serif';
 phrase.style.fontSize=(size/4)+'px';
 phrase.innerHTML=example.split(' ').map(token=>'<span>'+token+'</span>').join(' ');
 line.replaceChildren(phrase);
 $('#sampleNote').textContent=face+' Bold · '+(motion==='static'?'Still phrase':'Word effects need word timing');
}
function trackInfo(){
 const note=$('#trackInfo'),plan=p.plan;
 if(!note)return;
 const custom=plan.tracks?.[src]?.trim();
 note.textContent=plan.style==='off'?'Subtitles are off for this edit.':
  (plan.word_timing?.length?'Saved word times take priority. ': '')+
  (custom?'The export uses the imported track. The strip and transcript editor show automatic words.':
  'Review the source words and their timing before rendering. Amber marks uncertain words.');
}


const wordKey=i=>src+'-'+i;
const editedTime=(w,i)=>p.plan.timings?.[wordKey(i)]||w;
const uncertain=w=>w.p<.55||!!w.flags?.length;
function wordChanges(d,duration){
 const corrections={...p.plan.corrections},timings={...p.plan.timings};
 let previous=0;
 for(const [i,w] of words.entries()){
  const k=wordKey(i);
  if(Object.hasOwn(d,'word'+i)){
   const text=d['word'+i].trim();
   if(/[{}\\]/.test(text))throw Error('Use plain text for word '+(i+1)+'.');
   if(text!==w.text)corrections[k]=text;
   else delete corrections[k];
   const start=Number(d['start'+i]),end=Number(d['end'+i]);
   if(!d['start'+i]||!d['end'+i])throw Error('Word '+(i+1)+' needs a start and an end.');
   if(start!==w.start||end!==w.end)timings[k]={start,end};
   else delete timings[k];
  }
  if(corrections[k]==='')continue;
  const {start,end}=timings[k]||w;
  if(!(Number.isFinite(start)&&Number.isFinite(end)&&start>=0&&end>start&&end<=duration+.001))
   throw Error('Check the start and end of word '+(i+1)+' against the source length.');
  if(start<previous)throw Error('Word '+(i+1)+' overlaps the preceding word. Check both times.');
  previous=end;
 }
 return {corrections,timings};
}
function reviewWords(v){
 const plan=p.plan,source=p.sources.find(s=>s.id===src);
 v.pause();
 const from=Math.max(0,v.currentTime-20),to=Math.min(source.duration,from+100);
 const html=words.map((w,i)=>{
  const {start,end}=editedTime(w,i);
  if(end<from||start>to)return '';
  const flags=(w.flags||[]).map(x=>x.replaceAll('_',' '));
  if(w.p<.55&&!flags.includes('low confidence'))flags.unshift('low confidence');
  const timeField=(key,value)=>'<input aria-label="'+key+' of word '+(i+1)+'" type="number" min="0" step="0.001" required name="'+key+i+'" value="'+h(value)+'">';
  return '<div class="wordRow '+(uncertain(w)?'weakInput':'')+'"><label><span>'+(i+1)+'</span><input name="word'+i+'" aria-label="Word '+(i+1)+'" value="'+h(plan.corrections?.[wordKey(i)]??w.text)+'"></label>'+
   timeField('start',start)+timeField('end',end)+
   (source.audio?'<button type="button" data-hear="'+i+'" class="small" aria-label="Hear word '+(i+1)+' in context">Listen</button>':'<span></span>')+
   '<button type="button" data-reset="'+i+'" class="small" aria-label="Restore original word '+(i+1)+' and times">Reset</button>'+
   (flags.length||w.alternative?'<small>'+h(flags.join(' · '))+(w.alternative?' · Check against “'+h(w.alternative)+'”':'')+'</small>':'')+'</div>';
 }).join('');
 const warning=plan.tracks?.[src]?.trim()||plan.word_timing?.length?
  '<p class="box orange">Imported captions or saved word times take priority. These edits only affect the automatic transcript.</p>':'';
 const player=source.audio&&html?'<audio id="wordListen" preload="metadata" controls src="'+media(src,'proxy.mp4')+'"></audio>':'';
 popup('Review source words',warning+'<p>'+short(from)+'–'+short(to)+' s · Source time in seconds. Seek in the main player for another section.</p>'+
  '<small>Clear a word to omit it. Reset restores the original word and times. Check amber rows against the audio.</small>'+player+
  (html?'<div class="scroll wordTable"><div class="wordRow wordHead"><span>Word</span><span>Start</span><span>End</span></div>'+html+'</div>':
   '<p class="gap">No words in this range. Try another section or import a timed track.</p>'),
  html?'Keep corrections':'',d=>{Object.assign(plan,wordChanges(d,source.duration));mark();paintWords(v)});
 const listen=$('#wordListen'),fields=modal.querySelector('form').elements;
 if(listen)modal.addEventListener('close',()=>{listen.pause();listen.removeAttribute('src');listen.load()},{once:true});
 modal.querySelectorAll('[data-reset]').forEach(b=>b.onclick=()=>{
  const i=b.dataset.reset;
  for(const attr of ['word','start','end'])fields[attr+i].value=words[i][attr==='word'?'text':attr];
 });
 modal.querySelectorAll('[data-hear]').forEach(b=>b.onclick=()=>{
  const i=b.dataset.hear,start=fields['start'+i].valueAsNumber,end=fields['end'+i].valueAsNumber;
  if(!(start>=0&&end>start&&end<=source.duration+.001))return err(Error('Check the start and end before listening.'));
  $('#error').textContent='';
  listen.pause();
  listen.currentTime=Math.max(0,start-.4);
  listen.ontimeupdate=()=>{if(listen.currentTime>=end+.4){listen.pause();listen.ontimeupdate=null}};
  listen.play().catch(err);
 });
}
// An older single-passage edit may store words on the output clock beside a separate source SRT.
// Offer a reversible draft conversion only when every source cue still matches the word group.
function legacyTrack(plan,id){
 if(plan.segments.length!==1||!plan.word_timing?.length||plan.segments[0].source!==id)return null;
 const seg=plan.segments[0];
 const blocks=(plan.tracks?.[id]||'').trim().split(/\r?\n\s*\r?\n/);
 if(blocks.length!==plan.word_timing.length)return null;
 const cues=[],sourceSec=t=>Math.round((seg.start+t)*1000)/1000;
 const seconds=t=>Math.round(t.replace(',','.').split(':').reduce((n,v)=>n*60+Number(v),0)*1000)/1000;
 for(const [i,block] of blocks.entries()){
  const m=block.match(/^(?:\d+\s+)?(\d\d:\d\d:\d\d,\d{3})\s+-->\s+(\d\d:\d\d:\d\d,\d{3})\s+([\s\S]+)$/);
  const saved=plan.word_timing[i];
  if(!m||!Array.isArray(saved)||!saved.length)return null;
  const start=seconds(m[1]),end=seconds(m[2]),text=m[3].trim().replace(/\s+/g,' ');
  const mapped=saved.map(w=>({text:w.text,start:sourceSec(w.start),end:sourceSec(w.end)}));
  if(start<seg.start||end>seg.end||mapped[0].start!==start||mapped.at(-1).end!==end||mapped.map(w=>w.text).join(' ')!==text)return null;
  cues.push({start,end,text,words:mapped});
 }
 return JSON.stringify(cues,null,2);
}
function importCaptions(v){
 const plan=p.plan,legacy=!!plan.word_timing?.length,track=plan.tracks?.[src]||'';
 const converted=legacyTrack(plan,src);
 const legacyChoice=legacy?'<div class="box gap">'+(converted?'<button type="button" class="small" id="mapWords">Convert saved words to source JSON</button> ':'')+
  '<label><input type="checkbox" name="releaseWords">Replace the saved output word times for this edit</label>'+
  '<small>Leave this unchecked to keep the original wording and timing. Existing exported versions stay intact.</small></div>':'';
 popup('Source captions','<p>Paste source times for '+h(segName(src))+'. This track overrides the automatic transcript. Clear it to switch back.</p>'+
  '<details class="gap"><summary>Supported formats</summary><p>SRT or WebVTT with phrase timing, WebVTT with inline word timestamps, or a JSON array with start, end, text and optional words. Use seconds from the start of the source. Word effects need word timing.</p>'+
  '<pre class="mono trackFormat">[{"start":2,"end":3,"text":"One try","words":[{"start":2,"end":2.4,"text":"One"},{"start":2.4,"end":3,"text":"try"}]}]</pre></details>'+
  '<textarea class="mono gap" aria-label="Timed source captions" name="track" rows="9">'+h(track)+'</textarea>'+legacyChoice,
  'Use transcript',d=>{
   const value=d.track.trim();
   if(legacy&&!d.releaseWords&&value!==track.trim())throw Error('Confirm replacement of saved output word times before changing this track.');
   if(value.startsWith('[')){
    const entries=JSON.parse(value);
    if(!Array.isArray(entries)||!entries.length)throw Error('Include at least one source cue.');
   }
   if(legacy&&d.releaseWords)delete plan.word_timing;
   plan.tracks??={};
   plan.tracks[src]=legacy&&!d.releaseWords?track:value;
   if(value&&plan.style==='off'){plan.style='plain';$('[name=style]').value='plain'}
   mark();previewCaptions();trackInfo();paintWords(v);
  });
 if(converted)$('#mapWords').onclick=()=>{
  const fields=modal.querySelector('form').elements;
  if(fields.track.value.trim()!==track.trim())return err(Error('Reopen the original track to convert it without losing edits.'));
  fields.track.value=converted;
  fields.releaseWords.checked=true;
  $('#mapWords').disabled=true;
 };
}

function project(){
 if(busy(p.status)||!p.plan){
 main.innerHTML=shell()+'<div class="card pad stack"><h2>'+h(p.status)+'</h2><p>'+h(p.message)+'</p>'+(busy(p.status)?'<div class="progress"></div><small>Keep the local server running. You can switch projects while this finishes.</small>':btn('retry','Analyze sources','primary'))+p.sources.map(s=>'<div class="dotline">'+h(s.name)+'</div>').join('')+'</div>';
 if(busy(p.status))tick=setTimeout(async()=>{try{let id=p.id;let next=await api('/p/'+id);if(p?.id!==id)return;if(p.status==='Rendering'&&next.status==='Ready'){mode='versions';ver=0}p=next;project()}catch(e){err(e)}},1700);return}
 if(mode==='versions')return versions()
 let plan=p.plan;
 main.innerHTML=shell()+(p.status==='Needs attention'?'<div class="box red">'+h(p.message)+'</div>':'')+'<div class="side"><div><section class="play"><div class="row spread"><select id="source" aria-label="Select source">'+options(Object.fromEntries(p.sources.map(s=>[s.id,s.name])),src)+'</select><small id="time">Source · 1×</small></div><video id="player" controls playsinline preload="metadata"></video><div id="strip"></div></section><div class="row spread gap">'+btn('custom','＋ Use current position','small')+btn('correct','Review transcript','small')+btn('srt','SRT / VTT / JSON','small')+'</div><small id="trackInfo"></small><div class="row spread section"><h2>Candidate moments</h2><span class="pill">'+p.drafts.length+' windows</span></div><small>Ranked by local signals across '+p.sources.length+' source(s). Scores estimate fit with your profile, not future views.</small><div class="picks gap">'+p.drafts.map((c,i)=>'<div class="card pick"><img loading="lazy" src="'+media(c.source,c.id+'.jpg')+'" alt="Candidate '+(i+1)+'"><div><div class="row spread"><h3 class="number">'+clock(c.start)+' – '+clock(c.end)+'</h3><span class="pill">'+Math.round(c.score)+' / 100</span></div><small>'+h(segName(c.source))+'</small><p>'+h(c.text||'Visual passage · review the action')+'</p><small>'+h(c.why.join(' · '))+'</small><div class="row gap">'+btn('play','▷','small',i)+btn('use','Use','primary small',i)+(p.structure==='continuous'?'':btn('add','＋ Add','small',i))+'</div></div></div>').join('')+'</div></div><aside class="card panel stack"><div class="row spread"><h2>Timeline</h2><span class="pill" id="total"></span></div><div id="segs"></div><div class="box">'+h({multi_source:'Multiple files allowed',same_source:'One file, multiple passages',continuous:'One continuous passage'}[p.structure])+' · 1× speed · up to 180s</div><div class="row">'+btn('ai',p.job?'Request again':'Request review','small')+btn('suggestion','Editorial review','primary small')+'</div><details><summary>Project notes and analysis</summary><p>'+h(p.brief||'No additional brief.')+'</p><p>'+h(p.disclosure)+'</p>'+p.sources.map(s=>'<small class="gap">'+h(s.name)+' · '+s.scenes+' scenes · '+s.words+' words · '+s.weak+' uncertain · '+s.warning+' skipped tokens</small>').join('')+'</details>'+input('title','Edit name','Optional version label',plan.title)+input('opener','Opening text',plan.second_card?'Optional · first 5.88 seconds':'Optional · first 2.6 seconds',plan.opener,'maxlength=44')+captionControls(plan)+'<div class="row">'+btn('save','Save draft')+btn('render','Render MP4 ↗','primary')+'</div><small id="saved">Each render creates a separate version.</small></aside></div>';
 previewCaptions();draw();$('#source').onchange=e=>loadSource(e.target.value);loadSource(src||plan.segments[0]?.source||p.sources[0].id,plan.segments.find(s=>s.source===(src||plan.segments[0]?.source))?.start||0)
}
function draw(){
 let s=p.plan.segments;$('#segs').innerHTML=s.map((v,i)=>'<section class="seg" data-n="'+i+'"><div class="row spread"><b class="sourceName" title="'+h(segName(v.source))+'">'+(i+1)+' · '+h(segName(v.source))+'</b><div class="row">'+btn('view','▷','small',i)+btn('up','↑','small',i)+btn('down','↓','small',i)+btn('remove','×','small',i)+'</div></div><div class="timing">'+input('start','In · s','',v.start,'type="number" min="0" step=".01"')+input('end','Out · s','',v.end,'type="number" min="0" step=".01"')+pick('anchor','Crop focus',{'0.15':'Left','0.5':'Centre','0.85':'Right'},String(v.anchor??.5))+'</div><div class="row">'+btn('in','Set in','small',i)+btn('out','Set out','small',i)+'<small>'+short(v.end-v.start)+'s</small></div></section>').join('')||'<p>Select a moment to begin.</p>';total()
}
function total(){$('#total').textContent=short(p.plan.segments.reduce((n,s)=>n+s.end-s.start,0))+' s'}
function mark(){dirty=true;if($('#saved'))$('#saved').textContent='Unsaved changes'}
function checkPlan(s){
 if(s.length>1&&p.structure==='continuous')throw Error('This project allows one passage.');
 if(new Set(s.map(v=>v.source)).size>1&&p.structure!=='multi_source')throw Error('Combining files was not authorized for this project.');
 for(let [i,v] of s.entries()){
 const m=p.sources.find(z=>z.id===v.source);
 if(!m||!(v.start>=0&&v.end>v.start&&v.end<=m.duration+.001))throw Error('Check source times in passage '+(i+1));
 if(s.slice(0,i).some(z=>z.source===v.source&&z.end>v.start))throw Error('Use unique passages in time order within each source.');
 }
}
async function loadSource(id,at=0,stop=0,play=false){
 src=id;
 const v=$('#player'),projectId=p.id;
 if(!v)return;
 $('#source').value=id;
 v.src=media(id,'proxy.mp4');
 v.currentTime=at;
 const current=()=>src===id&&p?.id===projectId&&v===$('#player');
 function update(time){
  if(!current())return;
  if(stop&&time>=stop){v.pause();stop=0}
  const clockText=clock(time)+' / '+clock(v.duration||0);
  if($('#time').textContent!==clockText)$('#time').textContent=clockText;
  paintWords(v,time);
 }
 v.ontimeupdate=()=>update(v.currentTime);
 // timeupdate can skip short words. When supported, use the decoded frame's source time.
 if(v.requestVideoFrameCallback){
  if(v.wordFrame!==undefined)v.cancelVideoFrameCallback(v.wordFrame);
  const frame=(_,data)=>{
   if(!current())return;
   update(data.mediaTime);
   v.wordFrame=v.requestVideoFrameCallback(frame);
  };
  v.wordFrame=v.requestVideoFrameCallback(frame);
 }
 trackInfo();
 if(play)v.play().catch(()=>{});
 words=[];
 $('#strip').innerHTML='';
 const data=tracks[id]||await api('/words/'+projectId+'/'+id);
 if(!current())return;
 tracks[id]=data;
 words=data.words;
 paintWords(v);
}
function paintWords(v,time=v.currentTime){
 const strip=$('#strip');
 if(!strip)return;
 const {corrections,timings}=p.plan;
 // Omitted words keep their original indices in the correction dialog, but leave the strip.
 let cache=strip.wordCache;
 if(!cache||cache.id!==src||cache.words!==words||cache.corrections!==corrections||cache.timings!==timings){
  const visible=words.map((word,i)=>{
   const {start,end}=editedTime(word,i);
   return {i,start,end,text:corrections?.[wordKey(i)]??word.text,weak:uncertain(word)};
  }).filter(w=>w.text);
  cache=strip.wordCache={id:src,words,corrections,timings,visible};
 }
 const rows=cache.visible;
 let lo=0,hi=rows.length;
 while(lo<hi){
  const mid=Math.floor((lo+hi)/2);
  if(rows[mid].end>time)hi=mid;
  else lo=mid+1;
 }
 const active=lo<rows.length&&rows[lo].start<=time?rows[lo].i:-1;
 const first=Math.max(0,Math.min(lo,rows.length-1)-2);
 if(cache.active===active&&cache.first===first)return;
 cache.active=active;cache.first=first;
 strip.innerHTML=rows.slice(first,first+11).map(w=>btn('seek',h(w.text),'word '+(w.weak?'weak ':'')+(w.i===active?'now':''),w.i)).join('')||'<small>No source words to show. Review the transcript or import a track.</small>';
}
function versions(){
 let v=p.versions[ver]||p.versions[0];
 if(!v){main.innerHTML=shell()+'<div class="empty">No exports yet. Render a cut from the Edit tab.</div>';return}
 let file=name=>media(v.id,name,'versions');
 main.innerHTML=shell()+'<div class="side"><div class="review"><video src="'+file('cut.mp4')+'" controls playsinline></video><div class="row gap">'+['cut.mp4','captions.srt','captions.ass','edit.json','checks.json'].map((f,i)=>'<a class="btn small '+(!i?'primary':'')+'" download href="'+file(f)+'?download">↓ '+['MP4','SRT','ASS','Edit plan','Checks'][i]+'</a>').join('')+'</div></div><div class="card panel stack">'+pick('version','Saved versions',Object.fromEntries(p.versions.map((x,i)=>[i,x.title+' · '+x.created.slice(5,16).replace('T',' ')])),String(ver))+'<h2>'+h(v.title)+'</h2><div class="facts"><div><b>'+v.duration+'s</b>Duration</div><div><b>'+v.cues+'</b>Caption cues</div><div><b>'+Math.round(v.score)+'</b>Signal score</div></div><div class="box '+(v.passed?'ok':'orange')+'">'+(v.passed?'Technical checks passed':h(v.checks.join(' · ')))+'</div><p>Review this export at 1×. Check the ending, framing, transcript, permissions and disclosure before release.</p>'+(v.warnings.length?'<details><summary>'+v.warnings.length+' timing and text flags</summary><p>'+v.warnings.map(h).join('<br>')+'</p></details>':'')+btn('restore','Edit a copy')+(v.passed?v.status==='Reviewed'?(v.logged?'<div class="pill">Result logged</div>':btn('link','Match YouTube post','primary')):btn('review','I reviewed this export','primary'):'')+'<small>Private export · nothing is posted from this app.</small></div></div>';
 $('[name=version]').onchange=e=>{ver=+e.target.value;versions()}
}
async function route(){
 clearTimeout(tick);dirty=false;let hash=location.hash.slice(1)||'home';let id=hash.split('/')[1];
 document.querySelectorAll('nav a').forEach(a=>a.classList.toggle('active',a.hash==='#'+(id?'home':hash)));
 if(id){src=null;tracks={};mode='edit';ver=0;p=await api('/p/'+id);project()}
 else{p=null;db=await api();if(hash==='learning')learning();else if(hash==='system')system();else home()}
}
const select=(c)=>({source:c.source,start:c.start,end:c.end});
async function save(render=false){
 const shift=$('[name=caption_shift_ms]');
 if(shift&&p.plan.style!=='off'&&!shift.checkValidity())throw Error('Subtitle shift must be a whole number from −1500 to 1500 ms.');
 checkPlan(p.plan.segments);if(render&&!p.plan.segments.length)throw Error('Select a passage.');
 p=await post(render?'render':'save',{plan:p.plan});dirty=false;if(render){project();window.scrollTo(0,0)}else if($('#saved'))$('#saved').textContent='Draft saved locally'
}
async function handle(a,i){
 if(a==='close')return modal.close();
 if(['ai','suggestion','link','google','disconnect','sync','login-status'].includes(a))return integration(a,i);
 if(a==='new'){db=await api();return create()}
 if(a==='refresh'){await post('refresh');await route();return tell('Recalculated from saved results.')}
 if(a==='watch')return popup('Track a public channel','<p>While the server runs, check this channel’s public feed daily. Only public metadata is collected. The feed may be unavailable on some networks.</p>'+input('channel','YouTube channel ID','UC…','','required')+input('domain','Niche','e.g. Design','','required'),'Add reference',async d=>{await post('watch',d);await route()});
 if(a==='unwatch'){await post('watch',{channel:i,remove:true});return route()}
 if(a==='retry'){p=await post('analyze');return project()}
 if(a==='edit'||a==='versions'){if(dirty)await save();mode=a;ver=0;return project()}
 if(a==='save'||a==='render')return save(a==='render')
 const plan=p.plan,s=plan.segments,c=p.drafts[+i],v=$('#player'),version=p.versions[ver]?.id;
 if(a==='play')return loadSource(c.source,c.start,c.end,true);
 if(a==='view')return loadSource(s[i].source,s[i].start,s[i].end,true);
 if(a==='seek'){v.currentTime=editedTime(words[i],i).start;return v.play()}
 if(a==='sample')return previewCaptions();
 if(a==='add'||a==='use'||a==='custom'){
  let cut=a==='custom'?{source:src,start:short(v.currentTime),end:Math.min(short(v.currentTime+p.target),Math.floor(p.sources.find(x=>x.id===src).duration*1000)/1000)}:select(c);
  let next=(a==='use'||(a==='custom'&&p.structure==='continuous'))?[cut]:[...s,cut];checkPlan(next);plan.segments=next;draw();mark();return loadSource(cut.source,cut.start)
 }
 i=+i;
 if(['remove','up','down','in','out'].includes(a)){
 if(a==='remove')s.splice(i,1);
 else if(a==='up'||a==='down'){let j=i+(a==='up'?-1:1);if(s[j])[s[i],s[j]]=[s[j],s[i]]}
 else{if(src!==s[i].source)throw Error('Preview that segment first.');s[i][a==='in'?'start':'end']=short(v.currentTime)}
 draw();mark();return
 }
 if(a==='correct')return reviewWords(v);
 if(a==='srt'){v.pause();return importCaptions(v)}
 if(a==='restore'){p=await post('restore',{version});mode='edit';src=null;return project()}
 if(a==='review'){p=await post('record',{version,review:true});return versions()}
}
document.addEventListener('click',e=>{const el=e.target.closest('[data-act]');if(el){e.preventDefault();handle(el.dataset.act,el.dataset.i).catch(err)}});
main.addEventListener('input',e=>{let t=e.target;if(!p?.plan||!t.name||t.name==='version')return;let seg=t.closest('.seg');if(seg){p.plan.segments[+seg.dataset.n][t.name]=Number(t.value);total()}else{
 p.plan[t.name]=t.name==='caption_shift_ms'?Number(t.value):t.value;
 if(t.name==='style'||presetFields.includes(t.name)){previewCaptions();trackInfo()}
 }mark()});
document.addEventListener('click',e=>{if(dirty&&e.target.closest('a[href^="#"]')&&!confirm('Discard unsaved timeline changes?'))e.preventDefault()});
window.addEventListener('beforeunload',e=>{if(dirty){e.preventDefault();e.returnValue=''}});
window.addEventListener('hashchange',()=>route().catch(err));route().catch(err);

