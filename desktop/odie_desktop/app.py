"""Odysseus desktop app: a window and tray icon in place of the PowerShell launcher."""
from __future__ import annotations

import itertools
import os
import shutil
import socket
import sys
import json
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import asdict
from pathlib import Path

import webview

from . import config as config_mod
from . import device as odie_device
from . import preview_guard, self_update, system
from .account import OdieAccount
from .chat import Chat
from .pictures import PictureError, Pictures
from .relay import RelayConnector
from .server import ServerManager
from .studio.service import Studio
from .updater import UpdateError, Updater

SINGLE_INSTANCE_PORT = 47613
# Previews get their own process, so a page stuck in a loop can't freeze the chat.
BROWSER_ARGS = "--site-per-process"
UI_DIR = (Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "ui"
          if getattr(sys, "frozen", False) else Path(__file__).parent / "ui")
ICON = UI_DIR / "icon.png"


# A small bar added to Odysseus's pages inside this window, to get back to the
# command center. It only calls show_home; nothing else is reachable from there.
BACK_BAR_JS = r"""
(function () {
  if (document.getElementById('odie-desktop-back')) return;
  var b = document.createElement('button');
  b.id = 'odie-desktop-back';
  b.type = 'button';
  b.textContent = '\u2190 Command center';
  b.title = 'Back to the Odysseus desktop app (Ctrl+Shift+H)';
  b.setAttribute('aria-label', 'Back to the command center');
  var s = b.style;
  s.position = 'fixed'; s.left = '12px'; s.bottom = '12px'; s.zIndex = '2147483647';
  s.padding = '8px 14px'; s.minHeight = '36px'; s.borderRadius = '999px';
  s.border = '1px solid #2A3A55'; s.background = 'rgba(14,23,38,0.92)'; s.color = '#E3B25A';
  s.font = '600 13px Segoe UI, sans-serif'; s.cursor = 'pointer'; s.opacity = '0.85';
  s.boxShadow = '0 4px 14px rgba(0,0,0,0.35)';
  b.onmouseenter = function () { s.opacity = '1'; };
  b.onmouseleave = function () { s.opacity = '0.85'; };
  function home() { if (window.pywebview && window.pywebview.api) window.pywebview.api.show_home(); }
  b.onclick = home;
  document.addEventListener('keydown', function (e) {
    if (e.ctrlKey && e.shiftKey && (e.key === 'H' || e.key === 'h')) { e.preventDefault(); home(); }
  });
  (document.body || document.documentElement).appendChild(b);
})();
"""


class Api:
    """Methods the window's JavaScript can call (window.pywebview.api.*).

    The same window also shows Odysseus's own pages, and pywebview gives every
    page this API. So every method except show_home refuses to run unless the
    window is on the desktop app's own page (see DesktopApp.on_home_page).
    """

    def __init__(self, app: "DesktopApp"):
        self._app = app

    def _guard(self):
        if not self._app.on_home_page():
            raise PermissionError("Only the desktop app's own page can do that.")

    def show_home(self):
        self._app.show_home()
        return True

    # server
    def status(self):
        self._guard()
        a = self._app
        return {"server": a.server.status(), "version": a.updater.current(),
                "app_update": getattr(a, "app_update", {"build": self_update.BUILD}),
                "updates": a.updater.state, "settings": asdict(a.cfg),
                "autostart": system.autostart_enabled(), "busy": a.busy,
                "relay": a.relay.status(),
                "relay_has_register_key": bool(a.relay.book.data.get("register_key"))}

    def start(self):
        self._guard()
        return self._app.background("Starting Odysseus", self._app.server.start)

    def stop(self):
        self._guard()
        return self._app.background("Stopping Odysseus", self._app.server.stop)

    def restart(self):
        self._guard()
        return self._app.background("Restarting Odysseus", self._app.server.restart)

    def open_chat(self):
        self._guard()
        self._app.show_odysseus("/")

    def open_log(self, which="server"):
        self._guard()
        logs = config_mod.log_dir()
        name = {"server": "odysseus-server.log", "updates": "updates.log",
                "test": "update-test-server.log", "relay": "relay.log"}.get(which, "odysseus-server.log")
        path = logs / name
        if not path.exists():
            path.write_text("", encoding="utf-8")
        os.startfile(str(path))  # noqa: S606 - opens in the user's text editor

    def choose_folder(self):
        self._guard()
        result = self._app.window.create_file_dialog(webview.FOLDER_DIALOG)
        return result[0] if result else None

    # settings
    def save_settings(self, values: dict):
        self._guard()
        cfg = self._app.cfg
        restart_needed = False
        for key in ("odysseus_dir", "port", "start_server_on_launch",
                    "test_port", "staging_dir", "nightly_test",
                    "auto_apply_passing"):
            if key in values and getattr(cfg, key) != values[key]:
                if key in ("odysseus_dir", "port"):
                    restart_needed = True
                setattr(cfg, key, values[key])
        if "autostart_at_signin" in values:
            cfg.autostart_at_signin = bool(values["autostart_at_signin"])
            system.set_autostart(cfg.autostart_at_signin)
        config_mod.save(cfg)
        return {"restart_needed": restart_needed}

    # relay
    def save_relay(self, url: str, register_key: str, enabled: bool):
        self._guard()
        a = self._app
        url = (url or "").strip().rstrip("/")
        if enabled and not url.startswith("https://"):
            return {"ok": False, "error": "The relay address should start with https://"}
        a.cfg.relay_url = url
        a.cfg.relay_enabled = bool(enabled)
        config_mod.save(a.cfg)
        if register_key:
            a.relay.book.data["register_key"] = register_key.strip()
            a.relay.book.save()
        a.relay.stop()
        if a.cfg.relay_enabled:
            a.relay.start()
        return {"ok": True}

    def pair_relay_phone(self, name: str):
        self._guard()
        return self._app.pair_relay_phone((name or "").strip()[:40] or "Phone")

    def remove_relay_phone(self, dev: str):
        self._guard()
        return self._app.remove_relay_phone(dev)

    # Morpheus account (Google sign-in on your Worker) and the round device
    def odie_status(self):
        self._guard()
        a = self._app
        return {**a.account.status(), "device": a.device_state}

    def odie_save_url(self, url: str):
        self._guard()
        url = (url or "").strip().rstrip("/")
        if url and not url.startswith("https://"):
            return {"ok": False, "error": "The Worker address should start with https://"}
        a = self._app
        a.cfg.extra["odie_url"] = url
        config_mod.save(a.cfg)
        return {"ok": True}

    def odie_sign_in(self):
        self._guard()
        return self._app.account.sign_in()

    def odie_sign_out(self):
        self._guard()
        self._app.account.forget("Signed out on this PC")
        return {"ok": True}

    def odie_load(self):
        self._guard()
        acct = self._app.account
        out = {}
        for key, path in (("settings", "/api/settings"), ("tools", "/api/tools"),
                          ("usage", "/api/usage"), ("devices", "/api/devices")):
            status, body = acct.call("GET", path)
            if status != 200:
                return {"ok": False, "error": "Couldn't reach your Morpheus Worker" if status == 0
                        else f"The Worker said {status} for {key}"}
            out[key] = body
        status, body = acct.call("GET", "/api/speed")  # a Worker from before this has none
        return {"ok": True, **out, "speed": body if status == 200 else None}

    def _odie(self, method, path, body=None, done="Saved"):
        status, resp = self._app.account.call(method, path, body)
        if status == 200:
            return {"ok": True, "message": done, "data": resp}
        return {"ok": False, "error": (resp or {}).get("error") or f"The Worker said {status or 'nothing'}"}

    def odie_save_settings(self, values: dict):
        self._guard()
        if values.get("brain") in ("odysseus", "auto") and not self._app.account.data.get("odysseus_token"):
            got = self._app.odysseus_token_for_odie()
            if not got.get("ok") and values["brain"] == "odysseus":  # Auto just skips the local AI without it
                return got
        result = self._odie("PUT", "/api/settings", values)
        if result["ok"]:
            self._app.account.start_bridge()
        return result

    def odie_save_tool(self, tool: dict):
        self._guard()
        return self._odie("PUT", "/api/tools", tool)

    def odie_delete_tool(self, tool_id: str):
        self._guard()
        return self._odie("DELETE", "/api/tools/" + urllib.parse.quote(str(tool_id), safe=""), done="Deleted")

    def odie_remove_device(self, dev_id: str):
        self._guard()
        return self._odie("DELETE", "/api/devices/" + urllib.parse.quote(str(dev_id), safe=""), done="Removed")

    # Family: each invited adult signs in with their own Google account on their own phone
    def family_load(self):
        self._guard()
        return self._odie("GET", "/api/members", done=None)

    def family_save(self, values: dict):
        self._guard()
        return self._odie("PUT", "/api/members", values, done="Saved. They can sign in with Google in the Morph phone app now.")

    def family_remove(self, member_id: str):
        self._guard()
        return self._odie("DELETE", "/api/members/" + urllib.parse.quote(str(member_id), safe=""),
                          done="Removed. Their Morpheus memory here is deleted and they're signed out.")

    # Widgets Morpheus built on request; removing one is like uninstalling an app
    def widgets_load(self):
        self._guard()
        return self._odie("GET", "/api/widgets", done=None)

    def widgets_remove(self, widget_id: str):
        self._guard()
        return self._odie("DELETE", "/api/widgets/" + urllib.parse.quote(str(widget_id), safe=""), done="Removed")

    def odie_memory(self):
        self._guard()
        return self._odie("GET", "/api/memory", done=None)

    def odie_forget(self, mem_id: str):
        self._guard()
        return self._odie("DELETE", "/api/memory/" + urllib.parse.quote(str(mem_id), safe=""), done="Forgotten")

    def odie_sync_memory(self):
        self._guard()
        return self._odie("POST", "/api/memory/sync", done=None)

    def odie_link(self, code: str):
        self._guard()
        return self._odie("POST", "/link/approve", {"code": code, "name": "Morpheus round screen"},
                          done="Linked. Morpheus should say so on its screen.")

    # AI accounts: keys stay on this PC
    def vault_load(self):
        self._guard()
        return {"ok": True, **self._app.account.vault.public()}

    def vault_save_key(self, provider: str, key: str):
        self._guard()
        return self._app.account.vault.set_key(provider, key)

    def vault_remove_key(self, provider: str):
        self._guard()
        return self._app.account.vault.remove_key(provider)

    def vault_save(self, values: dict):
        self._guard()
        return self._app.account.vault.set_options(values or {})

    def vault_test(self, provider: str):
        self._guard()
        return self._app.account.vault.test(provider)

    def vault_pause(self, paused: bool):
        self._guard()
        return self._app.set_paused(paused)

    def odysseus_models(self):
        """The chat models Odysseus offers, for the Local AI card (models on this PC first)."""
        self._guard()
        try:
            return {"ok": True, "models": [list(c) for c in self._app.account.odysseus_models()]}
        except Exception as e:  # noqa: BLE001 - Odysseus off or not linked
            return {"ok": False, "error": f"Couldn't list Odysseus's models ({e})"}

    def odysseus_pick(self, choice: list):
        self._guard()
        acct = self._app.account
        if choice not in [list(c) for c in acct.odysseus_models()]:
            return {"ok": False, "error": "Pick a model from the list"}
        acct.data["odysseus_model"] = list(choice)
        acct.store.save(acct.data)
        acct._ody_session = ""
        return {"ok": True, "message": f"Morpheus will ask {choice[1]} · {choice[2]} first"}

    # The chat
    def _chat(self, fn):
        try:
            return {"ok": True, "data": fn(self._app.chat)}
        except Exception as e:  # noqa: BLE001 - ChatError and OdyError are written for the owner
            if type(e).__name__ not in ("ChatError", "OdyError"):
                self._app.account.log(f"Chat: {type(e).__name__}: {e}")
                return {"ok": False, "error": "Something went wrong in the chat. Try again."}
            return {"ok": False, "error": str(e), "chat": getattr(e, "chat_id", None)}

    def chat_list(self):
        self._guard()
        return self._chat(lambda c: c.chats())

    def chat_search(self, q: str):
        self._guard()
        return self._chat(lambda c: c.search(str(q)[:200]))

    def chat_models(self):
        self._guard()
        return self._chat(lambda c: c.models())

    def chat_open(self, chat_id: str):
        self._guard()
        return self._chat(lambda c: c.open(str(chat_id)))

    def chat_send(self, chat_id, text: str, endpoint_id: str, model: str, tools: bool):
        self._guard()
        return self._chat(lambda c: c.send(chat_id and str(chat_id), str(text), str(endpoint_id), str(model), tools is True,
                                           self._app.studio.ody))

    def chat_answer(self, chat_id: str, approval_id: str, decision: str):
        self._guard()
        return self._chat(lambda c: c.answer(str(chat_id), str(approval_id), str(decision), self._app.studio.ody))

    def chat_stop(self, chat_id: str):
        self._guard()
        return self._chat(lambda c: c.stop(str(chat_id)))

    def chat_rename(self, chat_id: str, name: str):
        self._guard()
        return self._chat(lambda c: c.rename(str(chat_id), str(name)))

    def chat_delete(self, chat_id: str):
        self._guard()
        return self._chat(lambda c: c.delete(str(chat_id)))

    def chat_delete_all(self):
        self._guard()
        return self._chat(lambda c: c.delete_all())

    # Pictures and videos
    def _pictures(self, fn):
        self._guard()
        try:
            return {"ok": True, "data": fn(self._app.pictures)}
        except PictureError as e:
            return {"ok": False, "error": str(e)}
        except OSError as e:
            self._app.account.log(f"Pictures: {type(e).__name__}: {e}")
            return {"ok": False, "error": "Windows wouldn't let Morph use that folder or file."}

    def pictures_load(self):
        return self._pictures(lambda p: p.load())

    def pictures_install(self, kind: str):
        return self._pictures(lambda p: p.install(str(kind)))

    def pictures_make(self, kind: str, prompt: str, shape: str, source=None):
        return self._pictures(lambda p: p.make(str(kind), str(prompt), str(shape), source and str(source)))

    def pictures_stop(self):
        return self._pictures(lambda p: p.stop())

    def pictures_data(self, pic: str):
        return self._pictures(lambda p: p.data(str(pic)))

    def pictures_delete(self, pic: str):
        return self._pictures(lambda p: p.delete(str(pic)))

    def pictures_folder(self):
        folder = self.choose_folder()

        def use(p):
            if folder:
                p.cfg.extra["pictures_dir"] = str(Path(folder) / "Morph pictures")
                config_mod.save(p.cfg)
        return self._pictures(use)

    def pictures_save(self, pic: str):
        def save(p):
            ext = p._file(str(pic)).suffix
            to = self._app.window.create_file_dialog(webview.SAVE_DIALOG, save_filename=f"morpheus-{pic}{ext}")
            if to:
                shutil.copyfile(p._file(str(pic)), to if isinstance(to, str) else to[0])
        return self._pictures(save)

    def open_link(self, url: str):
        self._guard()
        if urllib.parse.urlsplit(str(url)).scheme in ("http", "https", "mailto"):
            webbrowser.open(str(url))

    def preview_guard(self):
        """What the page needs to run a preview. Refused until the browser itself guards every frame."""
        self._guard()
        return self._app.guard_previews()

    def preview_open(self, html: str):
        """Opens a page Morpheus made in the normal browser."""
        self._guard()
        folder = config_mod.app_dir() / "previews"
        folder.mkdir(exist_ok=True)
        page = folder / "page.html"
        page.write_text(str(html), encoding="utf-8")
        webbrowser.open(page.as_uri())

    # Odysseus Studio
    def studio_load(self):
        self._guard()
        return {**self._app.studio.load(), "models": self._app.account.vault.public()["studio"]}

    def studio_setup(self):
        self._guard()
        self._app.studio.set_up()
        return {"ok": True}

    def _studio(self, fn, done=None):
        try:
            r = fn()
        except Exception as e:  # noqa: BLE001 - every reason is written for the owner
            return {"ok": False, "error": str(e)}
        return {"ok": True, "message": (r or {}).get("message", done) if isinstance(r, dict) else done}

    def studio_add(self, url: str):
        self._guard()
        return self._studio(lambda: self._app.studio.installer.read(str(url)), "Read. Check the card below.")

    def studio_copy_memory(self):
        self._guard()
        s = self._app.studio
        return self._studio(lambda: s.memory.copy_from_odysseus(s.ody, s.jobs), "Check the card below.")

    def studio_clear(self):
        self._guard()
        self._app.studio.jobs.clear()
        self._app.studio.error = ""
        return {"ok": True}

    def studio_choice(self, job_id: str, n: int):
        self._guard()
        job = self._app.studio.jobs.get(job_id)
        if not job or type(n) is not int or not 0 <= n < len(job.choices):
            return {"ok": False, "error": "That card has gone."}
        return {"ok": True, "data": job.choices[n]["text"]}

    def studio_decide(self, job_id: str, approve: bool, text: str = None, picked: list = None):
        self._guard()
        jobs = self._app.studio.jobs
        if approve is True and isinstance(text, str):
            jobs.edit(job_id, text[:50_000])
        if approve is True and picked is not None and not jobs.pick(job_id, picked):
            return {"ok": False, "error": "Nothing was installed. Choose at least one, then try again."}
        if not jobs.decide(job_id, approve is True):
            return {"ok": False, "error": "That card was already handled or has expired."}
        return {"ok": True, "message": "Approved" if approve is True else "Declined"}

    def studio_remove(self, project: str):
        self._guard()
        return self._studio(lambda: self._app.studio.installer.remove(project))

    def odie_link_odysseus(self):
        self._guard()
        got = self._app.odysseus_token_for_odie()
        if got.get("ok"):
            self._app.account.start_bridge()
            return {"ok": True, "message": "Odysseus is linked. Morpheus asks it first, free."}
        return got

    def device_flash(self):
        self._guard()
        return self._app.device_job("Flashing Morpheus", lambda port: odie_device.flash(port, self._app.device_log))

    def device_setup(self, ssid: str, password: str):
        self._guard()
        url = self._app.account.url
        return self._app.device_job("Setting up Morpheus's Wi-Fi",
                                    lambda port: odie_device.set_up(port, ssid or "", password or "", url))

    # updates
    def check_updates(self):
        self._guard()
        return self._app.background("Checking GitHub", self._app.updater.check)

    def test_update(self):
        self._guard()
        return self._app.background("Testing the update", self._app.updater.test)

    def apply_update(self, force=False):
        self._guard()
        return self._app.background("Applying the update",
                                    lambda: self._app.updater.apply(force=bool(force)))

    def rollback(self):
        self._guard()
        return self._app.background("Rolling back", self._app.updater.rollback)

    def skip_update(self):
        self._guard()
        self._app.updater.skip()
        return True


class DesktopApp:
    def __init__(self, background: bool):
        self.cfg = config_mod.load()
        self.server = ServerManager(self.cfg)
        self.updater = Updater(self.cfg, self.server)
        self.start_hidden = background
        self.busy = ""
        self.last_error = ""
        self.relay = RelayConnector(self.cfg)
        self.account = OdieAccount(self.cfg)
        self.device_state = {"busy": "", "message": "", "ok": True}
        self.window = None
        self.ody_window = None
        self.home_url = ""
        self.studio = Studio(self)
        self._calls = itertools.count(1)
        self._window_lock = threading.Lock()
        self._previews_guarded = False
        self.chat = Chat(self.account, self.chat_event, self.account.log)
        self.pictures = Pictures(self.cfg, self.chat.busy, self.account.log, self.account.send_picture)
        self.account.card_busy = lambda: (self.pictures.job or {}).get("state") in ("waiting", "working")
        self.tray = None
        self.quitting = False

    # --- background work, one job at a time ---------------------------------
    def background(self, label, fn):
        if self.busy:
            return {"ok": False, "error": f"Still busy: {self.busy}"}

        def run():
            self.busy = label
            try:
                fn()
            except (UpdateError, OSError) as e:
                self.updater._set(message=str(e))
            finally:
                self.busy = ""
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True}

    # --- one window: the command center and Odysseus take turns in it -------------
    def on_home_page(self) -> bool:
        try:
            url = self.window.get_current_url() or ""
        except Exception:  # noqa: BLE001
            return False
        return bool(self.home_url) and url.split("#")[0].split("?")[0] == self.home_url.split("#")[0].split("?")[0]

    def show_odysseus(self, path: str = "/"):
        if not self.server.status()["running"]:
            self.window.evaluate_js("toast('Odysseus isn\\'t running yet. Start it first.')")
            return
        self.window.load_url(self.cfg.base_url + path)
        self.show()

    def show_home(self):
        if self.home_url:
            self.window.load_url(self.home_url)
        self.show()

    def on_loaded(self):
        try:
            url = self.window.get_current_url() or ""
        except Exception:  # noqa: BLE001
            return
        if not self.home_url and not url.startswith(self.cfg.base_url):
            self.home_url = url
        if url.startswith(self.cfg.base_url):
            self.window.evaluate_js(BACK_BAR_JS)

    def chat_event(self, event: dict):
        if self.on_home_page():  # away from it, nothing is lost: the page asks for the whole answer when it's back
            self.window.evaluate_js(f"window.chatEvent && chatEvent({json.dumps(event)})")

    # --- the round device over USB ------------------------------------------------
    def device_log(self, text: str):
        self.device_state["message"] = text
        self.account.log("Device: " + text)

    def device_job(self, label, fn):
        if self.device_state["busy"]:
            return {"ok": False, "error": f"Still busy: {self.device_state['busy']}"}
        port = odie_device.find_port()
        if not port:
            return {"ok": False, "error": "Morpheus isn't plugged in. Use a USB-C data cable (some cables only charge)."}

        def run():
            self.device_state.update(busy=label, ok=True)
            try:
                fn(port)
                if label.startswith("Setting up"):
                    self.device_log("Wi-Fi saved. Morpheus will show a link code; enter it on the Morpheus page.")
            except (OSError, ValueError, SystemExit, Exception) as e:  # noqa: BLE001 - esptool raises many kinds
                self.device_state["ok"] = False
                self.device_log(f"{label} failed: {e}")
            finally:
                self.device_state["busy"] = ""
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True}

    def odysseus_token_for_odie(self) -> dict:
        """Makes an Odysseus token so the brain bridge can chat with Odysseus on this PC."""
        result = self.mint_odysseus_token()
        if not result or result.get("status") in (0, None):
            return {"ok": False, "error": "Start Odysseus first, then try again."}
        if result["status"] in (401, 403):
            self.show_odysseus("/")
            return {"ok": False, "need_login": True,
                    "error": "Sign in to Odysseus as the admin, then come back to Morpheus and save again."}
        if result["status"] != 200 or not (result.get("body") or {}).get("token"):
            return {"ok": False, "error": f"Odysseus couldn't make a token (HTTP {result['status']})."}
        self.account.set_odysseus_token(result["body"]["token"])
        return {"ok": True}

    # --- phone pairing through the relay ---------------------------------------
    def guard_previews(self) -> dict:
        with self._window_lock:
            if not self._previews_guarded:
                try:
                    self._previews_guarded = preview_guard.attach(self.window)
                except Exception as e:  # noqa: BLE001 - without it nothing is previewed
                    self.account.log(f"Preview guard: {type(e).__name__}: {e}")
        return {"ok": self._previews_guarded, "data": preview_guard.GUARD if self._previews_guarded else ""}

    def odysseus_js(self, script: str, wait: float = 20):
        """Run a fetch on Odysseus's own origin, with your sign-in, in a hidden helper window."""
        # Each call gets its own place for the answer, so a late one can't be taken for the next one's.
        slot = f"__odie{next(self._calls)}"
        script = script.replace("window.__odie", "window." + slot)
        with self._window_lock:
            w = self._helper_window()
        if w is None:
            return None
        run = "(function(){" + script + "})(); 1"
        try:
            w.evaluate_js(run)
        except Exception:  # noqa: BLE001 - page still loading
            time.sleep(2)
            w.evaluate_js(run)
        end = time.time() + wait
        while time.time() < end:
            result = w.evaluate_js(f"window.{slot}")
            if result:
                w.evaluate_js(f"delete window.{slot}; 1")
                return result
            time.sleep(0.3)
        return None

    def _helper_window(self):
        if self.ody_window is None:
            if not self.server.status()["running"]:
                return None
            self.ody_window = webview.create_window("Odysseus helper", self.cfg.base_url + "/",
                                                    hidden=True)

            def closed():
                self.ody_window = None
            self.ody_window.events.closed += closed
            time.sleep(3)
        return self.ody_window

    def mint_odysseus_token(self):
        return self.odysseus_js(
            "fetch('/api/companion/pair?format=json',{method:'POST',credentials:'same-origin',"
            "headers:{'Accept':'application/json'}}).then(async r=>{window.__odie={status:r.status,"
            "body:r.ok?await r.json():null}}).catch(()=>{window.__odie={status:0}})")

    def pair_relay_phone(self, name: str):
        import base64
        import io
        import json

        import qrcode

        if not self.cfg.relay_enabled or self.relay.state != "connected":
            return {"ok": False, "error": "Connect to your relay first (the status above should say Connected)."}
        result = self.mint_odysseus_token()
        if not result or result.get("status") in (0, None):
            return {"ok": False, "error": "Couldn't reach Odysseus in its window. Try again in a moment."}
        if result["status"] in (401, 403):
            self.show_odysseus("/")
            return {"ok": False, "need_login": True,
                    "error": "Sign in to Odysseus as the admin, then go back to Phone and press Pair again."}
        if result["status"] != 200 or not result.get("body"):
            return {"ok": False, "error": f"Odysseus couldn't make a pairing token (HTTP {result['status']})."}
        body = result["body"]
        new = self.relay.book.add(name, body.get("token_id", ""))
        self.relay.resync()
        self.relay.log(f"Paired {name}: Odysseus token {body.get('token_id', '?')} made for it")
        payload = self.relay.pairing_payload(new, body["token"])
        img = qrcode.make(json.dumps(payload, separators=(",", ":")), box_size=8, border=3)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return {"ok": True, "name": name,
                "qr": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()}

    def remove_relay_phone(self, dev: str):
        d = self.relay.book.remove(dev)
        self.relay.resync()
        self.relay.log(f"Removed {(d or {}).get('name', 'a phone')}")
        revoked = False
        token_id = (d or {}).get("odysseus_token_id")
        if token_id and not token_id.replace("-", "").isalnum():
            token_id = ""
        if token_id and self.ody_window is not None:
            r = self.odysseus_js(
                f"fetch('/api/tokens/{token_id}',{{method:'DELETE',credentials:'same-origin'}})"
                ".then(r=>{window.__odie={status:r.status}}).catch(()=>{window.__odie={status:0}})", wait=8)
            revoked = bool(r and r.get("status") == 200)
        return {"ok": True, "token_revoked": revoked}

    def set_paused(self, paused: bool) -> dict:
        """Emergency stop: this PC's AIs stop at once, and the Worker stops using its own Claude."""
        acct = self.account
        acct.vault.set_paused(paused)
        if not acct.signed_in:
            return {"ok": True, "message": "Paused on this PC" if paused else "Running again"}
        status, _ = acct.call("PUT", "/api/settings", {"paused": bool(paused)})
        if status != 200:
            return {"ok": False, "error": "This PC stopped, but the Worker didn't get the message. Try again."}
        return {"ok": True, "message": "Morpheus is paused everywhere" if paused else "Morpheus is running again"}

    # --- window and tray --------------------------------------------------------
    def show(self):
        if self.window:
            self.window.show()
            self.window.restore()

    def on_closing(self):
        if self.quitting:
            return True
        self.window.hide()   # keep running in the tray
        return False

    def quit(self, stop_server: bool):
        self.quitting = True
        self.relay.stop()
        self.pictures.stop()
        if stop_server:
            self.server.stop()
        if self.tray:
            self.tray.stop()
        self.window.destroy()

    def start_tray(self):
        try:
            import pystray
            from PIL import Image
        except ImportError:
            return
        image = Image.open(ICON) if ICON.exists() else Image.new("RGB", (64, 64), "#E3B25A")
        menu = pystray.Menu(
            pystray.MenuItem("Open Odysseus", lambda: self.show(), default=True),
            pystray.MenuItem("Chat", lambda: self.show_odysseus("/")),
            pystray.MenuItem("Command center", lambda: self.show_home()),
            pystray.MenuItem("Restart server", lambda: self.background("Restarting Odysseus",
                                                                        self.server.restart)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(lambda _: "Resume Morpheus" if self.account.vault.data.get("paused") else "Emergency stop: pause Morpheus",
                             # its own thread: an emergency stop must not wait behind an update or restart
                             lambda: threading.Thread(target=lambda: self.set_paused(
                                 not self.account.vault.data.get("paused")), daemon=True).start()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit (keep Odysseus running)", lambda: self.quit(False)),
            pystray.MenuItem("Quit and stop Odysseus", lambda: self.quit(True)),
        )
        self.tray = pystray.Icon("odysseus", image, "Morph", menu)
        self.tray.run_detached()

    # --- nightly update test --------------------------------------------------
    def self_update_loop(self):
        """Every 6 hours: is there a newer desktop app? Tell the person, then install it while idle."""
        time.sleep(120)
        while not self.quitting:
            try:
                latest = self_update.latest_build()
                self.app_update = {"build": self_update.BUILD, "latest": latest,
                                   "available": latest > self_update.BUILD}
                if self.app_update["available"] and self_update.can_install():
                    if self.tray:
                        self.tray.notify(f"Odysseus desktop build {latest} is ready. It installs itself "
                                         "in a moment and restarts; Odysseus keeps running.", "Update ready")
                    while self.busy or self.device_state.get("busy"):  # never mid-update or mid-flash
                        time.sleep(60)
                    new = self_update.download(lambda m: self.updater._set(message=m))
                    self_update.swap_after_exit(new)
                    self.quit(False)
                    return
            except (OSError, ValueError) as e:
                self.app_update = {**getattr(self, "app_update", {}), "error": str(e)}
            time.sleep(6 * 3600)

    def nightly_loop(self):
        last_day = None
        while not self.quitting:
            time.sleep(600)
            now = time.localtime()
            if not self.cfg.nightly_test or now.tm_hour != 3 or last_day == now.tm_yday:
                continue
            last_day = now.tm_yday
            try:
                info = self.updater.check()
                if info["behind"] and info["target"] != self.cfg.skipped_commit:
                    passed = self.updater.test(info["target"])
                    if passed and self.cfg.auto_apply_passing:
                        self.updater.apply()
            except (UpdateError, OSError) as e:
                self.updater._set(message=f"Nightly check: {e}")

    # --- single instance ---------------------------------------------------------
    def claim_single_instance(self) -> bool:
        self._sock = socket.socket()
        try:
            self._sock.bind(("127.0.0.1", SINGLE_INSTANCE_PORT))
        except OSError:
            try:
                with socket.create_connection(("127.0.0.1", SINGLE_INSTANCE_PORT), 2) as s:
                    s.sendall(b"show")
            except OSError:
                pass
            return False
        self._sock.listen(1)

        def listen():
            while True:
                conn, _ = self._sock.accept()
                with conn:
                    if conn.recv(16) == b"show":
                        self.show()
        threading.Thread(target=listen, daemon=True).start()
        return True

    def run(self):
        if not self.claim_single_instance():
            return
        api = Api(self)
        self.window = webview.create_window(
            "Morph", str(UI_DIR / "index.html"), js_api=api, width=1280, height=860,
            min_size=(760, 600), hidden=self.start_hidden, background_color="#0B1320")
        self.window.events.closing += self.on_closing
        self.window.events.loaded += self.on_loaded

        def after_start():
            self.start_tray()
            threading.Thread(target=self.nightly_loop, daemon=True).start()
            threading.Thread(target=self.self_update_loop, daemon=True).start()
            self.studio.start()  # before Odysseus, which connects to it while starting
            if self.cfg.start_server_on_launch:
                self.background("Starting Odysseus", self.server.start)
            if self.cfg.relay_enabled:
                self.relay.start()
            self.account.start_bridge()

        os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = BROWSER_ARGS
        storage = str(config_mod.app_dir() / "webview")
        webview.start(after_start, private_mode=False, storage_path=storage)


def main():
    if "--studio-check" in sys.argv:
        from .studio.connector import self_check
        self_check()
        return
    DesktopApp(background="--background" in sys.argv).run()


if __name__ == "__main__":
    main()
