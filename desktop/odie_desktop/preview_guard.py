"""Keeps pages a model wrote off the network. The page policy covers everything except WebRTC, which has no working
switch: a browser flag stops only its UDP half. So WebRTC is removed from the preview and from every frame inside it."""
from __future__ import annotations

import time

# "null" is the origin of a sandboxed frame, so Odysseus and the app's own page are left alone.
GUARD = ("if(self.origin==='null')for(const k of ['RTCPeerConnection','webkitRTCPeerConnection'])"
         "Object.defineProperty(self,k,{value:undefined,configurable:false,writable:false});")


def attach(window) -> bool:
    """Asks WebView2 to run the guard first in every new frame. False if it couldn't, and then nothing may be previewed."""
    from System import Action  # pythonnet, which pywebview brings

    task = []
    form = window.native
    form.Invoke(Action(lambda: task.append(form.webview.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync(GUARD))))
    end = time.time() + 10
    while time.time() < end:
        if task and task[0].IsCompleted:
            return not task[0].IsFaulted
        time.sleep(0.05)
    return False
