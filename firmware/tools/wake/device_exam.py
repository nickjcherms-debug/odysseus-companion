"""The device's own C++ (built by host/build.sh) hears held-out voices, sound-alikes and ordinary sound."""
import subprocess,struct,glob,random,numpy as np,sys
from exam import load
r=random.Random(7); bg=[load(p) for p in sorted(glob.glob("fma/*.wav"))[20:60]]
def hear(clips):
    p=subprocess.run(["host/ear"],input=b"".join(struct.pack("<i",len(c))+c.astype(np.int16).tobytes() for c in clips),capture_output=True)
    return np.array([int(x) for x in p.stdout.split()])
def mix(p,snr,lead=1.3):
    v=load(p); x=np.concatenate([np.random.default_rng(1).normal(0,6,int(16000*lead)),v,np.zeros(12000)])
    if snr is not None:
        b=r.choice(bg); s=r.randrange(max(1,len(b)-len(x))); b=np.resize(b[s:s+len(x)],len(x)); x=x+b*(np.sqrt((v**2).mean())/max(1,np.sqrt((b**2).mean()))/10**(snr/20))
    return (x*r.uniform(.08,.6)).clip(-32768,32767)
pos=sorted(glob.glob("s/pos_test/*"))[400:]; neg=sorted(glob.glob("s/neg_test/*"))[400:]
for n,c in (("quiet room",[mix(p,None) for p in pos]),("music, 10 dB",[mix(p,10) for p in pos]),("music, 5 dB",[mix(p,5) for p in pos])):
    h=hear(c); print(f"{n}: woke for {100*(h>0).mean():.1f}% of {len(h)}")
h=hear([mix(p,None) for p in neg]); print(f"sound-alikes: woke for {100*(h>0).mean():.1f}% of {len(h)}")
m=hear([b*.5 for b in [load(p) for p in sorted(glob.glob('fma/*.wav'))]]); print("music alone:",m.sum(),"wakes in",len(m)*.5,"min")
