"""Calls into the hidden Odysseus window: a late answer must never be taken for another call's."""
import itertools
import re
import sys
import threading
import types

sys.modules.setdefault("webview", types.ModuleType("webview"))
from odie_desktop.app import DesktopApp  # noqa: E402


def test_a_late_answer_stays_with_its_own_call():
    done, slots = {}, []

    class Window:
        def evaluate_js(self, js):
            if js.startswith("(function"):
                slots.append(re.search(r"window\.(__odie\d+)=", js).group(1))
            elif js.startswith("window."):
                return done.get(js.split(".")[1])
    app = types.SimpleNamespace(_calls=itertools.count(1), _window_lock=threading.Lock(), _helper_window=Window)
    assert DesktopApp.odysseus_js(app, "window.__odie={status:200}", 0.1) is None
    done[slots[0]] = {"status": 200, "body": "late"}
    assert DesktopApp.odysseus_js(app, "window.__odie={status:200}", 0.1) is None
