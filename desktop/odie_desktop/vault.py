"""AI keys kept on this PC (encrypted with Windows DPAPI), monthly caps, the emergency stop,
and the Auto brain: the cheapest AI that answers, tried in the order local, Gemini, Claude, OpenAI.
Keys never leave this PC; the Worker only ever gets the answer."""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Callable, Optional

from .secret_store import SecretStore

# Estimates in US$ per million tokens, list prices checked 2026-12-19. Editable on the AI accounts page.
PROVIDERS = {
    "claude": {"model": "claude-haiku-5-5", "in": 0.10, "out": 0.50, "cap": None},
    "gemini": {"model": "gemini-3.1-flash-lite", "in": 0.25, "out": 1.50, "cap": None},
    "openai": {"model": "gpt-5.4-nano", "in": 0.20, "out": 1.25, "cap": None},
}
# What Odysseus Studio asks for bigger jobs, once the owner approves one. Prices checked 2026-12-26; editable on the Studio page.
STUDIO = {"claude": {"model": "claude-opus-5-6", "in": 4.0, "out": 20.0}}
STUDIO_TOKENS = 8000  # the longest answer
STUDIO_BYTES = 100_000  # the longest request; some models charge more per token past 100,000 tokens
MODEL_NAME = r"[A-Za-z0-9._:-]{2,80}"
AUTO_ORDER = ("local", "gemini", "claude", "openai")
PINS = ("auto", "local", *PROVIDERS)
MAX_TOKENS = 400  # replies are spoken aloud, so they are short
VOICE_MAX_TOKENS = 150  # the round device: a sentence or two, so speech starts sooner


class NoAnswer(Exception):
    pass


def _month() -> str:
    return time.strftime("%Y-%m")


def _http(url: str, headers: dict, body=None, timeout: float = 60):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers},
                                 method="GET" if body is None else "POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read()[:200].decode(errors='replace')}") from None


def _patience(max_tokens: int) -> float:
    return max(60, max_tokens / 15)  # seconds; long answers take minutes to write


def _claude(key, model, system, messages, max_tokens=MAX_TOKENS):
    d = _http("https://api.anthropic.com/v1/messages", {"x-api-key": key, "anthropic-version": "2023-06-01"},
              {"model": model, "max_tokens": max_tokens, "system": system, "messages": messages}, _patience(max_tokens))
    u = d.get("usage") or {}
    text = "".join(c.get("text", "") for c in d.get("content") or [] if c.get("type") == "text")
    return text, u.get("input_tokens", 0), u.get("output_tokens", 0)


def _gemini(key, model, system, messages, max_tokens=MAX_TOKENS):
    d = _http(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
              {"x-goog-api-key": key},
              {"systemInstruction": {"parts": [{"text": system}]},
               "contents": [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                            for m in messages],
               "generationConfig": {"maxOutputTokens": max_tokens}}, _patience(max_tokens))
    parts = (((d.get("candidates") or [{}])[0]).get("content") or {}).get("parts") or []
    u = d.get("usageMetadata") or {}
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    return text, u.get("promptTokenCount", 0), u.get("candidatesTokenCount", 0) + u.get("thoughtsTokenCount", 0)


def _openai(key, model, system, messages, max_tokens=MAX_TOKENS):
    d = _http("https://api.openai.com/v1/chat/completions", {"Authorization": "Bearer " + key},
              {"model": model, "max_completion_tokens": max_tokens,
               "messages": [{"role": "system", "content": system}, *messages]}, _patience(max_tokens))
    u = d.get("usage") or {}
    text = (((d.get("choices") or [{}])[0]).get("message") or {}).get("content") or ""
    return text, u.get("prompt_tokens", 0), u.get("completion_tokens", 0)


CALLS = {"claude": _claude, "gemini": _gemini, "openai": _openai}
# Listing models costs nothing, so Test never spends money.
TESTS = {
    "claude": ("https://api.anthropic.com/v1/models", lambda k: {"x-api-key": k, "anthropic-version": "2023-06-01"}),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/models", lambda k: {"x-goog-api-key": k}),
    "openai": ("https://api.openai.com/v1/models", lambda k: {"Authorization": "Bearer " + k}),
}


def _money(v, allow_none=False):
    if v is None or v == "":
        if allow_none:
            return None
        raise ValueError
    v = float(v)
    if not 0 <= v <= 1000:
        raise ValueError
    return v


def ceiling(price_in: float, price_out: float, text: str, max_tokens: int) -> float:
    """The most one request can cost: a token is never shorter than a byte, plus a little for the wrapping."""
    return ((len(text.encode()) + 1000) * price_in + max_tokens * price_out) / 1e6


class Vault:
    def __init__(self, store: Optional[SecretStore] = None):
        self._spend_lock = threading.Lock()
        self.store = store or SecretStore("odie-vault.bin")
        try:
            self.data = self.store.load()
        except (OSError, ValueError):
            self.data = {}

    def _save(self):
        self.store.save(self.data)

    def set_defaults(self, models) -> None:
        """The Worker's model and prices for each AI. What the owner chose on this PC still wins."""
        clean = {}
        for name, o in (models if isinstance(models, dict) else {}).items():
            try:
                if name in (*PROVIDERS, "studio") and re.fullmatch(MODEL_NAME, str(o["model"])):
                    clean[name] = {"model": o["model"], "in": _money(o["in"]), "out": _money(o["out"])}
            except (KeyError, ValueError, TypeError):
                continue  # a mistake there leaves this app's own
        if not clean or clean == self.data.get("defaults"):
            return
        for section, names in (("options", PROVIDERS), ("studio", ("claude",))):  # saved with the page, but never changed
            for p in names:
                mine, was = self.data.get(section, {}).get(p, {}), self._default(section, p)
                if all(mine.get(k, was[k]) == was[k] for k in ("model", "in", "out")):
                    for k in ("model", "in", "out"):
                        mine.pop(k, None)
        self.data["defaults"] = clean
        self._save()

    def _default(self, section: str, p: str) -> dict:
        given = self.data.get("defaults", {})
        return {**STUDIO[p], **given.get("studio", {})} if section == "studio" else {**PROVIDERS[p], **given.get(p, {})}

    def setting(self, p: str) -> dict:
        return {**self._default("options", p), **self.data.get("options", {}).get(p, {})}

    def studio_setting(self, p: str) -> dict:
        return {**self.setting(p), **(self._default("studio", p) if p in STUDIO else {}), **self.data.get("studio", {}).get(p, {})}

    def spent(self, p: Optional[str] = None) -> float:
        m = self.data.get("spend", {}).get(_month(), {})
        return m.get(p, 0.0) if p else sum(m.values())

    def public(self) -> dict:
        """Everything the app shows. Keys appear only as their last four characters."""
        keys = self.data.get("keys", {})
        return {"paused": bool(self.data.get("paused")), "pin": self.data.get("pin", "auto"),
                "spent_usd": round(self.spent(), 4),
                "providers": {p: {**self.setting(p), "key": "…" + keys[p][-4:] if p in keys else "",
                                  "spent_usd": round(self.spent(p), 4)} for p in PROVIDERS},
                "studio": {p: {k: self.studio_setting(p)[k] for k in ("model", "in", "out")} for p in PROVIDERS}}

    def set_key(self, p: str, key: str) -> dict:
        key = (key or "").strip()
        if p not in PROVIDERS:
            return {"ok": False, "error": "Unknown AI service"}
        if not re.fullmatch(r"[\x21-\x7e]{16,300}", key):
            return {"ok": False, "error": "That doesn't look like an API key. Paste the whole key."}
        self.data.setdefault("keys", {})[p] = key
        self._save()
        return {"ok": True, "message": "Key saved on this PC"}

    def remove_key(self, p: str) -> dict:
        self.data.get("keys", {}).pop(p, None)
        self._save()
        return {"ok": True, "message": "Key removed"}

    def set_options(self, values: dict) -> dict:
        before = json.loads(json.dumps(self.data))
        try:
            if "pin" in values:
                if values["pin"] not in PINS:
                    raise ValueError
                self.data["pin"] = values["pin"]
            sections = [("options", p, o) for p, o in (values.get("providers") or {}).items()]
            sections += [("studio", p, {k: v for k, v in o.items() if k != "cap"}) for p, o in (values.get("studio") or {}).items()]
            for section, p, o in sections:
                if p not in PROVIDERS:
                    raise ValueError
                cur = self.data.setdefault(section, {}).setdefault(p, {})
                if "model" in o:
                    if not re.fullmatch(MODEL_NAME, str(o["model"])):
                        raise ValueError
                    cur["model"] = o["model"]
                for k in ("in", "out"):
                    if k in o:
                        cur[k] = _money(o[k])
                if "cap" in o:
                    cur["cap"] = _money(o["cap"], allow_none=True)
        except (ValueError, TypeError):
            self.data = before  # drop half-applied changes
            return {"ok": False, "error": "Check the numbers: amounts are 0 to 1000 and model names have no spaces."}
        self._save()
        return {"ok": True, "message": "Saved"}

    def set_paused(self, paused: bool):
        self.data["paused"] = bool(paused)
        self._save()

    def test(self, p: str) -> dict:
        key = self.data.get("keys", {}).get(p)
        if not key:
            return {"ok": False, "error": "Add a key first"}
        url, headers = TESTS[p]
        try:
            _http(url, headers(key), timeout=15)
        except (RuntimeError, OSError) as e:
            return {"ok": False, "error": f"The key didn't work ({e})"}
        return {"ok": True, "message": "The key works"}

    def _has_room(self, p: str) -> bool:
        # One overall budget, the Morpheus page's: the Worker counts this PC's spend and stops asking at the cap.
        cap = self.setting(p)["cap"]
        return cap is None or self.spent(p) < cap

    def _record(self, p: str, cost: float):
        m = self.data.setdefault("spend", {}).setdefault(_month(), {})
        m[p] = m.get(p, 0.0) + cost
        self._save()

    def studio_problem(self, p: str, most: float) -> str:
        """Why this provider can't take a job costing up to `most`, or "" if it can."""
        if self.data.get("paused"):
            return "Morpheus is paused. Press Resume on the AI accounts page first."
        if p not in PROVIDERS or not self.data.get("keys", {}).get(p):
            return f"There's no {p} key on the AI accounts page."
        cap = self.setting(p)["cap"]
        if cap is not None and self.spent(p) + most > cap:
            return f"This could go over your monthly {p} cap."
        return ""

    def studio_owed(self, change: float = 0.0) -> float:
        """What Studio spent that Morpheus's monthly budget hasn't counted yet. Kept on disk until it has."""
        owed = max(0.0, self.data.get("studio_owed", 0.0) + change)
        if change:
            self.data["studio_owed"] = owed
            self._save()
        return owed

    def ask_once(self, p: str, system: str, text: str, limit_usd: float) -> tuple:
        """One paid request the owner approved, never retried. Returns (answer, cost in US$)."""
        o = self.studio_setting(p)
        most = ceiling(o["in"], o["out"], system + text, STUDIO_TOKENS)
        if most > limit_usd + 1e-9:
            raise NoAnswer("The model or its price changed after you approved this. Ask again to see the new amount.")
        with self._spend_lock:
            problem = self.studio_problem(p, most)
            if problem:
                raise NoAnswer(problem)
            self._record(p, most)  # held back first, so jobs running side by side can't pass the cap together
            self.studio_owed(most)
        cost = most  # if the connection breaks midway, count the most it could have cost
        try:
            answer, tin, tout = CALLS[p](self.data["keys"][p], o["model"], system, [{"role": "user", "content": text}], STUDIO_TOKENS)
            cost = tin / 1e6 * o["in"] + tout / 1e6 * o["out"]
        except RuntimeError:  # the provider refused the request, so there's nothing to pay
            cost = 0.0
            raise
        finally:
            with self._spend_lock:
                self._record(p, cost - most)
                self.studio_owed(cost - most)
        return answer.strip(), cost

    def ask(self, system: str, messages: list, ask_local: Optional[Callable[[], str]], voice: bool = False):
        """Returns (text, which AI answered, cost in US$). Raises NoAnswer when nothing could answer."""
        if self.data.get("paused"):
            raise NoAnswer("Morpheus is paused")
        pin = self.data.get("pin", "auto")
        errors = []
        for p in AUTO_ORDER if pin == "auto" else (pin,):
            try:
                if p == "local":
                    text = ask_local() if ask_local else ""
                    if text.strip():
                        return text.strip(), "local", 0.0
                    continue
                key = self.data.get("keys", {}).get(p)
                if not key or not self._has_room(p):
                    continue
                o = self.setting(p)
                text, tin, tout = CALLS[p](key, o["model"], system, messages, VOICE_MAX_TOKENS if voice else MAX_TOKENS)
                cost = tin / 1e6 * o["in"] + tout / 1e6 * o["out"]
                self._record(p, cost)
                if text.strip():
                    return text.strip(), p, cost
            except Exception as e:  # noqa: BLE001 - try the next AI
                errors.append(f"{p}: {e}")
        raise NoAnswer("; ".join(errors) or "No AI is set up or every cap is reached")
