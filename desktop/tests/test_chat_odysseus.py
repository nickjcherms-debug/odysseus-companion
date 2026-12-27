"""The chat against a real Odysseus with a scripted model. Same needs as test_studio_odysseus.py."""
import json
import threading
import time
import types
from http.server import ThreadingHTTPServer

import pytest

from odie_desktop.account import OdieAccount
from odie_desktop.chat import Chat, ChatError
from scripted_model import Model
from test_chat import finish, text
from test_studio_odysseus import pytestmark, world  # noqa: F401


@pytest.fixture(scope="module")
def ready(world):  # noqa: F811
    m = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=m.serve_forever, daemon=True).start()
    ep = world.ody.call("POST", "/api/model-endpoints", form={
        "name": "Ollama", "base_url": f"http://127.0.0.1:{m.server_port}/v1", "api_key": "x"})
    token = world.ody.call("POST", "/api/companion/pair?format=json")["token"]
    events = []
    account = types.SimpleNamespace(data={"odysseus_token": token}, LOCAL_HINTS=OdieAccount.LOCAL_HINTS,
                                    cfg=types.SimpleNamespace(base_url=f"http://127.0.0.1:{world.app.server.port}"))
    yield types.SimpleNamespace(chat=Chat(account, events.append), events=events, ep=ep["id"], world=world)
    m.shutdown()


@pytest.fixture(autouse=True)
def fresh(ready):
    ready.events.clear()
    Model.plan, Model.seen = [], []


def test_a_whole_conversation(ready):
    c = ready.chat
    assert [(m["model"], m["local"]) for m in c.models()] == [("script-1", True)]
    cid = c.send(None, "Make a page about bread", ready.ep, "script-1", False, ready.world.ody)["id"]
    assert finish(ready.events, 30)["error"] == ""
    assert text(ready.events) == "Here is the page."
    got = c.open(cid)
    assert [(m["role"], m["text"]) for m in got["messages"]] == [("user", "Make a page about bread"), ("assistant", "Here is the page.")]
    assert got["live"] is None and got["name"] == "Make a page about bread"
    c.rename(cid, "Bread")
    assert [x["name"] for x in c.chats() if x["id"] == cid] == ["Bread"]
    assert any(x["id"] == cid for x in c.search("bread"))
    c.delete(cid)
    assert cid not in [x["id"] for x in c.chats()]
    with pytest.raises(ChatError):
        c.open(cid)


def test_switch_away_come_back_and_stop(ready):
    c = ready.chat
    cid = c.send(None, "answer slowly", ready.ep, "script-1", False, ready.world.ody)["id"]
    time.sleep(1.5)
    live = c.open(cid)["live"]
    assert live["text"].startswith("Here is the page.")
    other = Chat(c.account, [].append)  # the app was closed and opened again
    time.sleep(0.3)
    assert other.open(cid)["live"] is not None
    t = time.time()
    c.stop(cid)
    finish(ready.events, 30)
    assert time.time() - t < 4 and not c._running(cid)  # the whole answer takes 12 seconds
    said = [m["text"] for m in c.open(cid)["messages"] if m["role"] == "assistant"]
    assert len(said) <= 1 and all(s.startswith("Here is the page.") for s in said)


def test_a_named_studio_tool_runs_from_the_chat(ready):
    ready.world.installer._change(add={"project": "demo", "kind": "wrap", "name": "demo", "source": "x", "sha": "0" * 40,
                                       "ody_id": "none", "folder": True})
    Model.plan = [("list_studio_projects", {}), ("studio_run", {"project": "demo", "command": "echo ran >> log; cat log"})]
    name = next(t["name"] for t in ready.world.named_tools() if t["label"] == "Run a Studio project")
    cid = ready.chat.send(None, f"Use {name} to run the demo project", ready.ep, "script-1", True, ready.world.ody)["id"]
    assert finish(ready.events, 60)["error"] == ""
    last = ready.chat.open(cid)["messages"][-1]
    assert [s["name"].rsplit("__")[-1] for s in last["steps"]] == ["list_studio_projects", "studio_run"]
    assert "ran" in last["steps"][1]["output"] and ready.world.run("demo", "cat log", False)["output"] == "ran\n"


def documents(ready):
    return [d.get("title") for d in ready.world.ody.call("GET", "/api/documents/library")["documents"]]


def ask_for_a_document(ready):
    Model.plan = [("create_document", {"title": "Bread notes", "content": "Flour and water", "language": "markdown"})]
    cid = ready.chat.send(None, "Bread, flour and water", ready.ep, "script-1", True, ready.world.ody)["id"]
    finish(ready.events, 60)
    return cid, ready.chat.open(cid)["messages"][-1]


def test_odysseus_asks_and_only_the_owners_click_counts(ready):
    cid, last = ask_for_a_document(ready)
    ask = last["ask"]
    assert ask and ask["kind"] == "tool_approval", last
    assert documents(ready) == []
    with pytest.raises(ChatError):
        ready.chat.answer(cid, ask["approval_id"], "make_it_so", ready.world.ody)
    ready.events.clear()
    yes = next(o["value"] for o in ask["options"] if o["value"].startswith("approve"))
    ready.chat.answer(cid, ask["approval_id"], yes, ready.world.ody)
    with pytest.raises(ChatError, match="already answered"):
        ready.chat.answer(cid, ask["approval_id"], yes, ready.world.ody)
    finish(ready.events, 60)
    assert documents(ready) == ["Bread notes"] and ready.chat.open(cid)["messages"][-1]["ask"] is None


def test_deny_does_nothing(ready):
    before = documents(ready)
    cid, last = ask_for_a_document(ready)
    ready.events.clear()
    ready.chat.answer(cid, last["ask"]["approval_id"], "deny", ready.world.ody)
    finish(ready.events, 60)
    assert documents(ready) == before
    assert ready.chat.open(cid)["messages"][-1]["ask"] is None


def test_a_spoken_question_gets_its_words_as_they_come(ready):
    """What the round device's questions go through."""
    import urllib.parse
    from odie_desktop.config import Config
    from test_odie import MemoryStore
    cfg = Config(port=ready.world.app.server.port)
    acct = OdieAccount(cfg, MemoryStore())
    acct.data.update(ready.chat.account.data)
    parts = []
    answer = acct.ask_odysseus("answer slowly, please", lambda p: parts.append((time.time(), p)))
    assert answer.startswith("Here is the page.") and "".join(p for _, p in parts).strip() == answer
    assert len(parts) > 10 and parts[-1][0] - parts[0][0] > 2, "handed over while it was being written"
    assert acct.ask_odysseus("hello")  # and the way without pieces still works


def test_delete_all_leaves_starred_and_says_why(ready):
    c = ready.chat
    ids = []
    for text in ("one", "two"):
        ids.append(c.send(None, text, ready.ep, "script-1", False, ready.world.ody)["id"])
        finish(ready.events, 30)
    ready.world.ody.call("POST", f"/api/session/{ids[0]}/important", form={"important": "true"})
    assert c.delete_all() == {"left": 1, "why": "Unstar the session before deleting it"}
    assert [x["id"] for x in c.chats()] == [ids[0]]
    ready.world.ody.call("POST", f"/api/session/{ids[0]}/important", form={"important": "false"})
    assert c.delete_all() == {"left": 0, "why": ""} and c.chats() == []
