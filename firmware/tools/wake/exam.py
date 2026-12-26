"""Plays held-out clips to the finished model exactly as the device hears them: streamed, quantized, with fresh noise."""
import sys, glob, random, wave, numpy as np
from ai_edge_litert.interpreter import Interpreter
from pymicro_features import MicroFrontend
def scores(path_or_audio, it):
    it.reset_all_variables(); i,o=it.get_input_details()[0],it.get_output_details()[0]; n=i["shape"][1]
    s,z=i["quantization"]; f=MicroFrontend(); buf=[]; out=[]
    b=path_or_audio.tobytes(); k=0
    while k+320<=len(b):
        r=f.process_samples(b[k:k+320]); k+=r.samples_read*2
        if r.features:
            buf.append(r.features)
            if len(buf)==n:
                x=np.array(buf,np.float32)[None]; it.set_tensor(i["index"],np.clip(np.round(x/s+z),-128,127).astype(np.int8)); it.invoke(); out.append(it.get_tensor(o["index"])[0,0]/255.); buf=[]
    return np.array(out)
def peak(sc,w=5): return np.convolve(sc,np.ones(w)/w,"valid").max()
def load(p):
    with wave.open(p) as w: return np.frombuffer(w.readframes(w.getnframes()),np.int16).astype(np.float32)
if __name__=="__main__":
    it=Interpreter(sys.argv[1]); it.allocate_tensors(); r=random.Random(3); bg=[load(p) for p in sorted(glob.glob("fma/*.wav"))[:20]]
    def run(ps,snr):
        res=[]
        for p in ps:
            x=np.concatenate([np.zeros(16000),load(p),np.zeros(9600)]); b=r.choice(bg); s=r.randrange(max(1,len(b)-len(x))); b=np.resize(b[s:s+len(x)],len(x))
            if snr is not None: x=x+b*(np.sqrt((load(p)**2).mean())/max(1,np.sqrt((b**2).mean()))/10**(snr/20))
            res.append(peak(scores((x*r.uniform(.1,.6)).clip(-32768,32767).astype(np.int16),it)))
        return np.array(res)
    pos=sorted(glob.glob("s/pos_test/*"))[:400]; neg=sorted(glob.glob("s/neg_test/*"))[:400]
    q,m,n=run(pos,None),run(pos,5),run(neg,None)
    for c in (.5,.7,.8,.9,.95,.97): print(f"cutoff {c}: quiet {100*(q>c).mean():.1f}%  music at 5 dB {100*(m>c).mean():.1f}%  sound-alikes that fool it {100*(n>c).mean():.1f}%")
