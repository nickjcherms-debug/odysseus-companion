"""Relay tests.

Unit tests run everywhere. The end-to-end test needs the relay running locally:
    cd relay && echo 'REGISTRATION_KEY="test-register-key"' > .dev.vars && npx wrangler dev --port 8787
    ODIE_TEST_RELAY=http://127.0.0.1:8787 python -m pytest -q desktop/tests/test_relay.py
"""
import asyncio
import base64
import json
import os
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from odie_desktop import e2e  # noqa: E402

# Shared with phone/test/e2e_vectors_test.dart: both sides must produce these bytes.
VECTOR_KEY = bytes(range(32))
VECTOR_PHONE_NONCE = bytes(range(100, 116))
VECTOR_PC_NONCE = bytes(range(200, 216))
VECTOR_DEV = "device-1234"


def test_vectors_match_phone():
    pc = e2e.Channel(VECTOR_KEY, VECTOR_DEV, VECTOR_PHONE_NONCE, VECTOR_PC_NONCE, side="pc")
    frame = json.loads(pc.seal({"hi": 1}))
    assert frame["c"] == 1
    assert frame["d"] == EXPECTED_PC_TO_PHONE, frame["d"]
    phone = e2e.Channel(VECTOR_KEY, VECTOR_DEV, VECTOR_PHONE_NONCE, VECTOR_PC_NONCE, side="phone")
    assert phone.open(frame) == {"hi": 1}


# Same values are checked in phone/test/core_test.dart.
EXPECTED_PC_TO_PHONE = "I9YLHCMnIwKwyx6I78KoxTeM/syelDUb"
EXPECTED_PHONE_TO_PC = "NmcPNaeWmnlw5dWJRYfnKDkdpxFLP9D1"


def test_phone_vector():
    phone = e2e.Channel(VECTOR_KEY, VECTOR_DEV, VECTOR_PHONE_NONCE, VECTOR_PC_NONCE, side="phone")
    assert json.loads(phone.seal({"hi": 1}))["d"] == EXPECTED_PHONE_TO_PC


def test_replay_and_tamper_refused():
    pc = e2e.Channel(VECTOR_KEY, VECTOR_DEV, VECTOR_PHONE_NONCE, VECTOR_PC_NONCE, side="pc")
    phone = e2e.Channel(VECTOR_KEY, VECTOR_DEV, VECTOR_PHONE_NONCE, VECTOR_PC_NONCE, side="phone")
    f1 = json.loads(phone.seal({"a": 1}))
    assert pc.open(f1) == {"a": 1}
    with pytest.raises(e2e.E2EError):
        pc.open(f1)  # replay
    f2 = json.loads(phone.seal({"a": 2}))
    bad = dict(f2, d=base64.b64encode(b"x" + base64.b64decode(f2["d"])[1:]).decode())
    with pytest.raises(e2e.E2EError):
        pc.open(bad)
    wrong = e2e.Channel(bytes(32), VECTOR_DEV, VECTOR_PHONE_NONCE, VECTOR_PC_NONCE, side="pc")
    with pytest.raises(e2e.E2EError):
        wrong.open(json.loads(phone.seal({"a": 3})))


def test_refuses_localhost_bypass(tmp_path):
    from odie_desktop.relay import unsafe_odysseus_settings
    (tmp_path / ".env").write_text("LOCALHOST_BYPASS=true\n")
    assert "LOCALHOST_BYPASS" in unsafe_odysseus_settings(str(tmp_path))
    (tmp_path / ".env").write_text("AUTH_ENABLED=false\n")
    assert "AUTH_ENABLED" in unsafe_odysseus_settings(str(tmp_path))
    (tmp_path / ".env").write_text("LOCALHOST_BYPASS=false\nAUTH_ENABLED=true\n")
    assert unsafe_odysseus_settings(str(tmp_path)) is None


def test_forward_allowlist(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    from odie_desktop.config import Config
    from odie_desktop.relay import RelayConnector
    rc = RelayConnector(Config(odysseus_dir=str(tmp_path), port=1))
    r = rc.forward({"id": 1, "m": "DELETE", "p": "/api/tokens/abc", "h": {"Authorization": "Bearer ody_x"}})
    assert r["s"] == 403
    r = rc.forward({"id": 2, "m": "GET", "p": "/api/companion/ping", "h": {}})
    assert r["s"] == 401  # never forwards without the phone's own token


# ---------------------------------------------------------------- end to end
FAKE_ODYSSEUS = textwrap.dedent('''
    from starlette.applications import Starlette
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    TOKEN = "Bearer ody_testtoken123"

    def authed(r):
        return r.headers.get("authorization") == TOKEN

    async def ping(r):
        if not authed(r): return JSONResponse({"detail": "no"}, status_code=401)
        return JSONResponse({"ok": True, "name": "odysseus", "version": "test"})
    async def session(r):
        form = await r.form()
        return JSONResponse({"id": "s1", "name": form.get("name"), "model": form.get("model"), "rag": False})
    async def chat(r):
        body = await r.json()
        return JSONResponse({"response": "echo: " + body["message"]})
    app = Starlette(routes=[Route("/api/companion/ping", ping), Route("/api/session", session, methods=["POST"]),
                            Route("/api/chat", chat, methods=["POST"])])
''')


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Phone:
    """A stand-in for the Morph app's relay transport."""

    def __init__(self, url, payload):
        self.url, self.p = url, payload
        self.ws = None
        self.channel = None
        self.next_id = 0

    async def connect(self):
        from websockets.asyncio.client import connect
        ws_url = self.url.replace("http://", "ws://") + f"/phone/{self.p['room']}?dev={self.p['dev']}"
        self.ws = await connect(ws_url, additional_headers={"Authorization": "Bearer " + self.p["rt"]})
        status = json.loads(await self.ws.recv())
        assert status == {"t": "status", "pc": True}
        n = e2e.new_nonce()
        await self.ws.send(json.dumps({"t": "hello", "n": e2e.b64e(n)}))
        reply = json.loads(await asyncio.wait_for(self.ws.recv(), 10))
        self.channel = e2e.Channel(base64.b64decode(self.p["k"]), self.p["dev"], n,
                                   e2e.b64d(reply["n"]), side="phone")

    async def request(self, method, path, body=None, ctype=None):
        self.next_id += 1
        h = {"Authorization": "Bearer " + self.p["token"]}
        if ctype:
            h["Content-Type"] = ctype
        req = {"id": self.next_id, "m": method, "p": path, "h": h,
               "b": e2e.b64e(body) if body else None}
        await self.ws.send(self.channel.seal(req))
        resp = self.channel.open(json.loads(await asyncio.wait_for(self.ws.recv(), 20)))
        return resp["s"], json.loads(e2e.b64d(resp["b"]))


@pytest.mark.skipif(not os.environ.get("ODIE_TEST_RELAY"), reason="local relay not running")
def test_end_to_end(tmp_path, monkeypatch):
    from odie_desktop.config import Config
    from odie_desktop.relay import RelayConnector
    from websockets.asyncio.client import connect
    from websockets.exceptions import InvalidStatus

    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    relay_url = os.environ["ODIE_TEST_RELAY"]
    ody = tmp_path / "ody"
    ody.mkdir()
    (ody / "app.py").write_text(FAKE_ODYSSEUS)
    (ody / ".env").write_text("LOCALHOST_BYPASS=false\n")
    port = free_port()
    srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--port", str(port)], cwd=ody,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(2)
        cfg = Config(odysseus_dir=str(ody), port=port, relay_enabled=True, relay_url=relay_url)
        rc = RelayConnector(cfg)

        async def scenario():
            # Without the registration key the relay won't let a new PC claim a room.
            rc.start()
            for _ in range(40):
                if rc.state == "error":
                    break
                await asyncio.sleep(0.25)
            assert rc.state == "error" and "registration key" in rc.detail
            rc.stop()
            await asyncio.sleep(1)

            rc.book.data["register_key"] = "test-register-key"
            rc.book.save()
            new = rc.book.add("Test phone", "tok1")
            payload = rc.pairing_payload(new, "ody_testtoken123")
            rc.start()
            for _ in range(40):
                if rc.state == "connected":
                    break
                await asyncio.sleep(0.25)
            assert rc.state == "connected", rc.detail
            await asyncio.sleep(0.5)   # let the device list sync

            phone = Phone(relay_url, payload)
            await phone.connect()
            assert await phone.request("GET", "/api/companion/ping") == (
                200, {"ok": True, "name": "odysseus", "version": "test"})
            s, body = await phone.request("POST", "/api/session", b"name=Morpheus&model=m",
                                          "application/x-www-form-urlencoded")
            assert s == 200 and body["id"] == "s1"
            s, body = await phone.request("POST", "/api/chat",
                                          json.dumps({"message": "hello", "session": "s1"}).encode(),
                                          "application/json")
            assert (s, body) == (200, {"response": "echo: hello"})
            s, _ = await phone.request("DELETE", "/api/tokens/x")
            assert s == 403

            # A wrong relay token can't even connect.
            bad = dict(payload, rt="wrong-token-wrong-token")
            with pytest.raises(InvalidStatus):
                await connect(relay_url.replace("http://", "ws://") +
                              f"/phone/{payload['room']}?dev={payload['dev']}",
                              additional_headers={"Authorization": "Bearer " + bad["rt"]})

            # Right relay token but wrong encryption key: the PC drops the connection.
            wrong_key = Phone(relay_url, dict(payload, k=base64.b64encode(bytes(32)).decode()))
            await wrong_key.connect()
            await wrong_key.ws.send(wrong_key.channel.seal({"id": 1, "m": "GET", "p": "/api/companion/ping",
                                                            "h": {}}))
            with pytest.raises(Exception):
                await asyncio.wait_for(wrong_key.ws.recv(), 5)

            # Another PC can't take over this room without its secret.
            with pytest.raises(InvalidStatus):
                await connect(relay_url.replace("http://", "ws://") + f"/pc/{rc.book.room}",
                              additional_headers={"Authorization": "Bearer someone-else",
                                                  "X-Odie-Register": "test-register-key"})

            # Removing the phone disconnects it right away.
            rc.book.remove(payload["dev"])
            rc.resync()
            with pytest.raises(Exception):
                for _ in range(3):
                    await asyncio.wait_for(phone.ws.recv(), 5)
            rc.stop()

        asyncio.run(scenario())
    finally:
        srv.terminate()


def test_secret_store_round_trip(tmp_path, monkeypatch):
    # On Windows this exercises DPAPI for real.
    monkeypatch.setenv("APPDATA", str(tmp_path))
    from odie_desktop.secret_store import SecretStore
    store = SecretStore("t.bin")
    store.save({"a": "secret", "n": [1, 2]})
    assert store.load() == {"a": "secret", "n": [1, 2]}
    if sys.platform == "win32":
        assert b"secret" not in base64.b64decode(store.path.read_bytes())
