import urllib.error
import urllib.request
import os
from pathlib import Path
"""Morpheus account (sign-in against a stand-in Worker, brain bridge) and the USB device helpers."""
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from odie_desktop import account as account_mod
from odie_desktop import device
from odie_desktop.account import OdieAccount
from odie_desktop.config import Config
from odie_desktop import vault as vault_mod
from odie_desktop.vault import NoAnswer, Vault


class MemoryStore:
    def __init__(self):
        self.saved = {}

    def load(self):
        return dict(self.saved)

    def save(self, data):
        self.saved = dict(data)


@pytest.fixture
def worker(tmp_path, monkeypatch):
    """A tiny stand-in for the Worker's /auth/token and /api/me."""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    state = {"polls": 0, "verifier": None}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, status, obj):
            body = json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["polls"] += 1
            state["verifier"] = body["verifier"]
            if state["polls"] < 2:
                return self._send(202, {"status": "pending"})
            self._send(200, {"token": "SESSION", "email": "me@example.com"})

        def do_GET(self):
            if self.headers.get("Authorization") == "Bearer SESSION":
                return self._send(200, {"email": "me@example.com"})
            self._send(401, {"error": "Sign in again"})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", state
    srv.shutdown()


def test_sign_in_collects_token_with_its_own_secret(worker, monkeypatch):
    import hashlib
    url, state = worker
    opened = []
    monkeypatch.setattr(account_mod.webbrowser, "open", opened.append)
    monkeypatch.setattr(account_mod.time, "sleep", lambda s: None)
    cfg = Config()
    cfg.extra["odie_url"] = url
    acct = OdieAccount(cfg, MemoryStore())
    monkeypatch.setattr(acct, "start_bridge", lambda: None)
    done = threading.Event()
    assert acct.sign_in(on_done=done.set)["ok"]
    assert done.wait(5)
    assert acct.signed_in and acct.data["email"] == "me@example.com"
    assert state["polls"] == 2
    assert "challenge=" + hashlib.sha256(state["verifier"].encode()).hexdigest() in opened[0]


def test_refuses_plain_http_worker():
    cfg = Config()
    cfg.extra["odie_url"] = "http://example.com"
    assert OdieAccount(cfg, MemoryStore()).sign_in()["ok"] is False


def test_401_signs_out(worker):
    url, _ = worker
    cfg = Config()
    cfg.extra["odie_url"] = url
    store = MemoryStore()
    store.saved = {"token": "OLD", "email": "me@example.com", "odysseus_token": "ody_x"}
    acct = OdieAccount(cfg, store)
    assert acct.call("GET", "/api/me")[0] == 401
    assert not acct.signed_in
    assert store.saved["odysseus_token"] == "ody_x", "the Odysseus token stays"


class WS:
    def __init__(self):
        self.sent = []

    async def send(self, m):
        self.sent.append(json.loads(m))


def answer(acct, **ask):
    ws = WS()
    asyncio.run(acct._answer(ws, json.dumps({"type": "ask", "id": "a1", "text": "hi", **ask})))
    return ws.sent


def test_bridge_answers_with_odysseus(monkeypatch):
    acct = OdieAccount(Config(), MemoryStore(), Vault(MemoryStore()))
    monkeypatch.setattr(acct, "ask_odysseus", lambda text, on_part=None: "[happy] Odysseus says " + text)
    assert answer(acct) == [{"type": "answer", "id": "a1", "text": "[happy] Odysseus says hi",
                             "brain": "odysseus", "cost_usd": 0.0}]


def test_bridge_passes_words_on_as_they_come_when_asked(monkeypatch):
    acct = OdieAccount(Config(), MemoryStore(), Vault(MemoryStore()))

    def say(text, on_part=None):
        for w in ("[happy] It ", "is ", "ten."):
            on_part(w)
        return "[happy] It is ten."
    monkeypatch.setattr(acct, "ask_odysseus", say)
    got = answer(acct, parts=True)
    assert [m.get("type") for m in got] == ["part"] * 3 + ["answer"] and "".join(m["text"] for m in got[:3]) == got[3]["text"]


def test_warm_loads_only_a_local_model_and_never_during_a_picture(monkeypatch):
    acct = OdieAccount(Config(), MemoryStore(), Vault(MemoryStore()))
    asked = []

    class R:
        def close(self):
            pass
    monkeypatch.setattr("urllib.request.urlopen", lambda r, timeout: asked.append(json.loads(r.data)) or R())
    acct.data["odysseus_model"] = ["an", "Anthropic", "claude"]
    acct.warm()
    acct.data["odysseus_model"] = ["ol", "Ollama", "qwen3:14b"]
    acct.card_busy = lambda: True
    acct.warm()
    assert asked == []
    acct.card_busy = lambda: False
    acct.warm()
    acct.warm()
    assert asked == [{"model": "qwen3:14b", "keep_alive": "30m"}]


def test_bridge_says_no_answer_at_once_when_odysseus_fails(monkeypatch):
    acct = OdieAccount(Config(), MemoryStore(), Vault(MemoryStore()))

    def boom(text, on_part=None):
        raise OSError("not running")
    monkeypatch.setattr(acct, "ask_odysseus", boom)
    assert answer(acct) == [{"type": "answer", "id": "a1", "text": None}]  # the Worker falls back without waiting


def test_auto_brain_goes_local_then_cheapest_key_and_tracks_spend(monkeypatch):
    vault = Vault(MemoryStore())
    acct = OdieAccount(Config(), MemoryStore(), vault)
    acct.data["odysseus_token"] = "ody_x"
    monkeypatch.setattr(acct, "ask_odysseus", lambda text, on_part=None: "[happy] local")
    ask = {"mode": "auto", "system": "You are Morpheus", "messages": [{"role": "user", "content": "hi"}]}
    assert answer(acct, **ask)[0]["brain"] == "local"

    def down(text, on_part=None):
        raise OSError("off")
    monkeypatch.setattr(acct, "ask_odysseus", down)
    seen = []

    def fake(name):
        def call(key, model, system, messages, max_tokens=400):
            seen.append((name, key, model, system, messages, max_tokens))
            return "[happy] from " + name, 1_000_000, 100_000
        return call
    monkeypatch.setattr(vault_mod, "CALLS", {p: fake(p) for p in vault_mod.PROVIDERS})
    assert answer(acct, **ask)[0]["text"] is None, "no keys yet: no paid AI is tried"
    assert vault.set_key("claude", "sk-ant-" + "x" * 30)["ok"]
    assert vault.set_key("gemini", "AIza" + "y" * 30)["ok"]
    got = answer(acct, **ask)[0]
    assert got["brain"] == "gemini" and got["text"] == "[happy] from gemini"
    assert got["cost_usd"] == pytest.approx(0.25 + 0.15)  # 1M in at $0.25 + 100k out at $1.50
    assert seen[-1][2:] == ("gemini-3.1-flash-lite", "You are Morpheus", [{"role": "user", "content": "hi"}], 400)
    answer(acct, **ask, voice=True)
    assert seen[-1][-1] == 150, "spoken questions ask for a short reply"
    assert vault.public()["providers"]["gemini"]["key"] == "…" + "y" * 4, "only the last four characters show"
    assert "AIza" not in json.dumps(vault.public())

    vault.set_options({"providers": {"gemini": {"cap": 0.1}}})
    assert answer(acct, **ask)[0]["brain"] == "claude", "Gemini is over its own cap, so Claude answers"
    vault.set_options({"providers": {"claude": {"cap": 0.1}}})
    assert answer(acct, **ask)[0]["text"] is None, "every AI over its limit: nothing paid is tried"


def test_vault_pause_pin_and_validation():
    vault = Vault(MemoryStore())
    vault.set_key("openai", "sk-" + "z" * 30)
    vault_mod.CALLS["openai"], real = (lambda *a: ("[happy] hi", 10, 10)), vault_mod.CALLS["openai"]
    try:
        assert vault.set_options({"pin": "openai"})["ok"]
        assert vault.ask("s", [{"role": "user", "content": "hi"}], lambda: "local")[1] == "openai"
        vault.set_paused(True)
        with pytest.raises(NoAnswer):
            vault.ask("s", [], lambda: "local")
    finally:
        vault_mod.CALLS["openai"] = real
    assert not vault.set_key("openai", "short")["ok"]
    assert not vault.set_key("nope", "x" * 30)["ok"]
    before = vault.public()
    assert not vault.set_options({"pin": "local", "providers": {"claude": {"model": "has space"}}})["ok"]
    assert vault.public() == before, "a bad value changes nothing"
    assert not vault.test("claude")["ok"]


def test_split_image_keeps_nvs_untouched():
    merged = bytearray(b"\xe9" + b"\x00" * (device.APP_OFFSET - 1) + b"\xe9APP")
    merged[device.NVS_OFFSET:device.OTADATA_OFFSET] = b"\x55" * (device.OTADATA_OFFSET - device.NVS_OFFSET)
    merged[device.OTADATA_OFFSET:device.OTADATA_OFFSET + device.OTADATA_SIZE] = b"\xff" * device.OTADATA_SIZE
    boot, otadata, app = device.split_image(bytes(merged))
    assert len(boot) == device.NVS_OFFSET and b"\x55" not in boot + otadata + app
    assert otadata == b"\xff" * device.OTADATA_SIZE and app == b"\xe9APP"
    with pytest.raises(OSError):
        device.split_image(b"<html>not found</html>")


@pytest.mark.parametrize("ssid,pw,url", [
    ("", "x", "https://a"), ("a" * 33, "x", "https://a"), ("home", "p" * 65, "https://a"),
    ("home\nurl https://evil", "x", "https://a"), ("home", "x", "http://a"),
])
def test_set_up_rejects_bad_values_before_touching_usb(ssid, pw, url, monkeypatch):
    monkeypatch.setattr(device, "send_commands", lambda *a: pytest.fail("should not send"))
    with pytest.raises(ValueError):
        device.set_up("COM3", ssid, pw, url)


def test_set_up_sends_commands(monkeypatch):
    got = []
    monkeypatch.setattr(device, "send_commands", lambda port, lines: got.extend(lines))
    device.set_up("COM3", "Home Wifi", "", "https://odie.example.workers.dev")
    assert got == ["ssid Home Wifi", "pass", "url https://odie.example.workers.dev", "restart"]


def test_self_update_rejects_a_bad_download_and_swaps_only_after_exit(tmp_path, monkeypatch):
    from odie_desktop import self_update
    exe = tmp_path / "OdysseusDesktop.exe"
    exe.write_bytes(b"MZ old")
    monkeypatch.setattr(self_update.sys, "executable", str(exe))
    monkeypatch.setattr(self_update.urllib.request, "urlretrieve", lambda url, p: Path(p).write_bytes(b"<html>404</html>"))
    with pytest.raises(OSError):
        self_update.download(lambda m: None)
    assert not (tmp_path / "OdysseusDesktop.new.exe").exists() and exe.read_bytes() == b"MZ old"
    started = []
    monkeypatch.setattr(self_update.subprocess, "Popen", lambda args, **kw: started.append(args))
    self_update.swap_after_exit(tmp_path / "OdysseusDesktop.new.exe")
    script = (tmp_path / "odie-update.cmd").read_text()
    assert f"PID eq {os.getpid()}" in script and "move /y" in script and started
    assert not self_update.can_install(), "a run from source never replaces itself"


def test_odie_picks_a_working_odysseus_model_local_first(monkeypatch):
    import urllib.error
    acct = OdieAccount(Config(), MemoryStore(), Vault(MemoryStore()))
    acct.data["odysseus_token"] = "ody_x"
    eps = {"endpoints": [{"endpoint_id": "gh", "name": "GitHub Copilot", "models": ["gpt-x"]},
                         {"endpoint_id": "nv", "name": "NVIDIA", "models": ["nem"]},
                         {"endpoint_id": "ol", "name": "Ollama", "models": ["llama3.1:8b"]},
                         {"endpoint_id": "an", "name": "Anthropic", "models": ["claude"]}]}
    broken = {"gh", "nv"}
    tried = []
    sessions = {}

    def fake(path, data=None, ctype=None, timeout=15):
        if path == "/api/companion/models":
            return eps
        if path == "/api/session":
            form = urllib.parse.parse_qs(data.decode())
            sessions["s" + str(len(sessions))] = form["endpoint_id"][0]
            return {"id": "s" + str(len(sessions) - 1)}
        ep = sessions[json.loads(data)["session"]]
        tried.append(ep)
        if ep in broken:
            raise urllib.error.HTTPError(path, 400, "model not supported", {}, None)
        return {"response": f"[happy] from {ep}"}
    monkeypatch.setattr(acct, "_ody_req", fake)

    assert acct.ask_odysseus("hi") == "[happy] from ol", "the model on this PC is tried first"
    assert tried == ["ol"]
    broken.add("ol")  # Ollama stops working: the next model that works is used and remembered
    assert acct.ask_odysseus("hi") == "[happy] from an"
    assert acct.data["odysseus_model"][0] == "an"
    tried.clear()
    assert acct.ask_odysseus("hi") == "[happy] from an" and tried == ["an"], "the working one goes first next time"
    broken.add("an")
    with pytest.raises(RuntimeError):
        acct.ask_odysseus("hi")
    assert len(tried) <= 4, "a few tries per question, not the whole list"


def test_one_stray_401_keeps_the_pc_signed_in(monkeypatch):
    import io
    acct = OdieAccount(Config(), MemoryStore(), Vault(MemoryStore()))
    acct.data.update(token="t", email="me@example.com")
    known = {"me": True}

    class Resp(io.BytesIO):
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def urlopen(req, timeout=20):
        if req.full_url.endswith("/api/me") and known["me"]:
            return Resp(b'{"email":"me@example.com"}')
        raise urllib.error.HTTPError(req.full_url, 401, "no", {}, io.BytesIO(b'{"error":"Sign in again"}'))
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert acct.call("GET", "/api/usage")[0] == 401
    assert acct.signed_in, "/api/me still knows this PC"
    known["me"] = False
    acct.call("GET", "/api/usage")
    assert not acct.signed_in


def test_worker_calls_do_not_use_the_identity_cloudflare_blocks():
    # Cloudflare answers "Python-urllib" with 403 error 1010, which broke desktop sign-in.
    import odie_desktop  # noqa: F401  installs the app's opener
    agents = [v for k, v in urllib.request._opener.addheaders if k == "User-Agent"]
    assert agents and not agents[0].startswith("Python-urllib")


def test_models_set_on_the_worker_reach_this_pc_unless_the_owner_chose_one():
    v = Vault(MemoryStore())
    v.set_options({"providers": {p: v.setting(p) for p in ("claude", "gemini")}, "studio": {"claude": v.studio_setting("claude")}})  # saved, unchanged
    v.set_options({"providers": {"openai": {"model": "gpt-mine"}}})
    new = {"claude": {"model": "claude-next", "in": 0.2, "out": 1}, "openai": {"model": "gpt-next", "in": 1, "out": 2},
           "studio": {"model": "claude-big", "in": 5, "out": 25}, "gemini": {"model": "bad name!", "in": 0, "out": 0}, "other": {"model": "x-1", "in": 0, "out": 0}}
    v.set_defaults(new)
    assert (v.setting("claude")["model"], v.setting("claude")["in"]) == ("claude-next", 0.2)
    assert v.studio_setting("claude")["model"] == "claude-big"
    assert v.setting("openai")["model"] == "gpt-mine" and v.setting("gemini")["model"] == "gemini-3.1-flash-lite"
    v.set_defaults({**new, "claude": {"model": "claude-later", "in": 0.2, "out": 1}})
    assert v.setting("claude")["model"] == "claude-later"
    for junk in (None, [], {"claude": None}, {"claude": {"model": "claude-x", "in": -1, "out": 0}}):
        v.set_defaults(junk)
    assert v.setting("claude")["model"] == "claude-later"


def test_picture_steps_go_to_the_worker_only_while_connected():
    acct = OdieAccount(Config(), MemoryStore(), Vault(MemoryStore()))
    acct.send_picture({"kind": "image", "step": "rendering", "progress": 0.5})  # not connected: nothing happens

    async def go():
        ws = WS()
        acct._link, acct.bridge_state = (ws, asyncio.get_running_loop()), "connected"
        await asyncio.to_thread(acct.send_picture, {"kind": "image", "step": "ready", "progress": 1})
        await asyncio.sleep(0.05)
        return ws.sent
    assert asyncio.run(go()) == [{"type": "picture", "kind": "image", "step": "ready", "progress": 1}]
