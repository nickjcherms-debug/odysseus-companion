"""Odie account (sign-in against a stand-in Worker, brain bridge) and the USB device helpers."""
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from odie_desktop import account as account_mod
from odie_desktop import device
from odie_desktop.account import OdieAccount
from odie_desktop.config import Config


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


def test_bridge_answers_with_odysseus(monkeypatch):
    acct = OdieAccount(Config(), MemoryStore())
    monkeypatch.setattr(acct, "ask_odysseus", lambda text: "[happy] Odysseus says " + text)
    sent = []

    class WS:
        async def send(self, m):
            sent.append(json.loads(m))
    asyncio.run(acct._answer(WS(), json.dumps({"type": "ask", "id": "a1", "text": "hi"})))
    assert sent == [{"type": "answer", "id": "a1", "text": "[happy] Odysseus says hi"}]


def test_bridge_stays_quiet_when_odysseus_fails(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    acct = OdieAccount(Config(), MemoryStore())

    def boom(text):
        raise OSError("not running")
    monkeypatch.setattr(acct, "ask_odysseus", boom)
    sent = []

    class WS:
        async def send(self, m):
            sent.append(m)
    asyncio.run(acct._answer(WS(), json.dumps({"type": "ask", "id": "a1", "text": "hi"})))
    assert sent == []  # the Worker times out and falls back to Claude


def test_split_image_keeps_nvs_untouched():
    merged = b"\xe9" + b"\x00" * (device.NVS_OFFSET - 1) + b"\x55" * (device.APP_OFFSET - device.NVS_OFFSET) + b"\xe9APP"
    boot, app = device.split_image(merged)
    assert len(boot) == device.NVS_OFFSET and app == b"\xe9APP"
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
