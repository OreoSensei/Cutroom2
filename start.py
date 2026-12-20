from pathlib import Path
import sys,os
base=Path(__file__).resolve().parent
sys.path.insert(0,str(base))
os.environ["PATH"]=str(base/"Engines")+os.pathsep+os.environ["PATH"]
import app
if __name__=='__main__':app.serve()
