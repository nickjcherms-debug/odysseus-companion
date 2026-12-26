"""Speaks the wake phrase, and phrases that sound like it, in many voices."""
import sys, random, wave, json, os
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor
import numpy as np, soxr
POS=["hey morpheus","Hey, Morpheus!","hey Morpheus?","hey morfeeus","Hey Morpheus."]
NEG=["morpheus","hey morph","hey more","hey Morgan","hey Orpheus","hey Murphy","amorphous","hey more of us","hey morphine","metamorphosis","hey moron","hey Matthias","a more famous one","they morph into us","hey Marcus","hey Thaddeus","hey there","hey you","hey Google","hey Odie","hey Siri","okay","hey more coffee please","he's more fierce","say more for us","hey Mufasa","pay more for this","polymorphous","hey Lorena","Morpheus was a god of dreams","hey, what's for dinner","hey mom"]
def work(a):
    out,voice,n,seed,neg,q=a
    os.environ["OMP_NUM_THREADS"]="1"
    import onnxruntime as ort
    from piper import PiperVoice, SynthesisConfig
    r=random.Random(seed); v=PiperVoice.load(f"voices/{voice}.onnx"); ns=v.config.num_speakers
    for i in range(n):
        t=r.choice(NEG if neg else POS)
        cfg=SynthesisConfig(speaker_id=r.randrange(ns),length_scale=r.uniform(.7,1.45),noise_scale=r.uniform(.4,1.0),noise_w_scale=r.uniform(.4,1.1))
        x=np.concatenate([c.audio_int16_array for c in v.synthesize(t,cfg)]).astype(np.float32)/32768
        x=soxr.resample(x,v.config.sample_rate,16000)
        e=np.where(np.abs(x)>.01)[0]
        if len(e)<1600: continue
        x=x[max(0,e[0]-400):e[-1]+800]; x=x/max(.01,np.abs(x).max())*.8
        with wave.open(f"{out}/{voice}_{seed}_{i}.wav","wb") as w: w.setparams((1,2,16000,0,"NONE","")); w.writeframes((x*32767).astype(np.int16).tobytes())
    return n
if __name__=="__main__":
    T=["en_US-libritts_r-medium","en_US-libritts-high","en_US-l2arctic-medium","en_US-arctic-medium"]; jobs=[]
    k=0
    for d,neg,spec in [("s/pos_train",0,list(zip(T,[5000,0,900,600]))),("s/neg_train",1,list(zip(T,[4000,0,800,500]))),("s/pos_val",0,[("en_GB-vctk-medium",500)]),("s/pos_test",0,[("en_GB-vctk-medium",800)]),("s/neg_test",1,[("en_GB-vctk-medium",800)]),("s/neg_val",1,[("en_GB-vctk-medium",400)])]:
        Path(d).mkdir(parents=True,exist_ok=True)
        for v,n in spec:
            while n>0: k+=1; jobs.append((d,v,min(n,250),k,neg,0)); n-=250
    if len(sys.argv)>1: import time; t=time.time(); Path("s/t").mkdir(exist_ok=True); work(("s/t","en_US-libritts_r-medium",20,1,0,0)); print(time.time()-t); sys.exit()
    todo=[j for j in jobs if not Path(f"s/.{j[3]}").exists()]
    with ProcessPoolExecutor(2) as p:
        for j,_ in zip(todo,p.map(work,todo)): Path(f"s/.{j[3]}").touch(); print(j[0],j[3],len(jobs),flush=True)
