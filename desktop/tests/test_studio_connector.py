import asyncio
import json
import types
import urllib.error
import urllib.request

import pytest

from odie_desktop.studio.connector import Connector
from odie_desktop.studio.jobs import Jobs
from odie_desktop.studio.memory import MemoryDown
from odie_desktop.studio.service import Studio
from odie_desktop.studio.workspace import RunResult
from test_studio_odysseus import port


@pytest.fixture
def studio():
    s = types.SimpleNamespace(jobs=Jobs(), ran=[])
    s.installer = types.SimpleNamespace(installed=lambda: [
        {"project": "p1", "name": "P", "kind": "wrap", "source": "u", "folder": True},
        {"project": "text-only", "name": "T", "kind": "skill", "source": "u", "folder": False}])

    def run(project, command, net=False, seconds=0):
        s.ran.append((project, command, net))
        return RunResult(0, "hi", False)
    s.workspace = types.SimpleNamespace(run=run)

    def down(_q):
        raise MemoryDown("Shared memory is unavailable right now.")
    s.memory = types.SimpleNamespace(search=down)
    s.run = lambda *a: Studio.run(s, *a)
    s.connector = Connector(s, port(), "secret")
    s.connector.start()
    yield s
    s.connector.stop()


def ask(studio, *calls):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    async def go():
        async with streamablehttp_client(studio.connector.url) as (r, w, _), ClientSession(r, w) as c:
            await c.initialize()
            tools = {t.name: t for t in (await c.list_tools()).tools}
            return tools, [json.loads((await c.call_tool(n, a)).content[0].text) for n, a in calls]
    return asyncio.run(go())


def test_tools_and_their_labels(studio):
    tools, _ = ask(studio)
    assert set(tools) == {"studio_add_repo", "studio_run", "get_studio_job", "list_studio_projects", "search_shared_memory",
                          "add_shared_memory", "forget_shared_memory", "ask_paid_ai"}
    assert tools["search_shared_memory"].annotations.readOnlyHint and not tools["studio_run"].annotations
    assert tools["studio_run"].inputSchema["required"] == ["project", "command"]


def test_runs_sealed_at_once_but_internet_waits_for_the_owner(studio):
    _, (ok, net, unknown, text_only) = ask(
        studio, ("studio_run", {"project": "p1", "command": "ls"}),
        ("studio_run", {"project": "p1", "command": "curl x", "internet": True}),
        ("studio_run", {"project": "nope", "command": "ls"}), ("studio_run", {"project": "text-only", "command": "ls"}))
    assert ok == {"state": "done", "exit_code": 0, "timed_out": False, "output": "hi"}
    assert net["waiting_for_approval"] and studio.ran == [("p1", ["sh", "-c", "ls"], False)]
    assert "error" in unknown and "error" in text_only


def test_memory_down_is_an_answer_not_a_crash(studio):
    _, (r,) = ask(studio, ("search_shared_memory", {"query": "x"}))
    assert "unavailable" in r["error"]


def post(url, **headers):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode()
    try:
        return urllib.request.urlopen(urllib.request.Request(url, body, {
            "Content-Type": "application/json", "Accept": "application/json, text/event-stream", **headers})).status
    except urllib.error.HTTPError as e:
        return e.code


def test_no_way_in_without_the_secret_or_from_a_web_page(studio):
    url = studio.connector.url
    assert post(url) == 200
    assert post(url.replace("secret", "guess")) == 404
    assert post(url, Host="evil.example") >= 400
    assert post(url, Origin="https://evil.example") >= 400


def test_the_check_the_build_runs():
    from odie_desktop.studio.connector import self_check
    self_check()


def test_a_taken_port_is_reported(studio):
    with pytest.raises(RuntimeError, match="Another program"):
        Connector(studio, studio.connector.port, "x").start()
