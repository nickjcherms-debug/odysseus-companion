"""The app's own chat, with Odysseus doing the work behind it.

Python holds the Odysseus token and reads the answers; the page only gets events. A running answer lives here in
full, so switching chats, reloading the page or losing the connection never loses or doubles any of it."""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable, Optional

START = "Odysseus isn't running. Start it under Settings, then send again."
LINK = "Link Odysseus on the AI accounts page (under Settings), then send again."
BATCH = 0.05  # seconds between text events
OUTPUT = 4000  # characters of a step's output the page gets
LATE = 240  # seconds to wait for an answer that was accepted but hasn't started
QUIET = 60  # seconds without even a heartbeat (they come every 10) before the connection counts as dropped


class ChatError(Exception):
    """Shown to the owner."""


class _Live:
    """One answer being written."""

    def __init__(self):
        self.text, self.steps, self.ask, self.error, self.seq = "", [], None, "", 0
        self.run = ""  # Odysseus stops an answer only for someone who knows which one
        self.after = 0  # messages the chat had before, when this one carries on after a permission

    def view(self) -> dict:
        return {"text": self.text, "steps": [dict(s) for s in self.steps], "ask": self.ask, "seq": self.seq}


def _short(v) -> str:
    v = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) if v else ""
    return " ".join(v.split())[:200]


def _step(e: dict, state: str) -> dict:
    return {"id": str(e.get("call_id") or e.get("tool") or ""), "name": str(e.get("tool") or "tool"), "state": state,
            "summary": _short(e.get("command")), "output": str(e.get("output") or "")[-OUTPUT:]}


def _finished(e: dict) -> str:
    bad = e.get("exit_code") not in (None, 0) or bool(e.get("error"))
    return "waiting" if e.get("ask_user") or e.get("approval_required") else "failed" if bad else "done"


def _message(m: dict) -> Optional[dict]:
    if m.get("role") not in ("user", "assistant"):
        return None
    content, meta = m.get("content"), m.get("metadata") or {}
    if isinstance(content, list):
        content = "\n".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    events = [e for e in meta.get("tool_events") or [] if isinstance(e, dict)]
    ask = next((e["ask_user"] for e in reversed(events) if isinstance(e.get("ask_user"), dict)), None)
    return {"id": str(meta.get("_db_id") or ""), "role": m["role"], "text": str(content or ""),
            "steps": [_step(e, _finished(e)) for e in events], "ask": ask if ask and not ask.get("resolved") else None}


class Chat:
    def __init__(self, account, push: Callable[[dict], None], log: Callable[[str], None] = lambda m: None):
        self.account, self.push, self.log = account, push, log
        self._live: dict[str, _Live] = {}
        self._lock = threading.RLock()
        self._answered: set[str] = set()

    # ---- Odysseus ---------------------------------------------------------------------------------
    def _open(self, method: str, path: str, form: Optional[dict] = None, timeout: float = 20,
              headers: Optional[dict] = None):
        token = self.account.data.get("odysseus_token")
        if not token:
            raise ChatError(LINK)
        req = urllib.request.Request(
            self.account.cfg.base_url + path, method=method, headers={"Authorization": "Bearer " + token, **(headers or {})},
            data=None if form is None else urllib.parse.urlencode({k: v for k, v in form.items() if v is not None}).encode())
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise ChatError(LINK) from None
            if e.code == 404:
                raise ChatError("That chat no longer exists.") from None
            try:
                why = json.loads(e.read()).get("detail")
                why = why.get("message") if isinstance(why, dict) else why
            except (ValueError, AttributeError):
                why = None
            raise ChatError(why if isinstance(why, str) else f"Odysseus had a problem ({e.code}). Try again.") from None
        except TimeoutError:
            e = ChatError("Odysseus is taking very long. Open this chat again in a minute to see if it answered.")
            e.slow = True
            raise e from None
        except OSError:
            raise ChatError(START) from None

    def _json(self, method: str, path: str, form: Optional[dict] = None, headers: Optional[dict] = None):
        with self._open(method, path, form, headers=headers) as r:
            return json.loads(r.read() or b"null")

    @staticmethod
    def _id(chat_id: str) -> str:
        return urllib.parse.quote(str(chat_id), safe="")

    # ---- chats --------------------------------------------------------------------------------------
    def chats(self) -> list[dict]:
        found = [{"id": s["id"], "name": s.get("name") or "Chat", "updated": s.get("last_message_at") or s.get("updated_at") or ""}
                 for s in self._json("GET", "/api/sessions") if not s.get("archived") and s.get("message_count", 1)]
        return sorted(found, key=lambda c: c["updated"], reverse=True)

    def search(self, q: str) -> list[dict]:
        seen: dict[str, dict] = {}
        for c in self.chats():
            if q.lower() in c["name"].lower():
                seen[c["id"]] = {"id": c["id"], "name": c["name"], "snippet": ""}
        for m in self._json("GET", "/api/search?" + urllib.parse.urlencode({"q": q, "limit": 50})):
            seen.setdefault(m["session_id"], {"id": m["session_id"], "name": m.get("session_name") or "Chat",
                                              "snippet": _short(m.get("content_snippet") or m.get("content"))})
        return list(seen.values())[:30]

    def models(self) -> list[dict]:
        hints = self.account.LOCAL_HINTS
        out = [{"endpoint_id": str(e["endpoint_id"]), "endpoint": str(e.get("name") or ""), "model": str(m),
                "local": any(h in f"{e.get('name')} {e.get('endpoint_url')}".lower() for h in hints)}
               for e in self._json("GET", "/api/companion/models").get("endpoints") or [] for m in e.get("models") or []]
        return sorted(out, key=lambda m: not m["local"])

    def open(self, chat_id: str) -> dict:
        with self._lock:
            running = chat_id in self._live
        if not running and self._running(chat_id):
            self._follow(chat_id, None)
        # The running answer first, history second: if it ends in between, history has it and the page drops the copy.
        with self._lock:
            live = self._live.get(chat_id)
            view = live.view() if live else None
        h = self._json("GET", "/api/history/" + self._id(chat_id))
        messages = [m for m in map(_message, h.get("history") or []) if m and (m["text"] or m["steps"] or m["ask"])]
        with self._lock:
            if chat_id not in self._live:
                view = None
        if view and len(messages) > live.after and messages[-1]["role"] == "assistant":
            messages.pop()  # Odysseus saves as it goes; the running copy is newer
        return {"id": chat_id, "name": h.get("name") or "", "model": h.get("model"), "endpoint_id": h.get("endpoint_id"),
                "messages": messages, "live": view}

    def rename(self, chat_id: str, name: str) -> None:
        self._json("PATCH", "/api/session/" + self._id(chat_id), {"name": name.strip()[:200] or "Chat"})

    def delete(self, chat_id: str) -> None:
        if chat_id in self._live:
            self.stop(chat_id)
        self._json("DELETE", "/api/session/" + self._id(chat_id))

    def delete_all(self) -> dict:
        """Every chat in the list. Archived ones aren't shown here, so they stay; Odysseus itself refuses starred ones."""
        kept = {}
        for c in self.chats():
            try:
                self.delete(c["id"])
            except ChatError as e:
                if getattr(e, "slow", False):
                    raise
                kept[c["id"]] = str(e)
        left = [c["id"] for c in self.chats()]  # also says so if Odysseus has stopped
        return {"left": len(left), "why": next((kept[i] for i in left if i in kept), "")}

    def stop(self, chat_id: str) -> None:
        live = self._live.get(chat_id)
        if not live:
            return  # it ended by itself
        end = time.time() + 5
        while not live.run and time.time() < end:
            time.sleep(0.05)
        r = self._json("POST", "/api/chat/stop/" + self._id(chat_id), {}, {"X-Odysseus-Run-Id": live.run})
        if not r.get("stopped") and self._running(chat_id):
            raise ChatError("It didn't stop. Press Stop again.")

    def busy(self) -> bool:
        return bool(self._live)

    # ---- answers --------------------------------------------------------------------------------------
    def send(self, chat_id: Optional[str], text: str, endpoint_id: str, model: str, tools: bool, ody) -> dict:
        """With tools, the message goes through the owner's own Odysseus window: Odysseus gives connector tools, and asks
        permission, only to a signed-in person. Without them the app's limited token is enough."""
        text = text.strip()
        if not text:
            raise ChatError("Type a message first.")
        if not model:
            raise ChatError("Pick a model first. If there are none, add one in Odysseus.")
        if not chat_id:
            chat_id = self._json("POST", "/api/session", {
                "name": " ".join(text.split())[:60], "endpoint_id": endpoint_id, "model": model})["id"]
        with self._lock:
            if chat_id in self._live:
                raise ChatError("It's still answering. Wait, or press Stop.")
            live = self._live[chat_id] = _Live()
        try:
            form = {"message": text, "session": chat_id, "mode": "agent" if tools else "chat", "allow_bash": "false",
                    "allow_web_search": "true" if tools else "false",
                    "selected_model": model, "selected_endpoint_id": endpoint_id}
            if tools:
                stream = ody.start_stream("/api/chat_stream", form)  # nothing to read here; the reader joins it
            else:
                stream = self._open("POST", "/api/chat_stream", form, timeout=QUIET)
        except Exception as e:
            if not self._started_late(chat_id, e):
                with self._lock:
                    self._live.pop(chat_id, None)
                e.chat_id = chat_id
                raise
            stream = None
        self._read(chat_id, live, stream)
        return {"id": chat_id}

    def _started_late(self, chat_id: str, e: Exception) -> bool:
        """Odysseus can work for minutes before it starts, such as when it shortens a long chat. That isn't a failure."""
        end = time.time() + (LATE if getattr(e, "slow", False) else 0)
        while time.time() < end:
            try:
                if self._running(chat_id):
                    return True
            except ChatError:
                pass
            time.sleep(1)
        return False

    def answer(self, chat_id: str, approval_id: str, decision: str, ody) -> None:
        """Passes on the owner's click on one of Odysseus's permission cards.

        Odysseus takes these only from a signed-in person and refuses the app's token, so this goes through the owner's
        own Odysseus window. Nothing but a click on the app's page may call it."""
        messages = self.open(chat_id)["messages"]
        last = (messages or [{}])[-1]
        ask = last.get("ask") or {}
        if ask.get("approval_id") != approval_id or decision not in [o.get("value") for o in ask.get("options") or []]:
            raise ChatError("That question was already answered or has expired.")
        with self._lock:
            if approval_id in self._answered:
                raise ChatError("That question was already answered.")
            self._answered.add(approval_id)
        try:
            ody.start_stream("/api/chat_stream", {
                "message": "", "session": chat_id, "mode": "agent", "allow_bash": "false",
                "tool_approval_id": approval_id, "tool_approval_decision": decision})
        except Exception as e:
            if not self._started_late(chat_id, e):
                self._answered.discard(approval_id)
                raise
        self._follow(chat_id, None, len(messages))

    def _follow(self, chat_id: str, stream, after: int = 0) -> None:
        with self._lock:
            if chat_id in self._live:
                return
            live = self._live[chat_id] = _Live()
            live.after = after
        self._read(chat_id, live, stream)

    def _running(self, chat_id: str) -> bool:
        return self._json("GET", "/api/chat/stream_status/" + self._id(chat_id)).get("status") == "streaming"

    def _event(self, chat_id: str, live: _Live, kind: str, **data) -> None:
        with self._lock:
            live.seq += 1
            seq = live.seq
        self.push({"chat": chat_id, "seq": seq, "kind": kind, **data})

    def _read(self, chat_id, live, stream) -> None:
        threading.Thread(target=self._reader, args=(chat_id, live, stream), daemon=True).start()

    def _reader(self, chat_id: str, live: _Live, stream) -> None:
        fails = 0
        self._event(chat_id, live, "start")
        try:
            while True:
                try:
                    if stream is None:
                        # Odysseus replays the whole answer to anyone who joins, so start it again from nothing.
                        stream = self._open("GET", "/api/chat/resume/" + self._id(chat_id), timeout=QUIET)
                        with self._lock:
                            live.text, live.steps, live.ask = "", [], None
                        self._event(chat_id, live, "reset")
                    live.run = stream.headers.get("X-Odysseus-Run-Id") or live.run
                    if self._take(chat_id, live, stream):
                        break
                except (OSError, ValueError) as e:
                    self.log(f"Chat connection dropped: {type(e).__name__}")
                except ChatError:
                    pass
                stream = None
                try:
                    if not self._running(chat_id):
                        # Over before it said so. The history knows whether anything was kept.
                        last = (self._json("GET", "/api/history/" + self._id(chat_id)).get("history") or [{}])[-1]
                        if last.get("role") == "user":
                            live.error = ("Odysseus stopped partway, so this answer isn't finished or saved. Send your message again."
                                          if live.text or live.steps else
                                          "Odysseus stopped without answering. Try again, or pick another model.")
                        break
                    fails = 0
                except ChatError:
                    fails += 1
                    if fails > 30:
                        live.error = "Lost the connection to Odysseus. Open this chat again once it's running."
                        break
                time.sleep(1)
        finally:
            with self._lock:
                self._live.pop(chat_id, None)
            self._event(chat_id, live, "done", error=live.error)

    def _take(self, chat_id: str, live: _Live, stream) -> bool:
        """Reads until the answer ends (True) or the connection does (False)."""
        waiting, sent = "", time.monotonic()

        def flush():
            nonlocal waiting, sent
            if waiting:
                with self._lock:
                    live.text += waiting
                self._event(chat_id, live, "text", text=waiting)
                waiting = ""
            sent = time.monotonic()
        with stream:
            for raw in stream:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                line = line[5:].strip()
                if line == "[DONE]":
                    flush()
                    return True
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(e, dict):
                    continue
                kind = e.get("type")
                if not kind and isinstance(e.get("delta"), str):
                    if not e.get("thinking"):
                        waiting += e["delta"]
                        if time.monotonic() - sent >= BATCH:
                            flush()
                    continue
                flush()
                self._typed(chat_id, live, kind, e)
        flush()
        return False

    def _typed(self, chat_id: str, live: _Live, kind, e: dict) -> None:
        if kind in ("tool_start", "tool_output"):
            step = _step(e, "running" if kind == "tool_start" else _finished(e))
            with self._lock:
                old = next((s for s in live.steps if s["id"] == step["id"] and s["state"] == "running"), None)
                if old:
                    step["summary"] = step["summary"] or old["summary"]
                    live.steps[live.steps.index(old)] = step
                else:
                    live.steps.append(step)
            self._event(chat_id, live, "step", step=step)
        elif kind == "ask_user" and isinstance(e.get("data"), dict):
            live.ask = e["data"]
            self._event(chat_id, live, "ask", ask=live.ask)
        elif kind == "final_response" and e.get("content"):
            with self._lock:
                live.text = str(e["content"])
            self._event(chat_id, live, "replace", text=live.text)
        elif not kind and e.get("error"):
            err = e["error"]
            live.error = str(err.get("message") if isinstance(err, dict) else err)[:500]
