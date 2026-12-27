"""Pictures and videos, with a stand-in for the program and for the places it's downloaded from."""
import base64
import hashlib
import io
import json
import re
import sys
import threading
import time
import types
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from odie_desktop import pictures
from odie_desktop.pictures import MODELS, PictureError, Pictures

PROGRAM = """#!%s
import sys, time
a = sys.argv
print("  |====| 40/40 - 9.0it/s", end="\\r")  # loading, which looks like progress but isn't
for i in range(1, 5):
    print(f"  |==  | {i}/4 - 1.0s/it", end="\\r", flush=True)
    time.sleep(%s)
if "crash" in a[a.index("-p") + 1]: print("failed to allocate CUDA buffer"); sys.exit(1)
open(a[a.index("-o") + 1], "wb").write(b"PNG" + " ".join(a[1:]).encode())
"""


@pytest.fixture
def files(monkeypatch):
    """A download site that can break off halfway. Sizes and fingerprints are set to match."""
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("sd-cli" + (".exe" if pictures.os.name == "nt" else ""), PROGRAM % (sys.executable, 0.05))
    dll = io.BytesIO()
    with zipfile.ZipFile(dll, "w") as f:
        f.writestr("cublas64_12.dll", "x")
    bodies = {"engine.zip": z.getvalue(), "cuda.zip": dll.getvalue(), "a": b"a" * 5_000_000, "b": b"b" * 3_000, "c": b"c" * 3_000}
    site = types.SimpleNamespace(break_at=None, asked=[], bodies=bodies)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            body, r = bodies[self.path[1:]], self.headers.get("Range")
            start = int(re.search(r"\d+", r)[0]) if r else 0
            site.asked.append((self.path[1:], start))
            if start >= len(body):
                self.send_response(416)
                return self.end_headers()
            self.send_response(206 if r else 200)
            self.send_header("Content-Length", str(len(body) - start))
            self.end_headers()
            if site.break_at and self.path == "/a":
                self.wfile.write(body[start:site.break_at])
                site.break_at = None
                return
            self.wfile.write(body[start:])
    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    entry = lambda n: (f"http://127.0.0.1:{s.server_port}/{n}", hashlib.sha256(bodies[n]).hexdigest(), len(bodies[n]))  # noqa: E731
    monkeypatch.setattr(pictures, "ENGINE", {n: entry(n) for n in ("engine.zip", "cuda.zip")})
    monkeypatch.setattr(pictures, "MODELS", {k: dict(zip(MODELS[k], map(entry, "abc"))) for k in MODELS})
    monkeypatch.setattr(pictures, "_unload_ollama", lambda: None)
    monkeypatch.setattr(pictures, "OLLAMA", "http://127.0.0.1:9")  # nothing there
    monkeypatch.setattr(pictures, "has_card", lambda: True)
    yield site
    s.shutdown()


@pytest.fixture
def pics(tmp_path, files):
    p = Pictures(types.SimpleNamespace(extra={"pictures_dir": str(tmp_path)}), lambda: False, lambda m: p.logged.append(m))
    p.logged = []
    return p


def until(check, seconds=20):
    end = time.time() + seconds
    while time.time() < end and not check():
        time.sleep(0.02)
    assert check()


def install(p, kind="image"):
    p.install(kind)
    until(lambda: not p.download or p.download["error"])
    if p.program():
        p.program().chmod(0o755)


def make(p, prompt="a moon", kind="image", shape="square", source=None):
    p.make(kind, prompt, shape, source)
    until(lambda: p.job["state"] in ("done", "failed"))
    return p.job


def test_a_broken_download_goes_on_where_it_stopped(pics, files):
    files.break_at = 2_000_000
    install(pics)
    assert "internet" in pics.download["error"] or "didn't arrive" in pics.download["error"]
    install(pics)
    install(pics) if pics.download else None
    assert pics.download is None and pics.load()["ready"]["image"] and pics.load()["need"]["image"] == 0
    assert ("a", 2_000_000) in files.asked or files.asked.count(("a", 0)) == 2


def test_a_wrong_file_is_never_kept(pics, files):
    files.bodies["a"] = b"evil" * 100
    install(pics)
    assert "didn't arrive" in pics.download["error"] and not list(pics._sub("models").iterdir())
    with pytest.raises(PictureError, match="Download"):
        pics.make("image", "a moon", "square")


def test_no_graphics_card_says_so_before_downloading(pics, files, monkeypatch):
    monkeypatch.setattr(pictures, "has_card", lambda: False)
    with pytest.raises(PictureError, match="NVIDIA"):
        pics.install("image")
    assert files.asked == []


def test_not_enough_room_says_so(pics, monkeypatch):
    monkeypatch.setattr(pictures.shutil, "disk_usage", lambda p: types.SimpleNamespace(free=1_000_000))
    with pytest.raises(PictureError, match="Choose another folder"):
        pics.install("image")


@pytest.mark.skipif(pictures.os.name == "nt", reason="the stand-in program is a script")
def test_make_change_and_move(pics):
    install(pics)
    job = make(pics, "a “neon” moon\nin the sky")
    assert job["state"] == "done", pics.logged
    first = pics.load()["made"][0]
    assert first["id"] == job["id"] and first["prompt"] == "a “neon” moon in the sky" and first["size"] == [1024, 1024]
    said = base64.b64decode(pics.data(job["id"]).split(",")[1]).decode()
    assert "-p a “neon” moon in the sky" in said and "--steps 4" in said and "-r " not in said
    said = base64.b64decode(pics.data(make(pics, "make it blue", source=job["id"])["id"]).split(",")[1]).decode()
    assert f"-r {pics._file(job['id'])}" in said
    install(pics, "video")
    clip = make(pics, "it spins", "video", "wide", job["id"])
    said = base64.b64decode(pics.data(clip["id"]).split(",")[1]).decode()
    assert pics.data(clip["id"]).startswith("data:video/webm") and "-M vid_gen" in said and "-i " in said and "-W 832 -H 480" in said
    with pytest.raises(PictureError, match="Only a picture"):
        pics.make("image", "x", "square", clip["id"])
    pics.delete(job["id"])
    assert job["id"] not in [m["id"] for m in pics.load()["made"]]
    with pytest.raises(PictureError, match="deleted"):
        pics.data(job["id"])


@pytest.mark.skipif(pictures.os.name == "nt", reason="the stand-in program is a script")
def test_stop_failure_and_waiting_for_the_chat(pics):
    install(pics)
    pics.make("image", "a moon", "square")
    until(lambda: pics.job["progress"] > 0.1)
    assert pics.job["progress"] < 0.9
    with pytest.raises(PictureError, match="still making"):
        pics.make("image", "another", "square")
    pics.stop()
    until(lambda: pics.job["state"] == "failed")
    assert pics.job["error"] == "Stopped." and pics.load()["made"] == [] and not list(pics._sub("made").iterdir())
    assert "ran out of memory" in make(pics, "crash")["error"]
    chatting = [True]
    pics.busy = lambda: chatting[0]
    pics.make("image", "a moon", "square")
    time.sleep(0.5)
    assert pics.job["state"] == "waiting"
    chatting[0] = False
    until(lambda: pics.job["state"] == "done")
    chatting[0] = True
    pics.make("image", "a moon", "square")
    pics.stop()
    until(lambda: pics.job["state"] == "failed")


@pytest.mark.skipif(pictures.os.name == "nt", reason="the stand-in program is a script")
def test_every_step_is_told_in_order_without_the_words(pics, monkeypatch):
    told = []
    pics.tell = told.append
    install(pics), install(pics, "video")
    make(pics, "my secret garden")
    steps = [e["step"] for e in told]
    assert list(dict.fromkeys(steps)) == ["waiting", "checking", "unloading_ollama", "loading_flux", "rendering", "ready"]
    assert [e["progress"] for e in told] == sorted(e["progress"] for e in told) and told[-1]["progress"] == 1
    assert "secret" not in str(told) and all(set(e) == {"kind", "step", "progress"} for e in told)
    told.clear()
    make(pics, "it spins", "video", "wide")
    assert "loading_wan" in [e["step"] for e in told]
    pics.tell = lambda e: 1 / 0
    assert make(pics)["state"] == "done", "a phone that can't be told doesn't stop the picture"


@pytest.fixture
def ollama(monkeypatch):
    """The chat model already on the card, answering the check however a test says."""
    world = types.SimpleNamespace(loaded=["qwen3:14b"], says='{"refuse": true}', asked=[])

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, obj):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(obj).encode())

        def do_GET(self):
            self._send({"models": [{"name": n} for n in world.loaded]})

        def do_POST(self):
            world.asked.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self._send({"message": {"content": world.says}})
    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    monkeypatch.setattr(pictures, "OLLAMA", f"http://127.0.0.1:{s.server_port}")
    yield world
    s.shutdown()


@pytest.mark.skipif(pictures.os.name == "nt", reason="the stand-in program is a script")
def test_the_loaded_chat_model_checks_the_request_before_it_leaves_the_card(pics, ollama, monkeypatch):
    order = []
    monkeypatch.setattr(pictures, "_unload_ollama", lambda: order.append(len(ollama.asked)))
    install(pics)
    job = make(pics, "a photo of a famous actor at the beach")
    assert job["state"] == "failed" and "real people" in job["error"] and order == [], "refused before anything was unloaded"
    path, body = ollama.asked[0]
    assert path == "/api/chat" and body["model"] == "qwen3:14b" and "famous actor" in body["messages"][1]["content"]
    ollama.says = '{"refuse": false}'
    assert make(pics, "a mole rat")["state"] == "done" and order == [2]
    for ollama.says in ("I think it's fine", "{}", "[]", '{"refuse": "yes"}'):  # no proper answer: the word check already ran
        assert make(pics)["state"] == "done"
    asked = len(ollama.asked)
    ollama.loaded = []
    assert make(pics)["state"] == "done" and len(ollama.asked) == asked, "no model is loaded just for this"


def test_what_it_will_not_take(pics):
    for bad in ("a nude portrait", "SEXY robot", "two people having sex"):
        with pytest.raises(PictureError, match="sexual"):
            pics.make("image", bad, "square")
    assert not pictures.REFUSED.search("Essex countryside, a sextant and a middle-aged sailor")
    for pic in ("../../config", "..\\x", "", "0" * 11):
        with pytest.raises(PictureError):
            pics.data(pic)
    with pytest.raises(PictureError):
        pics.make("image", "x", "huge")
    with pytest.raises(PictureError):
        pics.make("image", "  ", "square")
