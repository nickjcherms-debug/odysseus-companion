"""The command center and Odysseus share one window; only the app's own page
may call the desktop app's controls."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
webview = pytest.importorskip("webview")


class FakeWindow:
    def __init__(self):
        self.url = "http://127.0.0.1:51234/index.html"
        self.js = []

    def get_current_url(self):
        return self.url

    def load_url(self, url):
        self.url = url

    def evaluate_js(self, code):
        self.js.append(code)

    def show(self):
        pass

    def restore(self):
        pass


def test_guard_and_switching(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    from odie_desktop import app as appmod
    a = appmod.DesktopApp(background=True)
    a.window = FakeWindow()
    a.on_loaded()                      # first load records the app's own page
    assert a.home_url.endswith("/index.html")
    api = appmod.Api(a)
    monkeypatch.setattr(a.server, "status", lambda: {"running": True})
    assert api.skip_update() is True   # allowed on the app's own page

    api.open_chat()                    # switches the same window to Odysseus
    assert a.window.url == a.cfg.base_url + "/"
    a.on_loaded()
    assert any("odie-desktop-back" in j for j in a.window.js)   # back bar added
    with pytest.raises(PermissionError):
        api.rollback()                 # Odysseus's page can't use app controls
    with pytest.raises(PermissionError):
        api.save_relay("https://x", "k", True)
    assert api.show_home() is True     # but it can go back
    assert a.window.url == a.home_url
    assert a.home_url.endswith("/index.html")
