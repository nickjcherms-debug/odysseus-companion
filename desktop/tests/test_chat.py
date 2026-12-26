"""The chat engine against a stand-in Odysseus that can drop connections and replay answers like the real one."""
import json
import threading
import time
import types
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from odie_desktop.account import OdieAccount
from odie_desktop.chat import Chat, ChatError

TOKEN = "ody_secret_token"
PAGE = [{"delta": "Here "}, {"delta": "is a "}, {"delta": "page"}]


class Fake:
    def __init__(self):
        self.script, self.drop_after, self.running, self.forms, self.replays, self.code = list(PAGE), None, False, [], 0, None
        self.hold, self.history, self.deaf, self.slow = None, [], False, 0
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, obj, code=200):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def _stream(self, drop):
                self.send_response(200)
                self.send_header("X-Odysseus-Run-Id", "run-1")
                self.end_headers()
                for i, e in enumerate(fake.script):
                    if drop is not None and i == drop:
                        return
                    self.wfile.write(f": beat\n\ndata: {json.dumps(e)}\n\n".encode())
                    self.wfile.flush()
                if fake.hold:
                    fake.hold.wait(10)
                fake.running = False
                self.wfile.write(b"data: [DONE]\n\n")

            def do_GET(self):
                if self.headers.get("Authorization") != "Bearer " + TOKEN or fake.code:
                    return self._json({"detail": "no"}, fake.code or 401)
                if "/stream_status/" in self.path:
                    return self._json({"status": "streaming" if fake.running else "idle"})
                if "/resume/" in self.path:
                    if not fake.running:
                        return self._json({"detail": "none"}, 404)
                    fake.replays += 1
                    return self._stream(None)
                if "/history/" in self.path:
                    return self._json({"name": "A chat", "history": fake.history})
                if self.path == "/api/sessions":
                    return self._json([{"id": "old", "name": "Old", "last_message_at": "1"}, {"id": "new", "name": "New", "last_message_at": "2"},
                                       {"id": "gone", "name": "x", "archived": True}, {"id": "empty", "name": "x", "message_count": 0}])
                if self.path == "/api/companion/models":
                    return self._json({"endpoints": [
                        {"endpoint_id": "c", "name": "Copilot", "endpoint_url": "https://api.x.com", "models": ["big"]},
                        {"endpoint_id": "o", "name": "Ollama", "endpoint_url": "http://127.0.0.1:11434", "models": ["small"]}]})
                self._json([])

            def do_POST(self):
                form = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()))
                fake.forms.append((self.path, form))
                if self.headers.get("Authorization") != "Bearer " + TOKEN or fake.code:
                    return self._json({"detail": "no"}, fake.code or 401)
                if "/chat/stop/" in self.path:
                    right = self.headers.get("X-Odysseus-Run-Id") == "run-1" and not fake.deaf
                    if right:
                        fake.running = False
                        fake.hold.set()
                    return self._json({"stopped": right})
                if self.path == "/api/chat_stream":
                    if fake.slow:
                        fake.running = True
                        return time.sleep(fake.slow)
                    fake.running = True
                    return self._stream(fake.drop_after)
                self._json({"id": "made"})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.as_owner = []

    def start_stream(self, path, form):
        """The owner's signed-in window: starts the answer and lets go."""
        self.as_owner.append((path, form))
        self.running = True


@pytest.fixture
def ody():
    f = Fake()
    yield f
    f.server.shutdown()


@pytest.fixture
def events():
    return []


@pytest.fixture
def chat(ody, events):
    account = types.SimpleNamespace(data={"odysseus_token": TOKEN}, cfg=types.SimpleNamespace(base_url=ody.url),
                                    LOCAL_HINTS=OdieAccount.LOCAL_HINTS)
    c = Chat(account, events.append, log=lambda m: events.append({"kind": "log", "text": m, "seq": 0}))
    return c


def finish(events, seconds=8):
    end = time.time() + seconds
    while time.time() < end:
        if any(e["kind"] == "done" for e in events):
            return [e for e in events if e["kind"] == "done"][-1]
        time.sleep(0.01)
    raise AssertionError(events)


def text(events):
    out = ""
    for e in events:
        out = "" if e["kind"] == "reset" else e["text"] if e["kind"] == "replace" else out + e["text"] if e["kind"] == "text" else out
    return out


def test_text_is_whole_and_in_order(chat, events, ody):
    assert chat.send("c1", " hi ", "e1", "m", False, ody) == {"id": "c1"}
    assert finish(events)["error"] == ""
    assert text(events) == "Here is a page"
    seqs = [e["seq"] for e in events]
    assert seqs == sorted(set(seqs))
    form = ody.forms[0][1]
    assert (form["message"], form["mode"], form["allow_bash"]) == ("hi", "chat", "false")


def test_a_new_chat_is_made_and_named(chat, events, ody):
    assert chat.send(None, "Make a\npage " + "x" * 90, "e1", "m", True, ody) == {"id": "made"}
    finish(events)
    assert ody.forms[0][1]["name"].startswith("Make a page x") and len(ody.forms[0][1]["name"]) == 60
    assert len(ody.forms) == 1  # tools go through the owner's window, never the token
    path, form = ody.as_owner[0]
    assert path == "/api/chat_stream" and (form["mode"], form["allow_bash"], form["session"]) == ("agent", "false", "made")
    assert form["message"] == "Make a\npage " + "x" * 90 and text(events) == "Here is a page"


def test_stop_names_the_answer_and_says_if_it_failed(chat, events, ody):
    ody.hold = threading.Event()
    chat.send("c1", "hi", "e", "m", False, ody)
    assert chat.busy()
    ody.deaf = True
    with pytest.raises(ChatError, match="didn't stop"):
        chat.stop("c1")
    ody.deaf = False
    chat.stop("c1")
    finish(events)
    assert not ody.running and not chat.busy()
    chat.stop("c1")  # already over: nothing to say


def test_a_restart_mid_answer_says_so(chat, events, ody):
    ody.history = [{"role": "user", "content": "hi"}]
    ody.drop_after = 2
    chat._running = lambda c: False  # Odysseus came back knowing nothing about it
    chat._open_real = chat._open
    chat._open = lambda m, p, *a, **k: (_ for _ in ()).throw(ChatError("gone")) if "/resume/" in p else chat._open_real(m, p, *a, **k)
    chat.send("c1", "hi", "e", "m", False, ody)
    assert "partway" in finish(events)["error"] and text(events) == "Here is a "


def test_a_slow_start_is_not_a_failure(chat, events, ody, monkeypatch):
    monkeypatch.setattr("odie_desktop.chat.QUIET", 0.5)
    ody.slow = 1
    chat.send("c1", "hi", "e", "m", False, ody)
    ody.slow = 0
    assert finish(events)["error"] == "" and text(events) == "Here is a page"


def test_an_answer_that_died_before_it_could_be_joined_says_so(chat, events, ody):
    ody.history = [{"role": "user", "content": "hi"}]
    ody.start_stream = lambda path, form: None
    chat.send("c1", "hi", "e", "m", True, ody)
    assert "without answering" in finish(events)["error"]
    ody.history.append({"role": "assistant", "content": "Quick."})
    events.clear()
    chat.send("c1", "hi", "e", "m", True, ody)
    assert finish(events)["error"] == ""


def test_steps_asks_and_unknown_events(chat, events, ody):
    ask = {"kind": "tool_approval", "approval_id": "a1", "question": "Allow?", "options": []}
    ody.script = [{"type": "brand_new_thing"}, {"type": "tool_start", "tool": "read_file", "command": "a.js", "call_id": "1"},
                  {"type": "tool_output", "tool": "read_file", "output": "x" * 9000, "exit_code": 0, "call_id": "1"},
                  {"type": "tool_start", "tool": "bash", "command": "rm", "call_id": "2"},
                  {"type": "tool_output", "tool": "bash", "output": "bad", "exit_code": 1, "call_id": "2"},
                  {"delta": "draft"}, {"type": "final_response", "content": "Final."}, {"type": "ask_user", "data": ask}]
    chat.send("c1", "hi", "e", "m", True, ody)
    finish(events)
    steps = [e["step"] for e in events if e["kind"] == "step"]
    assert [(s["name"], s["state"]) for s in steps] == [("read_file", "running"), ("read_file", "done"), ("bash", "running"), ("bash", "failed")]
    assert steps[1]["summary"] == "a.js" and len(steps[1]["output"]) == 4000
    assert text(events) == "Final." and next(e["ask"] for e in events if e["kind"] == "ask") == ask


def test_a_dropped_connection_rejoins_without_repeating(chat, events, ody):
    ody.drop_after = 2
    chat.send("c1", "hi", "e", "m", False, ody)
    finish(events)
    assert text(events) == "Here is a page" and ody.replays == 1


def test_reopening_mid_answer_gives_everything_so_far(chat, events, ody):
    ody.hold = threading.Event()
    ody.history = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "Here is"}]
    chat.send("c1", "hi", "e", "m", False, ody)
    time.sleep(0.3)
    got = chat.open("c1")
    assert [m["role"] for m in got["messages"]] == ["user"]
    late = [e for e in events if e["seq"] > got["live"]["seq"]]
    ody.hold.set()
    finish(events)
    late = [e for e in events if e["seq"] > got["live"]["seq"]]
    assert got["live"]["text"] + text(late) == "Here is a page"
    assert chat.open("c1")["live"] is None


def test_an_answer_running_before_the_app_opened_is_joined(chat, events, ody):
    ody.running, ody.hold = True, threading.Event()
    assert chat.open("c1")["live"] is not None
    ody.hold.set()
    finish(events)
    assert text(events) == "Here is a page"


def test_one_answer_at_a_time_in_a_chat(chat, events, ody):
    ody.hold = threading.Event()
    chat.send("c1", "hi", "e", "m", False, ody)
    with pytest.raises(ChatError, match="still answering"):
        chat.send("c1", "again", "e", "m", False, ody)
    ody.hold.set()
    finish(events)


def test_problems_say_what_to_do_and_leave_the_chat_usable(chat, events, ody):
    ody.code = 401
    with pytest.raises(ChatError, match="Link Odysseus"):
        chat.send("c1", "hi", "e", "m", False, ody)
    ody.code = None
    chat.send("c1", "hi", "e", "m", False, ody)
    finish(events)
    chat.account.cfg.base_url = "http://127.0.0.1:9"
    with pytest.raises(ChatError, match="isn't running"):
        chat.send("c2", "hi", "e", "m", False, ody)
    with pytest.raises(ChatError, match="Pick a model"):
        chat.send("c2", "hi", "", "", False, ody)


def test_a_model_error_is_passed_on(chat, events, ody):
    ody.script = [{"error": "The model ran out of memory", "status": 502}]
    chat.send("c1", "hi", "e", "m", False, ody)
    assert finish(events)["error"] == "The model ran out of memory"


def test_the_token_stays_here(chat, events, ody):
    ody.drop_after = 1
    chat.send("c1", "hi", "e", "m", False, ody)
    finish(events)
    ody.code = 500
    with pytest.raises(ChatError) as e:
        chat.open("c1")
    assert TOKEN not in json.dumps(events) + str(e.value) + json.dumps([])


def test_lists(chat):
    assert [c["id"] for c in chat.chats()] == ["new", "old"]
    assert [(m["model"], m["local"]) for m in chat.models()] == [("small", True), ("big", False)]


def test_history_shows_steps_and_only_open_questions(chat, ody):
    open_, closed = {"approval_id": "1", "question": "?"}, {"approval_id": "2", "question": "?", "resolved": True}
    ody.history = [{"role": "system", "content": "x"}, {"role": "user", "content": [{"type": "text", "text": "hi"}, {"type": "image_url"}]},
                   {"role": "assistant", "content": "a", "metadata": {"_db_id": "9", "tool_events": [{"tool": "t", "command": "c", "output": "o", "ask_user": closed}]}},
                   {"role": "assistant", "content": "", "metadata": {"tool_events": [{"tool": "t", "ask_user": open_}]}}]
    m = chat.open("c1")["messages"]
    assert [x["text"] for x in m] == ["hi", "a", ""] and m[1]["ask"] is None and m[2]["ask"] == open_ and m[1]["id"] == "9"
