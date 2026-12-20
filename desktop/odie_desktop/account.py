"""Odie account on your Cloudflare Worker: Google sign-in, settings, tools, usage,
linked devices, and the bridge that lets Odie use Odysseus on this PC as its brain."""
from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from typing import Callable, Optional

from .config import Config, log_dir
from .secret_store import SecretStore
from .vault import NoAnswer, Vault

DEFAULT_WORKER = "https://odie-relay.nickjcherms.workers.dev"  # the Odie Worker on Cloudflare


class OdieAccount:
    def __init__(self, cfg: Config, store: Optional[SecretStore] = None, vault: Optional[Vault] = None):
        self.cfg = cfg
        self.vault = vault or Vault()
        self.store = store or SecretStore("odie-account.bin")
        try:
            self.data = self.store.load()
        except (OSError, ValueError):
            self.data = {}
        self.signing_in = False
        self.bridge_state = "off"
        self._bridge_thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._ody_session = ""

    # ---- basics -------------------------------------------------------------
    @property
    def url(self) -> str:
        return (self.cfg.extra.get("odie_url") or self.cfg.relay_url or DEFAULT_WORKER).rstrip("/")

    @property
    def signed_in(self) -> bool:
        return bool(self.data.get("token"))

    def log(self, text: str):
        with open(log_dir() / "odie-account.log", "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")

    def status(self) -> dict:
        return {"url": self.url, "signed_in": self.signed_in, "email": self.data.get("email", ""),
                "signing_in": self.signing_in, "bridge": self.bridge_state,
                "has_odysseus_token": bool(self.data.get("odysseus_token"))}

    def call(self, method: str, path: str, body=None, auth: bool = True, timeout: float = 20):
        """JSON request to the Worker. Returns (status, parsed body or None)."""
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if auth:
            headers["Authorization"] = "Bearer " + self.data.get("token", "")
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                status, raw = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        except (urllib.error.URLError, OSError, TimeoutError):
            return 0, None
        if status == 401 and auth and self.signed_in:
            self.forget("The Worker no longer accepts this PC's sign-in")
        try:
            return status, json.loads(raw or b"null")
        except ValueError:
            return status, None

    # ---- Google sign-in -----------------------------------------------------------
    def sign_in(self, on_done: Callable[[], None] = lambda: None) -> dict:
        if not self.url.startswith(("https://", "http://127.0.0.1:")):  # 127.0.0.1: wrangler dev
            return {"ok": False, "error": "Enter your Odie Worker address (https://…) first."}
        if self.signing_in:
            return {"ok": True}
        verifier = secrets.token_urlsafe(48)
        challenge = hashlib.sha256(verifier.encode()).hexdigest()
        name = f"Desktop ({socket.gethostname()})"[:40]
        webbrowser.open(f"{self.url}/auth/google/start?" + urllib.parse.urlencode({"challenge": challenge, "name": name}))
        self.signing_in = True

        def wait():
            try:
                for _ in range(200):  # the Worker keeps a finished sign-in for 10 minutes
                    status, body = self.call("POST", "/auth/token", {"verifier": verifier}, auth=False)
                    if status == 200 and body and body.get("token"):
                        self.data.update(token=body["token"], email=body.get("email", ""))
                        self.store.save(self.data)
                        self.log(f"Signed in as {self.data['email']}")
                        self.start_bridge()
                        return
                    time.sleep(3)
                self.log("Sign-in timed out")
            finally:
                self.signing_in = False
                on_done()
        threading.Thread(target=wait, daemon=True).start()
        return {"ok": True}

    def forget(self, why: str):
        self.log(f"Signed out: {why}")
        self.data.pop("token", None)
        self.data.pop("email", None)
        self.store.save(self.data)
        self.stop_bridge()

    # ---- Odysseus as the brain -------------------------------------------------------
    def set_odysseus_token(self, token: str):
        self.data["odysseus_token"] = token
        self.store.save(self.data)

    def ask_odysseus(self, text: str) -> str:
        """One question to the local Odysseus chat, in a session kept for Odie."""
        base = self.cfg.base_url
        auth = {"Authorization": "Bearer " + self.data.get("odysseus_token", "")}

        def req(path, data=None, ctype=None):
            h = dict(auth, **({"Content-Type": ctype} if ctype else {}))
            with urllib.request.urlopen(urllib.request.Request(base + path, data=data, headers=h),
                                        timeout=170) as r:
                return json.loads(r.read())
        if not self._ody_session:
            eps = req("/api/companion/models").get("endpoints") or []
            ep = next((e for e in eps if e.get("models")), None)
            if not ep:
                raise RuntimeError("Odysseus has no chat model set up")
            form = urllib.parse.urlencode({"name": "Odie", "endpoint_id": ep["endpoint_id"],
                                           "model": ep["models"][0]}).encode()
            self._ody_session = str(req("/api/session", form, "application/x-www-form-urlencoded")["id"])
        body = json.dumps({"message": text, "session": self._ody_session}).encode()
        return str(req("/api/chat", body, "application/json").get("response", "")).strip()

    def start_bridge(self):
        if not self.signed_in or (self._bridge_thread and self._bridge_thread.is_alive()):
            return
        self._stop.clear()
        self._bridge_thread = threading.Thread(target=lambda: asyncio.run(self._bridge()), daemon=True)
        self._bridge_thread.start()

    def stop_bridge(self):
        self._stop.set()
        self.bridge_state = "off"

    async def _bridge(self):
        from websockets.asyncio.client import connect
        from websockets.exceptions import InvalidStatus

        ws_url = "wss://" + self.url.split("://", 1)[1] + "/account/pc"
        delay = 2
        while not self._stop.is_set() and self.signed_in:
            try:
                self.bridge_state = "connecting"
                async with connect(ws_url, additional_headers={"Authorization": "Bearer " + self.data["token"]},
                                   ping_interval=None) as ws:
                    self.bridge_state = "connected"
                    delay = 2
                    keepalive = asyncio.create_task(self._keepalive(ws))
                    try:
                        async for raw in ws:
                            if self._stop.is_set():
                                break
                            if raw == "pong":
                                continue
                            asyncio.create_task(self._answer(ws, raw))
                    finally:
                        keepalive.cancel()
            except InvalidStatus as e:
                if e.response.status_code == 401:
                    self.forget("The Worker no longer accepts this PC's sign-in")
                    break
                self.log(f"Brain bridge refused: HTTP {e.response.status_code}")
            except (OSError, asyncio.TimeoutError, Exception) as e:  # noqa: BLE001 - keep reconnecting
                self.log(f"Brain bridge dropped: {e}")
            self.bridge_state = "waiting"
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)
        self.bridge_state = "off"

    async def _keepalive(self, ws):
        while True:
            await asyncio.sleep(30)
            await ws.send("ping")

    async def _answer(self, ws, raw):
        try:
            m = json.loads(raw)
        except ValueError:
            return
        if m.get("type") != "ask":
            return
        text = str(m.get("text", ""))[:4000]

        def local():
            try:
                return self.ask_odysseus(text)
            except Exception:
                self._ody_session = ""
                raise
        try:
            if m.get("mode") == "auto":
                messages = [{"role": x["role"], "content": x["content"][:8000]} for x in (m.get("messages") or [])[-20:]
                            if isinstance(x, dict) and x.get("role") in ("user", "assistant") and isinstance(x.get("content"), str)]
                answer, brain, cost = await asyncio.to_thread(
                    self.vault.ask, str(m.get("system", ""))[:20000], messages or [{"role": "user", "content": text}],
                    local if self.data.get("odysseus_token") else None, m.get("voice") is True)
            else:
                answer, brain, cost = await asyncio.to_thread(local), "odysseus", 0.0
        except (NoAnswer, Exception) as e:  # noqa: BLE001 - tell the Worker at once so it can fall back
            self.log(f"No answer from this PC: {e}")
            await ws.send(json.dumps({"type": "answer", "id": m.get("id"), "text": None}))
            return
        await ws.send(json.dumps({"type": "answer", "id": m.get("id"), "text": answer, "brain": brain,
                                  "cost_usd": round(cost, 6)}))
