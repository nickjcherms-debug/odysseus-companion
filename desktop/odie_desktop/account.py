"""Morpheus account on your Cloudflare Worker: Google sign-in, settings, tools, usage,
linked devices, and the bridge that lets Morpheus use Odysseus on this PC as its brain."""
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

DEFAULT_WORKER = "https://odie-relay.nickjcherms.workers.dev"  # the Morpheus Worker on Cloudflare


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
        self._warmed = 0.0
        self._link = None  # (connection, its event loop) while the Worker is connected
        self.card_busy = lambda: False  # a picture is being made, so leave the graphics card alone
        self.bridge_state = "off"
        self._bridge_thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._ody_session = ""
        self._ody_model = None
        self._ody_failed = {}  # model -> when it last failed; skipped for 10 minutes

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
                "has_odysseus_token": bool(self.data.get("odysseus_token")),
                "odysseus_model": " · ".join(self.data.get("odysseus_model", [])[1:])}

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
        # Sign out only when the Worker really doesn't know this PC: one stray 401 isn't enough.
        if status == 401 and auth and self.signed_in and (path == "/api/me" or self.call("GET", "/api/me")[0] == 401):
            if self.signed_in:
                self.forget("The Worker no longer accepts this PC's sign-in")
        try:
            return status, json.loads(raw or b"null")
        except ValueError:
            return status, None

    # ---- Google sign-in -----------------------------------------------------------
    def sign_in(self, on_done: Callable[[], None] = lambda: None) -> dict:
        if not self.url.startswith(("https://", "http://127.0.0.1:")):  # 127.0.0.1: wrangler dev
            return {"ok": False, "error": "Enter your Morpheus Worker address (https://…) first."}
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

    # Odysseus lists every chat model it knows, cloud ones (GitHub Copilot, NVIDIA, ...) included, and
    # some of them may not work. Morpheus tries the one that last worked first, then models on this PC
    # (Ollama and the like), skips any that fail, and remembers the first that answers.
    LOCAL_HINTS = ("ollama", "local", "lm studio", "llama", "localhost", "127.0.0.1")
    ODYSSEUS_TIMEOUT = 25  # seconds: past this the Worker has already moved on to another AI

    def _ody_req(self, path, data=None, ctype=None, timeout=15):
        h = {"Authorization": "Bearer " + self.data.get("odysseus_token", "")}
        if ctype:
            h["Content-Type"] = ctype
        with urllib.request.urlopen(urllib.request.Request(self.cfg.base_url + path, data=data, headers=h),
                                    timeout=timeout) as r:
            return json.loads(r.read())

    def odysseus_models(self) -> list:
        """Every (endpoint id, endpoint name, model) Odysseus offers, models on this PC first."""
        eps = self._ody_req("/api/companion/models").get("endpoints") or []
        out = [(str(e.get("endpoint_id")), str(e.get("name", "")), str(m)) for e in eps for m in (e.get("models") or [])]
        return sorted(out, key=lambda c: not any(h in (c[1] + " " + c[2]).lower() for h in self.LOCAL_HINTS))

    def _ody_stream(self, text: str, model: tuple, timeout: float, on_part) -> str:
        """The same answer as /api/chat, handed over word by word."""
        form = urllib.parse.urlencode({"message": text, "session": self._ody_session, "mode": "chat", "allow_bash": "false",
                                       "selected_model": model[2], "selected_endpoint_id": model[0]}).encode()
        req = urllib.request.Request(self.cfg.base_url + "/api/chat_stream", form,
                                     {"Authorization": "Bearer " + self.data.get("odysseus_token", "")})
        said, final = "", ""
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                for raw in r:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    if line[5:].strip() == "[DONE]":
                        break
                    e = json.loads(line[5:])
                    if not isinstance(e, dict):
                        continue
                    if not e.get("type") and isinstance(e.get("delta"), str) and not e.get("thinking"):
                        said += e["delta"]
                        on_part(e["delta"])
                    elif e.get("type") == "final_response":
                        final = str(e.get("content") or "")
                    elif e.get("error") and not said:
                        raise ValueError(str(e["error"])[:200])
        except urllib.error.HTTPError as e:
            if e.code not in (404, 405):
                raise
            return ""  # an older Odysseus, without streaming
        except (OSError, ValueError):
            if not said:  # nothing was spoken yet, so another model can still take over
                raise
        return (said or final).strip()

    def warm(self):
        """The owner just started talking: have Ollama load the model now, so it's ready when they finish."""
        chosen = self.data.get("odysseus_model")
        if not chosen or "ollama" not in str(chosen[1]).lower() or self.card_busy() or time.time() - self._warmed < 60:
            return
        self._warmed = time.time()
        try:
            urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:11434/api/generate", json.dumps(
                {"model": chosen[2], "keep_alive": "30m"}).encode(), {"Content-Type": "application/json"}), timeout=60).close()
        except OSError:
            pass  # it loads with the question instead

    def ask_odysseus(self, text: str, on_part=None) -> str:
        """One question to the local Odysseus chat, in a session kept for Morpheus."""
        chosen = self.data.get("odysseus_model")  # [endpoint id, name, model] that last answered
        candidates = ([tuple(chosen)] if chosen else []) + [c for c in self.odysseus_models() if list(c) != chosen]
        if not candidates:
            raise RuntimeError("Odysseus has no chat model set up")
        fresh = [c for c in candidates if time.time() - self._ody_failed.get(c, 0) > 600]
        deadline = time.time() + self.ODYSSEUS_TIMEOUT  # one question never waits longer than this in all
        errors = []
        for c in fresh or candidates:  # broken models fail in about a second; slow ones are what the deadline is for
            left = deadline - time.time()
            if left < 3:
                break
            try:
                if not self._ody_session or self._ody_model != c:
                    form = urllib.parse.urlencode({"name": "Odie", "endpoint_id": c[0], "model": c[2]}).encode()
                    self._ody_session = str(self._ody_req("/api/session", form, "application/x-www-form-urlencoded")["id"])
                    self._ody_model = c
                body = json.dumps({"message": text, "session": self._ody_session}).encode()
                answer = (self._ody_stream(text, c, left, on_part) if on_part else "") or str(self._ody_req("/api/chat", body, "application/json", left).get("response", "")).strip()
            except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
                self._ody_session = ""
                self._ody_failed[c] = time.time()
                errors.append(f"{c[1]} {c[2]}: {e}")
                continue
            if answer:
                if chosen != list(c):
                    self.data["odysseus_model"] = list(c)
                    self.store.save(self.data)
                    self.log(f"Odysseus answers with {c[1]} · {c[2]}")
                return answer
        raise RuntimeError("; ".join(errors) or "Odysseus gave an empty answer")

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
                    self._link = (ws, asyncio.get_running_loop())
                    asyncio.create_task(asyncio.to_thread(self._new_models))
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

    def _new_models(self):
        """Which models the paid AI accounts start from is set on the Worker, so changing one needs no new app."""
        status, s = self.call("GET", "/api/settings")
        if status == 200 and self.vault:
            self.vault.set_defaults((s or {}).get("pc_models"))

    def send_picture(self, event: dict):
        """Tells the phone how far a picture is, through the Worker. Never what it's of."""
        link = self._link
        if link and self.bridge_state == "connected":
            asyncio.run_coroutine_threadsafe(link[0].send(json.dumps({"type": "picture", **event})), link[1])

    async def _keepalive(self, ws):
        while True:
            await asyncio.sleep(30)
            await ws.send("ping")

    async def _answer(self, ws, raw):
        try:
            m = json.loads(raw)
        except ValueError:
            return
        if m.get("type") == "warm":
            return await asyncio.to_thread(self.warm)
        if m.get("type") != "ask":
            return
        text = str(m.get("text", ""))[:4000]
        loop, on_part, sender, words = asyncio.get_running_loop(), None, None, asyncio.Queue()
        if m.get("parts") is True:
            def on_part(piece):
                loop.call_soon_threadsafe(words.put_nowait, piece)

            async def send_words():
                while (piece := await words.get()) is not None:
                    await ws.send(json.dumps({"type": "part", "id": m.get("id"), "text": piece}))
            sender = asyncio.create_task(send_words())

        async def words_sent():  # the answer goes last, after every word before it
            if sender:
                loop.call_soon(words.put_nowait, None)
                await sender

        def local():
            try:
                return self.ask_odysseus(text, on_part)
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
            await words_sent()
            await ws.send(json.dumps({"type": "answer", "id": m.get("id"), "text": None}))
            return
        await words_sent()
        await ws.send(json.dumps({"type": "answer", "id": m.get("id"), "text": answer, "brain": brain,
                                  "cost_usd": round(cost, 6)}))
