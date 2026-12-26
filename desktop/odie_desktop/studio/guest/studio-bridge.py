"""Lets Odysseus start Studio's connector as a local program, the only kind whose tools it offers to a model.
Passes each line it gets to the desktop app on this PC and prints the answer. Run by Odysseus's own Python."""
import json
import os
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

URL = os.environ["ODIE_STUDIO_URL"]
printing = Lock()
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # this PC only, never through a proxy


def answer(line: bytes) -> None:
    request = json.loads(line)
    try:
        with opener.open(urllib.request.Request(URL, line, {
                "Content-Type": "application/json", "Accept": "application/json, text/event-stream"}), timeout=300) as r:
            out = r.read().strip()
    except OSError:
        out = b"" if "id" not in request else json.dumps({"jsonrpc": "2.0", "id": request["id"], "error": {
            "code": -32000, "message": "Studio isn't running. Open the Odysseus desktop app."}}).encode()
    if out:
        with printing:
            sys.stdout.buffer.write(out + b"\n")
            sys.stdout.buffer.flush()


with ThreadPoolExecutor(8) as pool:
    first = True
    for line in sys.stdin.buffer:
        if not line.strip():
            continue
        if first:  # nothing may overtake the greeting
            answer(line)
            first = False
        else:
            pool.submit(answer, line)
