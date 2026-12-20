"""Analyze footage locally in a separate process using the active Python environment."""
import os,sys,subprocess,json,math
from pathlib import Path
os.environ.update(HF_HUB_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1')
import numpy as np,cv2,scenedetect
from scenedetect.detectors import ContentDetector
cv2.setNumThreads(2)
src,model,dst,mode,*options=sys.argv[1:]
profile=options[0] if options else 'Mixed'
# Make the worker usable with an embedded Python runtime too.
sys.path.insert(0,str(Path(__file__).resolve().parent))
from asr_quality import audio_blocks, decode, summarize
dst=Path(dst)
def command(*args):
    return ['ffmpeg','-nostdin','-v','error','-threads','3','-i',src,*args]
def vision():
    detector=ContentDetector(threshold=26,min_scene_len=2)
    cuts=[]; features=[]; prev=None
    cascade=cv2.CascadeClassifier(cv2.data.haarcascades+'haarcascade_frontalface_default.xml')
    width,height=256,144
    with subprocess.Popen(command('-map','0:v:0','-vf','fps=4,scale=256:144:force_original_aspect_ratio=decrease,pad=256:144:(ow-iw)/2:(oh-ih)/2','-pix_fmt','bgr24','-f','rawvideo','-'),stdout=subprocess.PIPE) as p:
        while True:
            raw=p.stdout.read(width*height*3)
            if not raw:break
            im=np.frombuffer(raw,dtype=np.uint8).reshape(height,width,3)
            n=len(features)
            cuts.extend(t/4 for t in detector.process_frame(n,im))
            gray=cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
            move=0 if prev is None else cv2.absdiff(gray,prev).mean()
            face=-1
            if n%4==0 and not cascade.empty():
                faces=cascade.detectMultiScale(gray,1.15,5,minSize=(18,18))
                if len(faces):
                    x,y,w,h=max(faces,key=lambda face:face[2]*face[3])
                    face=round((x+w*.5)/width,3)
            features.append([round(float(move),2),round(float(gray.std()),2),face])
            prev=gray
        if p.wait():raise ValueError('Video decode failed')
    return features,cuts
def voice():
    audio=[]; words=[]; warnings=[]; trans=None
    if mode=='silent':return audio,words,warnings
    if mode=='english':
        from faster_whisper import WhisperModel
        trans=WhisperModel(model,device='cpu',cpu_threads=6,compute_type='int8',local_files_only=True)
    # Match the render clock, including any positive first audio timestamp.
    with subprocess.Popen(command('-map','0:a:0','-af','aresample=16000:async=1:first_pts=0','-ac','1','-f','f32le','-'),stdout=subprocess.PIPE) as p:
        for at,s in audio_blocks(p.stdout):
            for i in range(0,len(s),4000):
                audio.append(round(10*math.log10(float((s[i:i+4000]**2).mean())+1e-10),2))
            if trans and np.max(np.abs(s))>.001:
                print('Transcribing from '+str(round(at))+'s',flush=True)
                words.extend(decode(trans,s,at,profile,warnings))
        if p.wait():raise ValueError('Audio decode failed')
    return audio,words,warnings
print('Detecting scenes and movement',flush=True)
features,cuts=vision()
print('Measuring sound',flush=True)
audio,words,warnings=voice()
asr=summarize(words,mode,profile,warnings)
dst.write_text(json.dumps(dict(frames=features,cuts=cuts,db=audio,words=words,warnings=warnings,asr=asr,scene_version=scenedetect.__version__,cv_version=cv2.__version__),ensure_ascii=False,allow_nan=False),encoding='utf8')
