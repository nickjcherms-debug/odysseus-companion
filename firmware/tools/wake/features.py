import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
def one(a):
    kind,src,split,rep,slide=a
    import numpy as np, random; np.random.seed(hash(split)%999); random.seed(5)
    from microwakeword.audio.augmentation import Augmentation
    from microwakeword.audio.clips import Clips
    from microwakeword.audio.spectrograms import SpectrogramGeneration
    from mmap_ninja.ragged import RaggedMmap
    aug=Augmentation(augmentation_duration_s=3.2,augmentation_probabilities={"SevenBandParametricEQ":.25,"TanhDistortion":.1,"PitchShift":.15,"BandStopFilter":.1,"AddColorNoise":.25,"AddBackgroundNoise":.75,"Gain":1.,"RIR":.6},
        impulse_paths=["rir"],background_paths=["fma"],background_min_snr_db=-3 if split=="training" else 3,background_max_snr_db=15,min_jitter_s=.195,max_jitter_s=.205)
    g=SpectrogramGeneration(clips=Clips(input_directory=src,file_pattern="*.wav"),augmenter=aug,slide_frames=slide,step_ms=10)
    out=Path(f"feat/{kind}/{split}/w_mmap"); out.parent.mkdir(parents=True,exist_ok=True)
    RaggedMmap.from_generator(out_dir=str(out),sample_generator=g.spectrogram_generator(split=None,repeat=rep),batch_size=100,verbose=False)
    print("done",kind,split,flush=True)
if __name__=="__main__":
    J=[("pos","s/pos_train","training",2,10),("neg","s/neg_train","training",2,10),("pos","s/pos_val","validation",1,10),("neg","s/neg_val","validation",1,10),("pos","s/pos_test","testing",1,1),("neg","s/neg_test","testing",1,1)]
    with ProcessPoolExecutor(2) as p: list(p.map(one,J))
