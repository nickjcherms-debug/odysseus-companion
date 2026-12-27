"""Studio as the desktop app sees it: puts the parts together and remembers what's set up."""
from __future__ import annotations

import json
import secrets
import shutil
import threading
import time

from ..config import app_dir
from ..secret_store import SecretStore
from ..server import venv_python
from .connector import WAIT, Connector, job_reply
from .installer import NET, Installer
from .jobs import Jobs
from .memory import SharedMemory
from .ody_api import OdyApi
from .paid import PaidAI
from .workspace import GUEST, Workspace

SERVER = "Odie Studio"
READS = ("search_shared_memory", "get_studio_job", "list_studio_projects")
# These change only things kept by this app: a sealed project's own files, a memory, or a card waiting for the owner.
NAMED = {"studio_run": "Run a Studio project", "studio_add_repo": "Add a GitHub repo",
         "add_shared_memory": "Remember something", "ask_paid_ai": "Ask paid AI"}
WRITES = tuple(NAMED)


class Studio:
    def __init__(self, app):
        self.app = app
        self.store = SecretStore("studio.bin")
        try:
            self.data = self.store.load()
        except (OSError, ValueError):
            self.data = {}
        self.jobs = Jobs(log=app.account.log)
        self.jobs.mirror(app.account)
        self.workspace = Workspace()
        self.ody = OdyApi(app.odysseus_js)
        self.installer = Installer(self.workspace, self.jobs, self.ody, app_dir() / "studio.json", self.declare)
        self.memory = SharedMemory(app.account)
        self.paid = PaidAI(app.account, self.jobs)
        self.connector = None
        self.progress = ""
        self.error = ""
        self._status = {"ready": False, "detail": "Checking…"}

    # ---- starting up ---------------------------------------------------------------------------
    def start(self):
        """With the app. Does nothing until the owner has pressed Set up once."""
        if not self.data.get("local"):  # the first version linked by address, which hid the tools from the model
            self._status = {"ready": False, "detail": "Press Set up once more. Studio connects to Odysseus in a new way."
                            if self.data.get("server_id") else "Not set up yet."}
            return
        self._env()
        try:
            self._serve()
        except (RuntimeError, OSError) as e:
            self.error = str(e)

        def rest():
            self._status = self.workspace.status()
            if self._status["ready"] and self.app.server.wait_running():
                self._reconnect()
                self.installer.sweep()
        threading.Thread(target=self._quietly, args=(rest,), daemon=True).start()

    def _reconnect(self):
        """Odysseus may have been started without this app, so without its connector or without knowing its tools."""
        if self.app.server.started_env != self.app.server.studio_env:
            self.error = "Something else started Odysseus, so the AI can't see Studio's tools. Press Repair to restart it."
            return
        for s in self.ody.call("GET", "/api/mcp/servers"):
            if s["id"] == self.data["server_id"] and s["status"] != "connected":
                r = self.ody.call("POST", f"/api/mcp/servers/{s['id']}/reconnect", wait=120)
                if not r.get("connected"):
                    self.error = "Odysseus couldn't connect to Studio. Press Repair."

    def _quietly(self, fn):
        try:
            fn()
        except Exception as e:  # noqa: BLE001 - background work; shown on the page
            self.error = str(e)

    def _serve(self) -> str:
        if self.connector is None:
            if "secret" not in self.data:
                self.data["secret"] = secrets.token_urlsafe(32)
                self.store.save(self.data)
            c = Connector(self, int(self.app.cfg.extra.get("studio_port") or 7010), self.data["secret"])
            c.start()
            self.connector = c
        return self.connector.url

    def _env(self):
        """Odysseus offers a connector's tools to a model only if its owner declares them here. Reading tools are then
        always offered. The others only when the owner's message names them, and it asks first once a run has seen
        anything from outside."""
        self.app.server.studio_env = {"ODYSSEUS_LOCAL_MCP_READ_TOOLS": ",".join(self.tool_names()[0]),
                                      "ODYSSEUS_LOCAL_MCP_WRITE_TOOLS": ",".join(self.tool_names()[1])}
        self.app.updater.check_studio_routes = True

    def tool_names(self) -> tuple[list, list]:
        """(reading, changing) tools as Odysseus names them, installed connectors included."""
        sets = [(self.data["server_id"], READS, WRITES)] if self.data.get("server_id") else []
        sets += [(r["ody_id"], r.get("reads", []), r.get("writes", [])) for r in self.installer.installed() if r["kind"] == "mcp"]
        return tuple([f"mcp__{sid}__{t}" for sid, *kinds in sets for t in kinds[i]] for i in (0, 1))

    def named_tools(self) -> list[dict]:
        """Tools Odysseus gives the model only when the owner's message has their full name."""
        if not self.data.get("local"):
            return []
        mine = f"mcp__{self.data['server_id']}__"
        return [{"label": label, "name": mine + tool} for tool, label in NAMED.items()] + [
            {"label": f"{r['name']}: {t}", "name": f"mcp__{r['ody_id']}__{t}"}
            for r in self.installer.installed() if r["kind"] == "mcp" for t in r.get("writes", [])]

    def declare(self):
        """After installing or removing a connector. Odysseus reads its settings when it starts."""
        self._env()
        server = self.app.server
        if server.started_env == server.studio_env:
            return
        end = time.time() + 600  # never cut an answer off, or restart in the middle of an update
        while (self.app.busy or self.app.chat.busy()) and time.time() < end:
            time.sleep(0.5)
        if self.app.busy or self.app.chat.busy():
            raise RuntimeError("Odysseus has to restart, but it's still busy. Press Repair on the Studio page when it's done.")
        self.app.busy = "Restarting Odysseus for Studio"
        try:
            ok = server.restart()
        finally:
            self.app.busy = ""
        if not ok:
            raise RuntimeError("Odysseus didn't start again. Start it on the Overview page, then press Repair.")

    def set_up(self):
        """Workspace, connector, and Odysseus's link to it. Safe to press again after fixing what it complains about."""
        if self.progress:
            return
        self.progress, self.error = "Starting…", ""

        def run():
            try:
                self.workspace.setup(lambda m: setattr(self, "progress", m))
                self._status = self.workspace.status()
                self.progress = "Connecting Odysseus…"
                url = self._serve()
                self._link(url)
            except Exception as e:  # noqa: BLE001 - shown on the page
                self.error = str(e)
            finally:
                self.progress = ""
        threading.Thread(target=run, daemon=True).start()

    def _link(self, url: str):
        ours = [s for s in self.ody.call("GET", "/api/mcp/servers") if s["name"] == SERVER]
        # As a local program: Odysseus never offers a model the tools of a connector it reaches by address.
        bridge = app_dir() / "studio-bridge.py"  # a copy, because the app's own files move when it updates
        shutil.copyfile(GUEST.with_name("studio-bridge.py"), bridge)
        command, args, env = str(venv_python(self.app.server.root)), [str(bridge)], {"ODIE_STUDIO_URL": url}
        good = next((s for s in ours if (s["command"], s["args"], s["env"], s["status"]) == (command, args, env, "connected")), None)
        for s in ours:
            if s is not good:
                self.ody.call("DELETE", f"/api/mcp/servers/{s['id']}", missing_ok=True)
        if not good:
            good = self.ody.call("POST", "/api/mcp/servers", form={
                "name": SERVER, "transport": "stdio", "command": command, "args": json.dumps(args), "env": json.dumps(env)}, wait=120)
            if not good.get("connected"):
                raise RuntimeError(f"Odysseus couldn't connect to Studio: {good.get('error') or good.get('status')}")
        self.data.update(server_id=good["id"], local=True)
        self.store.save(self.data)
        self.progress = "Restarting Odysseus if it needs to…"
        self.declare()

    # ---- used by the connector and the page ---------------------------------------------------------
    def run(self, project: str, command: str, internet: bool) -> dict:
        r = next((r for r in self.installer.installed() if r["project"] == project and r["folder"]), None)
        if not r:
            raise RuntimeError("No installed project has that name. Call list_studio_projects.")

        def action(_job):
            out = self.workspace.run(project, ["sh", "-c", command], net=internet, seconds=600)
            return {"exit_code": out.code, "timed_out": out.timed_out, "output": out.out}
        if internet:
            return job_reply(self.jobs.propose("net_run", f"Let {r['name']} use the internet for one run",
                                               f"{NET}\n\nProject: {project}\nCommand:\n{command}", action))
        job = self.jobs.start("run", f"Run {r['name']}", action)
        end = time.time() + WAIT
        while job.state == "running" and time.time() < end:
            time.sleep(0.1)
        return job_reply(job)

    def load(self) -> dict:
        return {"ok": True, "status": self._status, "progress": self.progress, "error": self.error,
                "linked": bool(self.data.get("local")), "installed": self.installer.installed(),
                "named": self.named_tools(), "jobs": [j.public() for j in reversed(self.jobs.recent()) if j.kind != "run" and not j.cleared]}
