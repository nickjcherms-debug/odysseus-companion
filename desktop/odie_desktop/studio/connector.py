"""The one connector Odysseus uses for Studio: a small MCP server on this PC only, behind a secret address."""
from __future__ import annotations

import asyncio
import threading
import time

WAIT = 45  # seconds a tool call may take before it answers "still running"


def job_reply(job) -> dict:
    if job.state == "waiting":
        return {"waiting_for_approval": True, "job_id": job.id,
                "tell_the_owner": "It's waiting for your approval on the Studio page or in Needs you on your phone."}
    if job.state == "running":
        return {"running": True, "job_id": job.id, "next": "Call get_studio_job in a while."}
    return {"state": job.state, **job.result}


class Connector:
    def __init__(self, studio, port: int, secret: str):
        self.studio, self.port, self.path = studio, port, "/mcp/" + secret
        self._server = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}{self.path}"

    def build(self):
        from mcp.server.fastmcp import FastMCP
        from mcp.server.transport_security import TransportSecuritySettings
        from mcp.types import ToolAnnotations

        host = f"127.0.0.1:{self.port}"
        # Stateless, so Odysseus's connection survives a restart of this app.
        mcp = FastMCP("Odie Studio", streamable_http_path=self.path, stateless_http=True, json_response=True,
                      transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True,
                                                                   allowed_hosts=[host], allowed_origins=[f"http://{host}"]))
        s = self.studio
        reads = ToolAnnotations(readOnlyHint=True)

        def tool(fn, annotations=None):
            async def run(**kwargs):
                try:
                    return await asyncio.to_thread(fn, **kwargs)
                except Exception as e:  # noqa: BLE001 - the model tells the owner
                    return {"error": str(e)}
            run.__name__, run.__doc__, run.__signature__ = fn.__name__, fn.__doc__, _signature(fn)
            run.__annotations__ = {k: v for k, v in fn.__annotations__.items() if k != "return"}
            mcp.add_tool(run, annotations=annotations)

        def studio_add_repo(url: str, internet: bool = False) -> dict:
            """Turn a public GitHub repo into a skill or connector. Reads it and puts up a card for the owner to approve.
            Set internet only if the finished connector must go online while it runs."""
            return job_reply(s.installer.read(url, internet))

        def studio_run(project: str, command: str, internet: bool = False) -> dict:
            """Run a shell command inside an installed Studio project, sealed off from this PC. Files in the current
            folder are the project's own. With internet=true the owner has to approve the run first."""
            return s.run(project, command, internet)

        def get_studio_job(job_id: str) -> dict:
            """The state or result of a Studio job, such as an approved run or a paid AI answer."""
            job = s.jobs.get(job_id)
            return job_reply(job) if job else {"error": "There's no such job. Closing the desktop app cancels waiting cards."}

        def list_studio_projects() -> dict:
            """Everything installed through Studio."""
            return {"projects": [{k: r[k] for k in ("project", "name", "kind", "source")} for r in s.installer.installed()]}

        def search_shared_memory(query: str) -> dict:
            """What Odie and Odysseus remember about the owner that fits this question. Search it before work about them or
            their projects."""
            return {"memories": s.memory.search(query)}

        def add_shared_memory(fact: str) -> dict:
            """Remember one lasting fact the owner stated. Never passwords, keys or card numbers."""
            s.memory.add(fact)
            return {"ok": True}

        def forget_shared_memory(memory_id: str) -> dict:
            """Forget one memory, by the id a search gave. Only when the owner asks."""
            s.memory.forget(memory_id)
            return {"ok": True}

        def ask_paid_ai(task: str, context: str = "", provider: str = "claude") -> dict:
            """Ask a stronger paid AI (claude, gemini or openai) for a job too big for you. The owner sees the full request
            and its highest cost, and must approve it. Put everything it needs in task and context."""
            return job_reply(s.paid.ask(task, context, provider))

        for fn in (studio_add_repo, studio_run, add_shared_memory, forget_shared_memory, ask_paid_ai):
            tool(fn)
        for fn in (get_studio_job, list_studio_projects, search_shared_memory):
            tool(fn, reads)
        return mcp

    def start(self) -> str:
        import uvicorn

        # log_config=None: the windowed app has no console for uvicorn's own log setup to write to.
        self._server = uvicorn.Server(uvicorn.Config(self.build().streamable_http_app(), host="127.0.0.1", port=self.port,
                                                     log_config=None, access_log=False))

        def serve():
            try:
                self._server.run()
            except SystemExit:  # uvicorn's way of saying the port is taken
                pass
        threading.Thread(target=serve, daemon=True).start()
        end = time.time() + 15
        while not self._server.started:
            if time.time() > end or self._server.should_exit:
                raise RuntimeError(f"Studio's connector couldn't start. Another program may be using port {self.port}.")
            time.sleep(0.05)
        return self.url

    def stop(self):
        if self._server:
            self._server.should_exit = True


def self_check() -> None:
    """Run by the build on the finished .exe: are the connector and the workspace's script really inside it?"""
    import json
    import socket
    import types
    import urllib.request

    from .workspace import GUEST

    assert b"--unshare-all" in GUEST.read_bytes()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    url = Connector(types.SimpleNamespace(), port, "check").start()
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode()
    with urllib.request.urlopen(urllib.request.Request(url, body, {
            "Content-Type": "application/json", "Accept": "application/json, text/event-stream"}), timeout=20) as r:
        assert len(json.load(r)["result"]["tools"]) == 8


def _signature(fn):
    import inspect
    import typing

    hints = typing.get_type_hints(fn)
    sig = inspect.signature(fn)
    return sig.replace(parameters=[p.replace(annotation=hints[p.name]) for p in sig.parameters.values()],
                       return_annotation=dict)

