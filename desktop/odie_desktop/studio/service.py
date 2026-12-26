"""Studio as the desktop app sees it: puts the parts together and remembers what's set up."""
from __future__ import annotations

import secrets
import threading
import time

from ..config import app_dir
from ..secret_store import SecretStore
from .connector import WAIT, Connector, job_reply
from .installer import NET, Installer
from .jobs import Jobs
from .memory import SharedMemory
from .ody_api import OdyApi
from .paid import PaidAI
from .workspace import Workspace

SERVER = "Odie Studio"
READS = ("search_shared_memory", "get_studio_job", "list_studio_projects")
WRITES = ("add_shared_memory", "forget_shared_memory")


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
        self.installer = Installer(self.workspace, self.jobs, self.ody, app_dir() / "studio.json")
        self.memory = SharedMemory(app.account)
        self.paid = PaidAI(app.account, self.jobs)
        self.connector = None
        self.progress = ""
        self.error = ""
        self._status = {"ready": False, "detail": "Checking…"}

    # ---- starting up ---------------------------------------------------------------------------
    def start(self):
        """With the app. Does nothing until the owner has pressed Set up once."""
        if not self.data.get("server_id"):
            self._status = {"ready": False, "detail": "Not set up yet."}
            return
        self._env()
        try:
            self._serve()
        except (RuntimeError, OSError) as e:
            self.error = str(e)

        def rest():
            self._status = self.workspace.status()
            if self._status["ready"] and self.app.server.wait_running():
                self.installer.sweep()
        threading.Thread(target=self._quietly, args=(rest,), daemon=True).start()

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
        """Tells Odysseus these tools stay on this PC's own memory, so it doesn't ask before every one."""
        def names(tools):
            return ",".join(f"mcp__{self.data['server_id']}__{t}" for t in tools)
        self.app.server.studio_env = {"ODYSSEUS_LOCAL_MCP_READ_TOOLS": names(READS),
                                      "ODYSSEUS_LOCAL_MCP_WRITE_TOOLS": names(WRITES)}
        self.app.updater.check_studio_routes = True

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
        good = next((s for s in ours if s["url"] == url and s["status"] == "connected"), None)
        for s in ours:
            if s is not good:
                self.ody.call("DELETE", f"/api/mcp/servers/{s['id']}", missing_ok=True)
        if not good:
            good = self.ody.call("POST", "/api/mcp/servers", form={"name": SERVER, "transport": "http", "url": url}, wait=120)
            if not good.get("connected"):
                raise RuntimeError(f"Odysseus couldn't connect to Studio: {good.get('error') or good.get('status')}")
        if self.data.get("server_id") != good["id"]:
            self.data["server_id"] = good["id"]
            self.store.save(self.data)
            self._env()
            self.progress = "Restarting Odysseus once…"
            self.app.server.restart()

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
                "linked": bool(self.data.get("server_id")), "installed": self.installer.installed(),
                "jobs": [j.public() for j in reversed(self.jobs.recent()) if j.kind != "run"]}
