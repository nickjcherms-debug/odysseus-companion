"""Odysseus desktop app: a window and tray icon in place of the PowerShell launcher."""
from __future__ import annotations

import os
import socket
import sys
import threading
import time
from dataclasses import asdict
from pathlib import Path

import webview

from . import config as config_mod
from . import system
from .server import ServerManager
from .updater import UpdateError, Updater

SINGLE_INSTANCE_PORT = 47613
UI_DIR = (Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "ui"
          if getattr(sys, "frozen", False) else Path(__file__).parent / "ui")
ICON = UI_DIR / "icon.png"


class Api:
    """Methods the window's JavaScript can call (window.pywebview.api.*)."""

    def __init__(self, app: "DesktopApp"):
        self._app = app

    # server
    def status(self):
        a = self._app
        return {"server": a.server.status(), "version": a.updater.current(),
                "updates": a.updater.state, "settings": asdict(a.cfg),
                "autostart": system.autostart_enabled(), "busy": a.busy}

    def start(self):
        return self._app.background("Starting Odysseus", self._app.server.start)

    def stop(self):
        return self._app.background("Stopping Odysseus", self._app.server.stop)

    def restart(self):
        return self._app.background("Restarting Odysseus", self._app.server.restart)

    def open_chat(self):
        self._app.open_web("Odysseus", "/")

    def open_pairing(self):
        self._app.open_web("Pair your phone", "/api/companion/pair")

    def open_log(self, which="server"):
        logs = config_mod.log_dir()
        name = {"server": "odysseus-server.log", "updates": "updates.log",
                "test": "update-test-server.log"}.get(which, "odysseus-server.log")
        path = logs / name
        if not path.exists():
            path.write_text("", encoding="utf-8")
        os.startfile(str(path))  # noqa: S606 - opens in the user's text editor

    def choose_folder(self):
        result = self._app.window.create_file_dialog(webview.FOLDER_DIALOG)
        return result[0] if result else None

    # settings
    def save_settings(self, values: dict):
        cfg = self._app.cfg
        restart_needed = False
        for key in ("odysseus_dir", "port", "start_server_on_launch", "phone_access",
                    "tailscale_ip", "test_port", "staging_dir", "nightly_test",
                    "auto_apply_passing"):
            if key in values and getattr(cfg, key) != values[key]:
                if key in ("odysseus_dir", "port", "phone_access", "tailscale_ip"):
                    restart_needed = True
                setattr(cfg, key, values[key])
        if "autostart_at_signin" in values:
            cfg.autostart_at_signin = bool(values["autostart_at_signin"])
            system.set_autostart(cfg.autostart_at_signin)
        config_mod.save(cfg)
        return {"restart_needed": restart_needed}

    def detect_tailscale(self):
        return system.tailscale_ip()

    def add_firewall_rule(self):
        return system.add_firewall_rule(self._app.cfg.port)

    # updates
    def check_updates(self):
        return self._app.background("Checking GitHub", self._app.updater.check)

    def test_update(self):
        return self._app.background("Testing the update", self._app.updater.test)

    def apply_update(self, force=False):
        return self._app.background("Applying the update",
                                    lambda: self._app.updater.apply(force=bool(force)))

    def rollback(self):
        return self._app.background("Rolling back", self._app.updater.rollback)

    def skip_update(self):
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
        self.window = None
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

    def open_web(self, title, path):
        if not self.server.status()["running"]:
            self.window.evaluate_js("toast('Odysseus isn\\'t running yet. Start it first.')")
            return
        webview.create_window(title, self.cfg.base_url + path, width=1200, height=820,
                              min_size=(480, 600))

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
            pystray.MenuItem("Chat", lambda: self.open_web("Odysseus", "/")),
            pystray.MenuItem("Restart server", lambda: self.background("Restarting Odysseus",
                                                                        self.server.restart)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit (keep Odysseus running)", lambda: self.quit(False)),
            pystray.MenuItem("Quit and stop Odysseus", lambda: self.quit(True)),
        )
        self.tray = pystray.Icon("odysseus", image, "Odysseus", menu)
        self.tray.run_detached()

    # --- nightly update test --------------------------------------------------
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
            "Odysseus", str(UI_DIR / "index.html"), js_api=api, width=1280, height=860,
            min_size=(760, 600), hidden=self.start_hidden, background_color="#0B1320")
        self.window.events.closing += self.on_closing

        def after_start():
            self.start_tray()
            threading.Thread(target=self.nightly_loop, daemon=True).start()
            if self.cfg.start_server_on_launch:
                self.background("Starting Odysseus", self.server.start)

        storage = str(config_mod.app_dir() / "webview")
        webview.start(after_start, private_mode=False, storage_path=storage)


def main():
    DesktopApp(background="--background" in sys.argv).run()


if __name__ == "__main__":
    main()
