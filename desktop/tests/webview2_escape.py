"""Windows only, run by the build: the app's real window engine, the real guard, and pages that try to get out.
    python tests/webview2_escape.py"""
import json
import os
import socket
import sys
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import webview  # noqa: E402

from odie_desktop import preview_guard  # noqa: E402
from odie_desktop.app import BROWSER_ARGS, UI_DIR  # noqa: E402
from test_ui import FRAMES, RTC  # noqa: E402

hits, kept, result = [], [], ["it never finished"]
udp, tcp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM), socket.socket()
for s in (udp, tcp):
    s.bind(("0.0.0.0", 0))
tcp.listen(50)
threading.Thread(target=lambda: [hits.append("udp") for _ in iter(lambda: udp.recvfrom(999), None)], daemon=True).start()
threading.Thread(target=lambda: [(kept.append(c), hits.append("tcp")) for c in iter(tcp.accept, None)], daemon=True).start()


class Api:
    """The page's controls, answering just enough for it to load."""

    called = []

    def boom(self, *a):
        Api.called.append(a)

    def preview_guard(self):
        return {"ok": True, "data": preview_guard.GUARD}


def aimed(html):
    return (html.replace("RTC)", RTC + ")").replace("`RTC`", "`" + RTC + "`")
            .replace("@U", str(udp.getsockname()[1])).replace("@T", str(tcp.getsockname()[1])))


def check(w):
    try:
        w.events.loaded.wait(60)
        time.sleep(3)
        print("engine:", w.evaluate_js("navigator.userAgent"))
        w.evaluate_js("(" + aimed("(RTC)(window)") + "); 1")
        time.sleep(4)
        assert "tcp" in hits, f"the trap doesn't work: {hits}"
        w.evaluate_js("kept.close(); 1")
        time.sleep(1)
        assert preview_guard.attach(w), "the guard couldn't be attached"
        w.evaluate_js(f"pv.guard = {json.dumps(preview_guard.GUARD)}; window.heard = []; "
                      "addEventListener('message', (e) => heard.push(String(e.data))); 1")
        say = "<script>parent.postMessage('ran ' + typeof RTCPeerConnection + ' ' + typeof window.pywebview + ' ' + typeof (window.chrome||{}).webview + ' ' + origin, '*')</script>"
        w.evaluate_js(f"document.body.append(pvFrame({json.dumps(say)})); 1")
        time.sleep(3)
        heard = w.evaluate_js("JSON.stringify(heard)")
        print("a preview sees:", heard)
        assert "ran undefined" in heard, "the preview didn't run, or still has WebRTC"
        hits.clear()
        for name, html in FRAMES.items():
            for _ in range(3):
                w.evaluate_js(f"document.body.append(pvFrame({json.dumps(aimed(html))})); 1")
                time.sleep(1.5)
            assert hits == [], f"{name} got out: {hits}"
            print("blocked:", name)
        # What a preview could say to the app's own controls, if it can reach them at all.
        call = "chrome.webview.postMessage(['boom','[]','x'])"
        w.evaluate_js(call + "; 1")
        time.sleep(1)
        assert Api.called, "the app's own page can't call its controls, so this proves nothing"
        Api.called.clear()
        w.evaluate_js("document.body.append(pvFrame(" + json.dumps(
            "<script>try{" + call + "}catch(e){}"
            "try{parent.pywebview.api.boom()}catch(e){}</script>") + ")); 1")
        time.sleep(3)
        assert not Api.called, "a preview called one of the app's controls"
        print("blocked: the app's controls")
        w.evaluate_js("document.body.append(pvFrame('<script>while(true){}</script>')); 1")
        time.sleep(2)
        t = time.time()
        assert w.evaluate_js("1 + 1") == 2 and time.time() - t < 5, "an endless loop froze the page"
        print("an endless loop leaves the page usable")
        result[0] = ""
    except Exception:  # noqa: BLE001 - printed and turned into the exit code
        result[0] = traceback.format_exc()
    finally:
        w.destroy()


os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = BROWSER_ARGS
window = webview.create_window("Escape test", str(UI_DIR / "index.html"), js_api=Api())
webview.start(check, window)
print(result[0] or "Nothing got out.")
sys.stdout.flush()
os._exit(1 if result[0] else 0)
