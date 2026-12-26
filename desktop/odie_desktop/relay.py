"""Relay connector: keeps this PC connected to your Morpheus relay so paired phones
can reach Odysseus from anywhere, without opening a port on your router.

Phones talk to this connector through the relay with end-to-end encryption
(see e2e.py). The connector then forwards only the few Odysseus API calls the
Morph app needs, and only with the phone's own Odysseus token attached.
"""
from __future__ import annotations

import asyncio
import base64
import collections
import hashlib
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

from . import e2e
from .config import Config, log_dir
from .secret_store import SecretStore
from .updater import read_env_file

# The only Odysseus calls a phone may make through the relay.
ALLOWED = {
    ("GET", "/api/companion/ping"),
    ("GET", "/api/companion/info"),
    ("GET", "/api/companion/models"),
    ("GET", "/api/sessions"),
    ("POST", "/api/session"),
    ("POST", "/api/chat"),
}
FORWARD_HEADERS = {"authorization", "content-type", "accept"}
MAX_BODY = 2 * 1024 * 1024


def sha256_hex(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def unsafe_odysseus_settings(odysseus_dir: str) -> Optional[str]:
    """Relay traffic reaches Odysseus from this PC itself, so it must not be
    treated as trusted local traffic. Returns a reason to refuse, or None."""
    env = {**read_env_file(Path(odysseus_dir)), **{k: v for k, v in os.environ.items()
                                                    if k in ("AUTH_ENABLED", "LOCALHOST_BYPASS")}}
    if env.get("LOCALHOST_BYPASS", "").strip().lower() in ("1", "true", "yes", "on"):
        return ("LOCALHOST_BYPASS is on in Odysseus's .env file, which would let relay "
                "traffic skip the login. Set LOCALHOST_BYPASS=false and restart Odysseus.")
    if env.get("AUTH_ENABLED", "").strip().lower() in ("0", "false", "no", "off"):
        return "AUTH_ENABLED is off in Odysseus's .env file. Turn the login on to use the relay."
    return None


class DeviceBook:
    """Paired phones and the relay credentials, stored encrypted (DPAPI)."""

    def __init__(self):
        self.store = SecretStore("relay.bin")
        self.data = self.store.load() or {}
        self.data.setdefault("devices", {})
        changed = False
        if not self.data.get("room"):
            self.data["room"] = secrets.token_hex(16)
            changed = True
        if not self.data.get("pc_secret"):
            self.data["pc_secret"] = secrets.token_urlsafe(32)
            changed = True
        if changed:
            self.save()

    def save(self):
        self.store.save(self.data)

    @property
    def room(self) -> str:
        return self.data["room"]

    @property
    def pc_secret(self) -> str:
        return self.data["pc_secret"]

    def devices(self) -> dict:
        return self.data["devices"]

    def add(self, name: str, odysseus_token_id: str = "") -> dict:
        dev = secrets.token_urlsafe(12)
        relay_token = secrets.token_urlsafe(32)
        key = os.urandom(32)
        self.data["devices"][dev] = {
            "name": name or "Phone",
            "key": base64.b64encode(key).decode(),
            "token_hash": sha256_hex(relay_token),
            "odysseus_token_id": odysseus_token_id,
            "added": time.strftime("%Y-%m-%d %H:%M"),
        }
        self.save()
        return {"dev": dev, "relay_token": relay_token, "key": key}

    def remove(self, dev: str) -> Optional[dict]:
        d = self.data["devices"].pop(dev, None)
        self.save()
        return d

    def key(self, dev: str) -> Optional[bytes]:
        d = self.data["devices"].get(dev)
        return base64.b64decode(d["key"]) if d else None

    def sync_message(self) -> str:
        return json.dumps({"t": "sync", "devs": {k: v["token_hash"]
                                                  for k, v in self.data["devices"].items()}})


class RelayConnector:
    def __init__(self, cfg: Config, book: Optional[DeviceBook] = None):
        self.cfg = cfg
        self.book = book or DeviceBook()
        self.state = "off"          # off | connecting | connected | error
        self.detail = ""
        self.active_phones: dict[str, dict] = {}   # relay conn id -> {dev, channel}
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._ws = None
        self._tasks: set = set()
        self.events = collections.deque(maxlen=40)
        self.log_path = log_dir() / "relay.log"

    def log(self, text: str):
        """Recent relay activity for the Phone page and logs\\relay.log (no secrets)."""
        line = time.strftime("%H:%M:%S ") + text
        self.events.append(line)
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d ") + line + "\n")
        except OSError:
            pass

    def device_name(self, dev) -> str:
        return (self.book.devices().get(dev) or {}).get("name", "unknown phone")

    # ---- lifecycle ---------------------------------------------------------------
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="odie-relay")
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._loop and self._ws:
            asyncio.run_coroutine_threadsafe(self._ws.close(), self._loop)
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=10)
        self.state = "off"

    async def _sleep(self, seconds: float):
        end = time.time() + seconds
        while time.time() < end and not self._stop.is_set():
            await asyncio.sleep(0.25)

    def status(self) -> dict:
        return {
            "state": self.state,
            "detail": self.detail,
            "url": self.cfg.relay_url,
            "online_phones": sorted({p["dev"] for p in self.active_phones.values()}),
            "devices": [{"dev": k, "name": v["name"], "added": v["added"]}
                        for k, v in self.book.devices().items()],
            "events": list(self.events)[-15:][::-1],
        }

    def resync(self):
        """Push the current list of allowed phones to the relay."""
        if self._loop and self._ws:
            asyncio.run_coroutine_threadsafe(self._ws.send(self.book.sync_message()), self._loop)

    def _run(self):
        self._loop = asyncio.new_event_loop()
        try:
            self._loop.run_until_complete(self._main())
        finally:
            self._loop.close()
            self._loop = None

    def ws_url(self) -> str:
        base = self.cfg.relay_url.rstrip("/")
        if base.startswith("https://"):
            base = "wss://" + base[8:]
        elif base.startswith("http://"):
            base = "ws://" + base[7:]
        return f"{base}/pc/{self.book.room}"

    async def _main(self):
        from websockets.asyncio.client import connect
        from websockets.exceptions import InvalidStatus

        delay = 2
        while not self._stop.is_set():
            reason = unsafe_odysseus_settings(self.cfg.odysseus_dir)
            if reason:
                if self.detail != reason:
                    self.log("Not connecting: " + reason)
                self.state, self.detail = "error", reason
                await self._sleep(15)
                continue
            if not self.cfg.relay_url:
                self.state, self.detail = "error", "Add your relay address in Phone settings."
                await self._sleep(5)
                continue
            self.state, self.detail = "connecting", ""
            headers = {"Authorization": f"Bearer {self.book.pc_secret}"}
            register_key = self.book.data.get("register_key", "")
            if register_key:
                headers["X-Odie-Register"] = register_key
            try:
                async with connect(self.ws_url(), additional_headers=headers, ping_interval=25,
                                   ping_timeout=20, max_size=8 * 1024 * 1024) as ws:
                    self._ws = ws
                    self.state, self.detail = "connected", ""
                    delay = 2
                    await ws.send(self.book.sync_message())
                    self.log(f"PC connected to the relay ({len(self.book.devices())} phone(s) allowed)")
                    async for raw in ws:
                        await self._on_relay_message(ws, raw)
            except InvalidStatus as e:
                code = e.response.status_code
                self.state = "error"
                self.detail = {
                    401: "The relay doesn't recognize this PC. If you reset the relay, "
                         "clear this PC's relay pairing and pair again.",
                    403: "The relay needs its registration key the first time. "
                         "Enter it in Phone settings.",
                }.get(code, f"The relay refused the connection (HTTP {code}).")
                self.log(self.detail)
            except (OSError, asyncio.TimeoutError, Exception) as e:  # noqa: BLE001
                if self._stop.is_set():
                    break
                self.state, self.detail = "error", f"Can't reach the relay ({type(e).__name__})."
                self.log(f"Relay connection lost: {type(e).__name__}: {str(e)[:120]}")
            finally:
                self._ws = None
                self.active_phones.clear()
            if self._stop.is_set():
                break
            await self._sleep(delay)
            delay = min(delay * 2, 60)
        self.state = "off"

    # ---- messages ------------------------------------------------------------------
    async def _on_relay_message(self, ws, raw):
        try:
            msg = json.loads(raw)
        except ValueError:
            return
        t = msg.get("t")
        if t == "open":
            self.active_phones[msg["c"]] = {"dev": msg.get("dev"), "channel": None}
            self.log(f"{self.device_name(msg.get('dev'))} connected")
        elif t == "close":
            gone = self.active_phones.pop(msg.get("c"), None)
            if gone:
                self.log(f"{self.device_name(gone['dev'])} disconnected")
        elif t == "synced":
            self.log(f"Relay has {msg.get('n')} phone(s) on its allowed list")
        elif t == "from":
            # Handle each phone message on its own so a long chat reply
            # doesn't hold up other messages.
            task = asyncio.create_task(self._on_phone_frame(ws, msg.get("c"), msg.get("m", "")))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _reply(self, ws, conn: str, text: str):
        await ws.send(json.dumps({"t": "to", "c": conn, "m": text}))

    async def _on_phone_frame(self, ws, conn: str, text: str):
        phone = self.active_phones.get(conn)
        if not phone:
            return
        try:
            frame = json.loads(text)
        except ValueError:
            return
        if frame.get("t") == "hello":
            key = self.book.key(phone["dev"])  # identity proven to the relay by its token
            try:
                phone_nonce = e2e.b64d(frame.get("n", ""))
                pc_nonce = e2e.new_nonce()
                phone["channel"] = e2e.Channel(key, phone["dev"], phone_nonce, pc_nonce)
            except (e2e.E2EError, ValueError, TypeError):
                self.log(f"{self.device_name(phone['dev'])}: no key for this phone on this PC; disconnected it")
                await ws.send(json.dumps({"t": "close", "c": conn}))
                return
            await self._reply(ws, conn, json.dumps({"t": "hello", "n": e2e.b64e(pc_nonce)}))
            return
        if frame.get("t") == "msg" and phone.get("channel"):
            try:
                request = phone["channel"].open(frame)
            except e2e.E2EError:
                # Wrong key or tampering: drop this connection.
                self.log(f"{self.device_name(phone['dev'])}: message failed to decrypt; disconnected it")
                await ws.send(json.dumps({"t": "close", "c": conn}))
                return
            response = await asyncio.get_running_loop().run_in_executor(None, self.forward, request)
            note = ""
            if response.get("s", 0) >= 400:
                try:
                    body = e2e.b64d(response.get("b") or "")[:160].decode("utf-8", "replace")
                except ValueError:
                    body = ""
                note = " " + body.replace("\n", " ")
            self.log(f"{self.device_name(phone['dev'])}: {request.get('m')} "
                     f"{str(request.get('p', '')).split('?')[0]} -> {response.get('s')}{note}")
            channel = phone.get("channel")
            if channel and conn in self.active_phones:
                await self._reply(ws, conn, channel.seal(response))

    # ---- forwarding to Odysseus ----------------------------------------------------
    def forward(self, req: dict) -> dict:
        rid = req.get("id")
        method = str(req.get("m", "")).upper()
        target = str(req.get("p", ""))
        path, _, query = target.partition("?")
        if (method, path) not in ALLOWED or ".." in path:
            return {"id": rid, "s": 403, "h": {}, "b": e2e.b64e(b'{"detail":"Not allowed through the relay"}')}
        if query and method != "GET":
            query = ""
        headers = {k: v for k, v in (req.get("h") or {}).items() if k.lower() in FORWARD_HEADERS}
        auth = next((v for k, v in headers.items() if k.lower() == "authorization"), "")
        if not auth.startswith("Bearer ody_"):
            return {"id": rid, "s": 401, "h": {},
                    "b": e2e.b64e(b'{"detail":"The phone sent no Odysseus token (checked by the desktop app)"}')}
        try:
            body = e2e.b64d(req["b"]) if req.get("b") else None
        except ValueError:
            body = None
        if body and len(body) > MAX_BODY:
            return {"id": rid, "s": 413, "h": {}, "b": e2e.b64e(b'{"detail":"Too large"}')}
        url = f"http://127.0.0.1:{self.cfg.port}{path}" + (f"?{query}" if query else "")
        r = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(r, timeout=180) as resp:
                status, rh, data = resp.status, resp.headers, resp.read(MAX_BODY * 4)
        except urllib.error.HTTPError as e:
            status, rh, data = e.code, e.headers, e.read(MAX_BODY)
        except (urllib.error.URLError, OSError, TimeoutError):
            return {"id": rid, "s": 503, "h": {},
                    "b": e2e.b64e(b'{"detail":"Odysseus isn\'t running on your PC right now"}')}
        ctype = rh.get("Content-Type", "application/json") if rh else "application/json"
        return {"id": rid, "s": status, "h": {"content-type": ctype}, "b": e2e.b64e(data)}

    # ---- pairing ---------------------------------------------------------------------
    def pairing_payload(self, new_device: dict, odysseus_token: str) -> dict:
        """What goes into the QR code. Shown only on this PC's screen."""
        return {
            "v": 2,
            "relay": self.cfg.relay_url.rstrip("/"),
            "room": self.book.room,
            "dev": new_device["dev"],
            "rt": new_device["relay_token"],
            "k": base64.b64encode(new_device["key"]).decode(),
            "token": odysseus_token,
        }
