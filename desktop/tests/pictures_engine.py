"""Run by the Windows build: downloads the real picture program and checks it's the locked version and complete.
The build machine has no graphics card, so it can't start that one there.
    python tests/pictures_engine.py
    python tests/pictures_engine.py --draw    draws a real picture with the same release's processor-only program (5 GB download)"""
import subprocess
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from odie_desktop import pictures  # noqa: E402

draw = "--draw" in sys.argv
pictures.has_card = lambda: True
p = pictures.Pictures(types.SimpleNamespace(extra={"pictures_dir": tempfile.mkdtemp()}), lambda: False, print)
if draw:
    import hashlib
    url = pictures.ENGINE_AT + "sd-master-0a45f1e-bin-win-cpu-x64.zip"
    body = pictures._get(url).read()
    pictures.ENGINE = {"engine.zip": (url, hashlib.sha256(body).hexdigest(), len(body))}
pictures.MODELS = {"image": {
    "klein.gguf": (pictures.HF + "leejet/FLUX.2-klein-4B-GGUF/resolve/3b1f5a9dc3abb32238b053aeb3d823c30afdacbd/flux-2-klein-4b-Q4_0.gguf",
                   "d1023499ef3f2f82ff7c50e6778495195c1b6cc34835741778868428111f9ff4", 2_460_000_000),
    "qwen.gguf": (pictures.HF + "unsloth/Qwen3-4B-GGUF/resolve/22c9fc8a8c7700b76a1789366280a6a5a1ad1120/Qwen3-4B-Q4_K_M.gguf",
                  "f6f851777709861056efcdad3af01da38b31223a3ba26e61a4f8bf3a2195813a", 2_500_000_000),
    "vae.safetensors": pictures.MODELS["image"]["flux2-vae.safetensors"]} if draw else {}}
p.download = {"done": 0, "error": ""}
p._install(p._missing("image"))
assert p.download is None, p.download
if not draw:
    have = {f.name for f in p.program().parent.iterdir()}
    assert {"sd-cli.exe", "stable-diffusion.dll", "ggml-cuda.dll", "cudart64_12.dll", "cublas64_12.dll", "cublasLt64_12.dll"} <= have, have
    sys.exit(print("The picture program is the locked version and complete."))
out = subprocess.run([str(p.program()), "--version"], capture_output=True, text=True, timeout=120)
print(out.stdout, out.stderr, "exit", out.returncode)


def make(prompt, source=None):
    p.make("image", prompt, "square", source)
    while p.job["state"] in ("waiting", "working"):
        pictures.time.sleep(5)
        print(p.job["state"], round(p.job["progress"], 2), flush=True)
    assert p.job["state"] == "done", p.job
    return p.job["id"]


pictures.SIZES["image"]["square"] = (512, 512)
first = make("a neon sign that says MORPH, “glowing” pink, on a brick wall at night")
second = make("change the sign from pink to blue", first)
for n, pic in enumerate((first, second), 1):
    Path(f"made{n}.png").write_bytes(p._file(pic).read_bytes())
print(p.load()["made"])
