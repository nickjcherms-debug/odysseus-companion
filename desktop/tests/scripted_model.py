"""A stand-in model that calls the tools a test planned, and keeps what Odysseus sent it."""
import json
import time
from http.server import BaseHTTPRequestHandler


class Model(BaseHTTPRequestHandler):
    """Writes a page slowly; asked to use tools, it calls the ones in `plan` one after another."""
    plan, seen = [], []

    def log_message(self, *a):
        pass

    def do_GET(self):
        self._json({"object": "list", "data": [{"id": "script-1", "object": "model"}]})

    def _json(self, o):
        b = json.dumps(o).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        r = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Model.seen.append(r)
        if not r.get("stream"):
            return self._json({"id": "x", "object": "chat.completion", "choices": [
                {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        names = [t["function"]["name"] for t in r.get("tools") or []]
        last = max((i for i, m in enumerate(r["messages"]) if m["role"] == "user"), default=0)
        done = sum(m["role"] == "tool" for m in r["messages"][last:])
        want = Model.plan[done] if done < len(Model.plan) else None
        name = next((n for n in names if want and n.endswith(want[0])), None)
        if name:
            self._chunk({"tool_calls": [{"index": 0, "id": f"call_{done}", "type": "function",
                                         "function": {"name": name, "arguments": json.dumps(want[1])}}]}, "tool_calls")
        else:
            slow = "slowly" in json.dumps(r["messages"][last:])
            for w in ["Here ", "is ", "the ", "page."] * (30 if slow else 1):
                self._chunk({"content": w})
                time.sleep(0.1 if slow else 0.02)
            self._chunk({}, "stop")
        self.wfile.write(b"data: [DONE]\n\n")

    def _chunk(self, delta, end=None):
        self.wfile.write(("data: " + json.dumps({"id": "x", "object": "chat.completion.chunk", "choices": [
            {"index": 0, "delta": delta, "finish_reason": end}]}) + "\n\n").encode())
        self.wfile.flush()
