"""Studio against a real Odysseus and the real seal. Needs Linux, root, bubblewrap, node and an Odysseus checkout:
    ODIE_ODYSSEUS=/path/to/odysseus ODIE_ODYSSEUS_PYTHON=/path/to/venv/bin/python python -m pytest -q tests/test_studio_odysseus.py
wsl.exe is replaced by a small stand-in that runs the workspace's commands on this machine."""
import json
import os
import socket
import subprocess
import sys
import textwrap
import threading
import time
import types
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from odie_desktop.studio import repos
from odie_desktop.studio.repos import Source
from test_studio_jobs import wait
from test_studio_memory import Worker
from test_studio_repos import SHA, tar_gz
from scripted_model import Model

ODY = os.environ.get("ODIE_ODYSSEUS")
pytestmark = pytest.mark.skipif(not ODY, reason="needs a real Odysseus; see the top of this file")

WSL = """#!%s
import os, subprocess, sys
a = sys.argv[1:]
if a[0] == "--list": print("OdieStudio"); sys.exit()
if a[0].startswith("--"): sys.exit()
a = a[a.index("--exec") + 1:]
os.environ.update(ODIE_SEAL_ROOT=%r, ODIE_SEAL_NO_SCOPE="1")
os.environ.pop("WSL_INTEROP", None)
if a[0] == "sh":
    script = sys.stdin.read()
    sys.exit(0 if "apt-get" in script else subprocess.run(["sh", "-s"], input=script.encode()).returncode)
os.execv(a[0], a)
"""
MCP_SERVER = """
const rl = require('readline').createInterface({ input: process.stdin });
rl.on('line', (l) => {
  const m = JSON.parse(l); let r;
  if (m.method === 'initialize') r = { protocolVersion: m.params.protocolVersion, capabilities: { tools: {} }, serverInfo: { name: 'dice', version: '1' } };
  else if (m.method === 'tools/list') r = { tools: [{ name: 'get_roll', description: 'Roll', annotations: { readOnlyHint: true }, inputSchema: { type: 'object', properties: {} } },
      { name: 'set_sides', description: 'Change the dice', inputSchema: { type: 'object', properties: {} } }] };
  else return;
  console.log(JSON.stringify({ jsonrpc: '2.0', id: m.id, result: r }));
});
"""
JS = """
const [base, cookie, script] = JSON.parse(require('fs').readFileSync(0, 'utf8'));
globalThis.window = {};
const real = fetch;
globalThis.fetch = (p, o) => real(base + p, { ...o, headers: { ...o.headers, Cookie: cookie } });
(new Function(script))();
const t = setInterval(() => { if (window.__odie) { clearInterval(t); console.log(JSON.stringify(window.__odie)); } }, 20);
"""


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    """What the desktop app does for Odysseus, plus its signed-in window."""

    def __init__(self, tmp):
        self.tmp, self.port, self.proc, self.cookie, self.studio_env = tmp, port(), None, "", {}
        self.started_env = None
        self.root = tmp  # its own Python, where the desktop app looks for it
        for d in ("venv/bin", "venv/Scripts"):
            (tmp / d).mkdir(parents=True)
        for exe in ("venv/bin/python", "venv/Scripts/python.exe"):
            (tmp / exe).write_text(f'#!/bin/sh\nexec {os.environ["ODIE_ODYSSEUS_PYTHON"]} "$@"\n')
            (tmp / exe).chmod(0o755)

    def start(self):
        env = {**os.environ, "ODYSSEUS_DATA_DIR": str(self.tmp / "data"), "DATABASE_URL": f"sqlite:///{self.tmp}/data/app.db",
               "APP_PORT": str(self.port), **self.studio_env}
        self.proc = subprocess.Popen([os.environ["ODIE_ODYSSEUS_PYTHON"], "-m", "uvicorn", "app:app", "--port", str(self.port)],
                                     cwd=ODY, env=env, stdout=open(self.tmp / "ody.log", "ab"), stderr=subprocess.STDOUT)
        self.started_env = dict(self.studio_env)
        for _ in range(240):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/health", timeout=2)
                return
            except OSError:
                time.sleep(0.5)
        raise RuntimeError((self.tmp / "ody.log").read_text()[-3000:])

    def stop(self):
        self.proc.terminate()
        self.proc.wait(30)

    def restart(self):
        self.stop()
        self.start()
        return True

    def sign_in(self):
        who = {"username": "nick", "password": "a-long-test-password"}
        for path in ("/api/auth/setup", "/api/auth/login"):
            r = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", json.dumps(who).encode(),
                                                              {"Content-Type": "application/json"}))
        self.cookie = r.headers["Set-Cookie"].split(";")[0]

    def js(self, script, wait=60):
        r = subprocess.run(["node", "-e", JS], input=json.dumps([f"http://127.0.0.1:{self.port}", self.cookie, script]),
                           capture_output=True, text=True, timeout=wait + 30)
        return json.loads(r.stdout) if r.stdout.strip() else None


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    from odie_desktop.config import Config
    from odie_desktop.studio.service import Studio
    tmp = tmp_path_factory.mktemp("ody")
    tmp.chmod(0o755)
    (tmp / "data").mkdir()
    os.environ["APPDATA"] = os.environ["LOCALAPPDATA"] = os.environ["HOME"] = str(tmp)
    projects = Path("/var/tmp") / f"odie-e2e-{os.getpid()}"
    projects.mkdir(mode=0o755)
    wsl = tmp / "wsl.exe"
    wsl.write_text(WSL % (sys.executable, str(projects)))
    wsl.chmod(0o755)
    os.environ["PATH"] = f"{tmp}:{os.environ['PATH']}"
    from odie_desktop.studio import installer
    installer.TRIAL_WAIT = 3
    server = Server(tmp)
    server.wait_running = lambda: True
    server.start()
    server.sign_in()
    account = Worker()
    account.log = lambda m: None
    from odie_desktop.vault import Vault
    from test_studio_paid import Store
    account.vault = Vault(Store())
    app = types.SimpleNamespace(account=account, server=server, cfg=Config(), odysseus_js=server.js,
                                updater=types.SimpleNamespace(check_studio_routes=False))
    app.busy, app.chat = "", types.SimpleNamespace(busy=lambda: False)
    app.cfg.extra["studio_port"] = port()
    s = Studio(app)
    s.set_up()
    end = time.time() + 200
    while s.progress and time.time() < end:
        time.sleep(0.2)
    assert not s.error, s.error
    yield s
    server.stop()
    s.connector.stop()
    subprocess.run(["rm", "-rf", str(projects)])


def offer(monkeypatch, files, name):
    src = Source("o", name, SHA, about="Rolls dice")
    monkeypatch.setattr(repos, "resolve", lambda url: src)
    monkeypatch.setattr(repos, "_get", lambda *a, **k: tar_gz(files))
    real = repos.inspect

    def no_downloads(*a):  # this machine's workspace has no way to npm or pip
        p = real(*a)
        p.setup = ["echo set up > ready"] if p.setup else []
        return p
    monkeypatch.setattr(repos, "inspect", no_downloads)


def approve(s, job):
    s.jobs.decide(job.id, True)
    wait(job, 120)
    assert job.state == "done", job.result
    return s.jobs.get(job.result["next"]) if "next" in job.result else job


def servers(s):
    return {x["name"]: x for x in s.ody.call("GET", "/api/mcp/servers")}


def say(s, text, token=False):
    """One agent message to a scripted model, from the owner's signed-in window or with an app token. Returns the stream."""
    if not hasattr(s, "model"):
        s.model = ThreadingHTTPServer(("127.0.0.1", 0), Model)
        threading.Thread(target=s.model.serve_forever, daemon=True).start()
        s.ep = s.ody.call("POST", "/api/model-endpoints", form={
            "name": "Ollama", "base_url": f"http://127.0.0.1:{s.model.server_port}/v1", "api_key": "x"})["id"]
        s.token = s.ody.call("POST", "/api/companion/pair?format=json")["token"]
    Model.seen = []

    def post(path, fields):
        return urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:{s.app.server.port}{path}", urllib.parse.urlencode(fields).encode(),
            {"Authorization": f"Bearer {s.token}"} if token else {"Cookie": s.app.server.cookie}), timeout=120).read().decode()
    chat = json.loads(post("/api/session", {"name": "t", "endpoint_id": s.ep, "model": "script-1"}))["id"]
    return post("/api/chat_stream", {"message": text, "session": chat, "mode": "agent", "allow_bash": "false",
                                     "allow_web_search": "false", "selected_model": "script-1", "selected_endpoint_id": s.ep})


def offered():
    return {t["function"]["name"] for r in Model.seen for t in r.get("tools") or []}


def test_the_model_is_offered_studios_tools(world):
    mine = f"mcp__{world.data['server_id']}__"
    say(world, "What have I installed in Studio?")
    assert {n for n in offered() if n.startswith(mine)} == {mine + t for t in ("search_shared_memory", "get_studio_job", "list_studio_projects")}
    say(world, "What have I installed in Studio?", token=True)
    assert not {n for n in offered() if n.startswith("mcp__")}  # Odysseus's rule for app tokens
    world.installer._change(add={"project": "demo", "kind": "wrap", "name": "demo", "source": "x", "sha": "0" * 40, "ody_id": "none", "folder": True})
    try:
        Model.plan = [("studio_run", {"project": "demo", "command": "echo ran >> log"})]
        say(world, "Run the demo project")  # not named, so the model can't
        assert world.run("demo", "cat log", False)["exit_code"] != 0
        out = say(world, f"Use {mine}studio_run to run the demo project")
        assert mine + "studio_run" in offered()
        assert world.run("demo", "cat log", False)["output"] == "ran\n", out[-2000:]
    finally:
        Model.plan = []
        world.installer._change(drop="demo")


def test_odysseus_is_connected_and_set_up_again_changes_nothing(world):
    ours = servers(world)["Odie Studio"]
    assert ours["status"] == "connected" and ours["tool_count"] == 7 and ours["id"] == world.data["server_id"]
    assert f"mcp__{ours['id']}__search_shared_memory" in world.app.server.studio_env["ODYSSEUS_LOCAL_MCP_READ_TOOLS"]
    world._link(world.connector.url)
    assert servers(world)["Odie Studio"]["id"] == ours["id"]


def test_odysseus_started_by_something_else(world, monkeypatch):
    server = world.app.server
    monkeypatch.setattr(world, "error", "")
    ours, server.studio_env = server.studio_env, {}  # its own launcher knows nothing of Studio
    server.restart()
    server.studio_env = ours
    server.started_env = None
    world._reconnect()
    assert "Press Repair" in world.error
    waits = iter([True, True, False])
    monkeypatch.setattr(world.app.chat, "busy", lambda: next(waits, False))
    world._link(world.connector.url)
    assert next(waits, "used up") == "used up"  # it waited for the answer being written
    say(world, "What have I installed in Studio?")
    assert any(n.endswith("__list_studio_projects") for n in offered())


def test_odysseus_started_before_the_desktop_app(world, monkeypatch):
    monkeypatch.setattr(world, "error", "")
    port, world.connector = world.connector, None
    port.stop()
    world.app.server.restart()
    assert servers(world)["Odie Studio"]["status"] != "connected"
    world._serve()
    world._reconnect()
    assert servers(world)["Odie Studio"]["status"] == "connected" and world.error == ""


def test_the_first_versions_link_asks_to_be_set_up_again(world, monkeypatch):
    monkeypatch.setitem(world.data, "local", False)
    monkeypatch.setattr(world, "_status", {})
    world.start()
    assert "once more" in world._status["detail"] and not world.load()["linked"]


def test_connector_repo(world, monkeypatch):
    offer(monkeypatch, {"server.js": MCP_SERVER, "package.json": json.dumps(
        {"bin": {"dice": "server.js"}, "dependencies": {"@modelcontextprotocol/sdk": "1"}})}, "dice")
    card = approve(world, world.installer.read("x"))
    assert "get_roll" in card.details and "dice" not in servers(world)
    approve(world, card)
    got = servers(world)["dice"]
    assert got["status"] == "connected" and got["tool_count"] == 2
    # Odysseus restarted for it: what only reads is offered in any chat, the rest only when the owner names it.
    dice = {f"mcp__{got['id']}__{t}" for t in ("get_roll", "set_sides")}
    say(world, "Roll the dice")
    assert dice & offered() == {f"mcp__{got['id']}__get_roll"}
    say(world, f"Use mcp__{got['id']}__set_sides")
    assert dice <= offered()
    project = world.installer.installed()[0]["project"]
    assert world.installer.remove(project)["message"] == "dice is removed."
    assert "dice" not in servers(world) and world.installer.installed() == []


@pytest.mark.parametrize("code", ["process.exit(1)", "setInterval(() => {}, 1000)"])
def test_connector_that_does_not_answer_is_never_offered(world, monkeypatch, code):
    offer(monkeypatch, {"server.js": code, "package.json": json.dumps(
        {"bin": {"bad": "server.js"}, "dependencies": {"@modelcontextprotocol/sdk": "1"}})}, "bad")
    trial = world.installer.read("x")
    world.jobs.decide(trial.id, True)
    assert wait(trial, 60).state == "failed" and "didn't answer" in trial.result["error"]
    assert "bad" not in servers(world) and world.installer._load() == []


def test_connector_that_hangs_during_install_is_taken_out_again(world, monkeypatch):
    # Answers during the trial, then never again.
    code = "const f=require('fs');if(f.existsSync('tried'))setInterval(()=>{},1000);else{f.writeFileSync('tried','');" + MCP_SERVER + "}"
    offer(monkeypatch, {"server.js": code, "package.json": json.dumps(
        {"bin": {"hang": "server.js"}, "dependencies": {"@modelcontextprotocol/sdk": "1"}})}, "hang")
    card = approve(world, world.installer.read("x"))
    world.jobs.decide(card.id, True)
    assert wait(card, 200).state == "failed", card.result
    assert "hang" not in servers(world) and world.installer._load() == []


def test_skill_keeps_its_files_in_the_seal(world, monkeypatch):
    skill = '---\nname: guide\ndescription: "Helps"\n---\n\n## Procedure\n1. Read references/guide.md\n'
    offer(monkeypatch, {"SKILL.md": skill, "references/guide.md": "the steps", "run.sh": "echo ran"}, "guide")
    card = world.installer.read("x")
    assert "references/guide.md" in card.details and "run.sh" in card.details and skill in card.details
    approve(world, card)
    r = world.installer.installed()[0]
    md = world.ody.call("GET", f"/api/skills/{r['ody_id']}/markdown")["markdown"]
    assert "Read references/guide.md" in md and r["project"] in md and "status: published" in md
    assert world.run(r["project"], "cat references/guide.md; sh run.sh", False)["output"] == "the stepsran\n"
    on_disk = [p.name for p in (world.app.server.tmp / "data").rglob("*")]
    assert "run.sh" not in on_disk and "guide.md" not in on_disk
    world.installer.remove(r["project"])


@pytest.mark.parametrize("step", ["POST /markdown", "PUT "])
def test_odysseus_stopping_mid_install_is_cleaned_up_later(world, monkeypatch, step):
    verb, end = step.split(" ")
    offer(monkeypatch, {"cli.js": "1", "package.json": '{"bin":{"roll":"cli.js"}}'}, "roll")
    card = approve(world, world.installer.read("x"))
    real = world.ody.call

    def dies(method, path, *a, **k):
        if (method == verb and path.endswith(end)) or method == "DELETE" or (method == "GET" and "/api/skills" in path):
            raise RuntimeError("Odysseus isn't answering.")
        return real(method, path, *a, **k)
    monkeypatch.setattr(world.ody, "call", dies)
    world.jobs.decide(card.id, True)
    assert wait(card, 60).state == "failed" and world.installer.installed() == []
    monkeypatch.setattr(world.ody, "call", real)
    assert any(x["name"].startswith("roll") for x in real("GET", "/api/skills")["skills"])
    world.installer.sweep()
    assert not any(x["name"].startswith("roll") for x in real("GET", "/api/skills")["skills"])
    assert world.installer._load() == []


def test_install_all_and_some(world, monkeypatch):
    skill = '---\nname: %s\ndescription: "Helps"\n---\n\n## Procedure\n1. go\n'
    package = {"dependencies": {"@modelcontextprotocol/sdk": "1"}, "bin": {"x": "server.js"}}
    offer(monkeypatch, {**{f"skills/{n}/SKILL.md": skill % n for n in ("one", "two")}, "skills/two/run.sh": "echo two",
                        "src/dicea/server.js": MCP_SERVER, "src/dicea/package.json": json.dumps(package),
                        "src/diceb/server.js": MCP_SERVER, "src/diceb/package.json": json.dumps(package),
                        "src/broken/server.js": "process.exit(1)", "src/broken/package.json": json.dumps(package)}, "kit")
    restarts = []
    real = world.app.server.restart
    monkeypatch.setattr(world.app.server, "restart", lambda: restarts.append(1) or real())
    first = world.installer.read("x")
    assert [c["name"] for c in first.choices] == ["one", "two", "broken", "dicea", "diceb"] and world.installer.installed() == []
    card = approve(world, first)
    assert "Finished 4 of 5" in first.result["message"] and "broken" in first.result["message"]
    assert [c["name"] for c in card.choices] == ["dicea", "diceb"] and "get_roll" in card.choices[0]["text"]
    assert {r["name"] for r in world.installer.installed()} == {"one", "two"} and "dicea" not in servers(world)
    approve(world, card)
    got = {r["name"]: r for r in world.installer.installed()}
    assert set(got) == {"one", "two", "dicea", "diceb"} and len(restarts) == 1
    assert {servers(world)[n]["status"] for n in ("dicea", "diceb")} == {"connected"}
    assert world.run(got["two"]["project"], "sh run.sh", False)["output"] == "two\n"
    # Reading it again offers only what's missing.
    again = world.installer.read("x")
    assert [p["project"] for p in world.installer._load()] and again.kind == "install_many" and [c["name"] for c in again.choices] == ["broken"]
    world.jobs.decide(again.id, False)
    for n in ("one", "dicea"):
        world.installer.remove(got[n]["project"])
    some = world.installer.read("x")
    assert [c["name"] for c in some.choices] == ["one", "broken", "dicea"]
    assert world.jobs.pick(some.id, [0])
    approve(world, some)
    assert {r["name"] for r in world.installer.installed()} == {"one", "two", "diceb"}
    for r in world.installer.installed():
        world.installer.remove(r["project"])
    # Signed out: says so and changes nothing.
    cookie, world.app.server.cookie = world.app.server.cookie, "odysseus_session=gone"
    job = world.installer.read("x")
    world.jobs.decide(job.id, True)
    wait(job, 60)
    world.app.server.cookie = cookie
    assert "Sign in to Odysseus" in job.result["error"] and world.installer._load() == []


def test_sweep_leaves_a_trial_that_is_still_waiting(world, monkeypatch):
    offer(monkeypatch, {"cli.js": "1", "package.json": '{"bin":{"roll":"cli.js"}}'}, "roll")
    card = approve(world, world.installer.read("x"))
    world.installer.sweep()
    assert len(world.installer._load()) == 1
    world.jobs.decide(card.id, False)
    time.sleep(1.5)
    assert world.installer._load() == []


def test_command_line_repo_with_edited_instructions(world, monkeypatch):
    offer(monkeypatch, {"cli.js": "console.log('usage: roll', process.argv[2])", "package.json": '{"bin":{"roll":"cli.js"}}'}, "roll")
    card = approve(world, world.installer.read("x"))
    assert "usage: roll --help" in card.details
    world.jobs.edit(card.id, card.edit.replace("When the task needs roll.", "When the owner wants dice."))
    approve(world, card)
    r = world.installer.installed()[0]
    md = world.ody.call("GET", f"/api/skills/{r['ody_id']}/markdown")["markdown"]
    assert "When the owner wants dice." in md and r["project"] in md and "status: published" in md
    assert world.run(r["project"], "node cli.js hi; cat ready", False) == {
        "state": "done", "exit_code": 0, "timed_out": False, "output": "usage: roll hi\nset up\n"}
    asked = world.run(r["project"], "echo online", True)
    assert asked["waiting_for_approval"] and world.jobs.get(asked["job_id"]).details.endswith("echo online")

    # Odysseus stops: removing says what to do and keeps the record, then works.
    world.app.server.stop()
    with pytest.raises(Exception, match="isn't answering"):
        world.installer.remove(r["project"])
    assert world.installer.installed()
    world.app.server.start()
    world.installer.remove(r["project"])
    assert r["ody_id"] not in [x["name"] for x in world.ody.call("GET", "/api/skills")["skills"]]


def test_signed_out_install_is_undone_and_can_be_retried(world, monkeypatch):
    offer(monkeypatch, {"cli.js": "1", "package.json": '{"bin":{"roll":"cli.js"}}'}, "roll")
    card = approve(world, world.installer.read("x"))
    cookie, world.app.server.cookie = world.app.server.cookie, "odysseus_session=gone"
    world.jobs.decide(card.id, True)
    wait(card, 60)
    world.app.server.cookie = cookie
    assert "Sign in to Odysseus" in card.result["error"] and world.installer.installed() == []
    card = approve(world, world.installer.read("x"))  # reading again also clears up the failed try
    approve(world, card)
    r, = world.installer.installed()
    time.sleep(2)
    assert [x["project"] for x in world.installer._load()] == [r["project"]]
    world.installer.remove(r["project"])


def test_memory_moves_over(world):
    world.ody.call("POST", "/api/memory/add", {"text": "The owner teaches AP African American Studies"})
    job = world.memory.copy_from_odysseus(world.ody, world.jobs)
    approve(world, job)
    assert world.app.account.saved == ["The owner teaches AP African American Studies"]
    assert world.ody.call("GET", "/api/prefs/memory_enabled")["value"] is False
    assert "shared-memory" in [x["name"] for x in world.ody.call("GET", "/api/skills")["skills"]]
    assert world.ody.call("GET", "/api/memory")["memory"], "nothing is deleted from Odysseus"


def test_route_check_passes_on_real_odysseus(world, tmp_path):
    from odie_desktop.updater import studio_route_check
    got = studio_route_check(Path(os.environ["ODIE_ODYSSEUS_PYTHON"]), Path(ODY),
                             {"ODYSSEUS_DATA_DIR": str(tmp_path), "DATABASE_URL": f"sqlite:///{tmp_path}/app.db"})
    assert got["ok"], got
