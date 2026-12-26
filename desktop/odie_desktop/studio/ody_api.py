"""Calls Odysseus's own web routes as the owner, through the desktop app's hidden Odysseus window."""
from __future__ import annotations

import json
from typing import Any, Callable


class OdyError(Exception):
    """Shown to the owner."""


class OdyApi:
    def __init__(self, js: Callable[[str, float], Any]):
        self._js = js

    def call(self, method: str, path: str, body=None, form: dict | None = None, wait: float = 60, missing_ok: bool = False):
        opts = {"method": method, "credentials": "same-origin", "headers": {"Accept": "application/json"}}
        payload = "null"
        if form is not None:
            payload = f"new URLSearchParams({json.dumps(form)})"
        elif body is not None:
            opts["headers"]["Content-Type"] = "application/json"
            payload = f"JSON.stringify({json.dumps(body)})"
        script = (f"var o={json.dumps(opts)};var b={payload};if(b!==null)o.body=b;"
                  f"fetch({json.dumps(path)},o).then(async r=>{{var t=await r.text();var j=null;try{{j=JSON.parse(t)}}catch(e){{}}"
                  "window.__odie={status:r.status,body:j}}).catch(()=>{window.__odie={status:0}})")
        return self._result(script, wait, missing_ok)

    def start_stream(self, path: str, form: dict) -> None:
        """Starts an answer as the signed-in owner. Odysseus keeps writing it after this lets go; someone else reads it."""
        self._result(f"fetch({json.dumps(path)},{{method:'POST',credentials:'same-origin',body:new URLSearchParams({json.dumps(form)})}})"
                     ".then(async r=>{var j=null;if(!r.ok){try{j=await r.json()}catch(e){}}else if(r.body)r.body.cancel();"
                     "window.__odie={status:r.status,body:j}}).catch(()=>{window.__odie={status:0}})", 60, False)

    def _result(self, script: str, wait: float, missing_ok: bool):
        r = self._js(script, wait)
        status = (r or {}).get("status") or 0
        if r is None:
            e = OdyError("Odysseus isn't answering. Start it, then try again.")
            e.slow = True  # it may still have got the request
            raise e
        if status == 0:
            raise OdyError("Odysseus isn't answering. Start it, then try again.")
        if status in (401, 403):
            raise OdyError("Sign in to Odysseus as the admin, then try again.")
        if status == 404 and missing_ok:
            return None
        if not 200 <= status < 300:
            detail = (r.get("body") or {}).get("detail") if isinstance(r.get("body"), dict) else ""
            raise OdyError(f"Odysseus refused: {detail or f'error {status}'}")
        return r.get("body")
