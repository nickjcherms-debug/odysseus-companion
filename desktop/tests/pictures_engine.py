"""Run by the Windows build: downloads the real picture program, checks it's the locked version and that it starts.
    python tests/pictures_engine.py          and with --draw it also makes a tiny picture on the processor (5 GB download)"""
import hashlib
import subprocess
import sys
import tempfile
import types
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from odie_desktop import pictures  # noqa: E402

if "--print" in sys.argv:
    for name, (url, _, _) in pictures.ENGINE.items():
        body = urllib.request.urlopen(url).read()
        print("ENGINE", name, hashlib.sha256(body).hexdigest(), len(body))
    sys.exit()

p = pictures.Pictures(types.SimpleNamespace(extra={"pictures_dir": tempfile.mkdtemp()}), lambda: False, print)
small = {"image": {
    "klein.gguf": (pictures.HF + "leejet/FLUX.2-klein-4B-GGUF/resolve/3b1f5a9dc3abb32238b053aeb3d823c30afdacbd/flux-2-klein-4b-Q4_0.gguf",
                   "d1023499ef3f2f82ff7c50e6778495195c1b6cc34835741778868428111f9ff4", 2_460_000_000),
    "qwen.gguf": (pictures.HF + "unsloth/Qwen3-4B-GGUF/resolve/22c9fc8a8c7700b76a1789366280a6a5a1ad1120/Qwen3-4B-Q4_K_M.gguf",
                  "f6f851777709861056efcdad3af01da38b31223a3ba26e61a4f8bf3a2195813a", 2_500_000_000),
    "vae.safetensors": pictures.MODELS["image"]["flux2-vae.safetensors"]}}
draw = "--draw" in sys.argv
pictures.MODELS = small if draw else {"image": {}}
p.download = {"done": 0, "error": ""}
p._install(p._missing("image"))
assert p.download is None, p.download
out = subprocess.run([str(p.program()), "--version"], capture_output=True, text=True, timeout=120)
print(out.stdout, out.stderr, "exit", out.returncode)
assert out.returncode == 0
if draw:
    pictures.SIZES["image"]["square"] = (512, 512)
    job = p.make("image", "a neon sign that says MORPH, “glowing” pink", "square") and p.job
    while job["state"] in ("waiting", "working"):
        pictures.time.sleep(5)
        print(job["state"], round(job["progress"], 2), flush=True)
    assert job["state"] == "done", job
    Path("made.png").write_bytes(p._file(job["id"]).read_bytes())
    print(p.load()["made"])
