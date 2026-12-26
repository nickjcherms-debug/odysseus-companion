"""From a GitHub link to something Odysseus can use: read it, try it sealed off, then install it. Two approvals."""
from __future__ import annotations

import json
import secrets
import threading
from pathlib import Path

from . import repos
from .jobs import Job, Jobs
from .ody_api import OdyApi
from .workspace import RunResult, Workspace, seal_args

NET = "This also lets it reach other devices on your home network."
KINDS = {"skill": "a skill for Odysseus", "mcp": "a connector Odysseus can use", "wrap": "a command-line tool Odysseus can run"}
HELLO = "".join(json.dumps(m) + "\n" for m in (
    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "studio", "version": "1"}}},
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})).encode()


class Installer:
    def __init__(self, workspace: Workspace, jobs: Jobs, ody: OdyApi, records: Path):
        self.workspace, self.jobs, self.ody, self.file = workspace, jobs, ody, records
        self._lock = threading.Lock()

    # ---- what's installed ------------------------------------------------------------------------
    def _load(self) -> list[dict]:
        try:
            return json.loads(self.file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []

    def _change(self, drop: str = "", add: dict | None = None):
        with self._lock:
            items = [r for r in self._load() if r["project"] != drop] + ([add] if add else [])
            tmp = self.file.with_suffix(".tmp")
            tmp.write_text(json.dumps(items, indent=1), encoding="utf-8")
            tmp.replace(self.file)

    def installed(self) -> list[dict]:
        return [r for r in self._load() if r["kind"] != "trial"]

    def sweep(self):
        """Deletes trials left behind when the app closed before the owner decided."""
        for r in self._load():
            if r["kind"] == "trial":
                self._discard(r["project"])

    def _discard(self, project: str):
        self.workspace.delete(project)
        self._change(drop=project)

    # ---- adding ------------------------------------------------------------------------------------
    def read(self, url: str, internet: bool = False) -> Job:
        """Reads the repo and puts up the first card. Raises RepoError with the reason if it can't be used."""
        src = repos.resolve(url)
        tar = repos.download(src)
        p = repos.inspect(src, tar)
        if p.kind == "none":
            raise repos.RepoError(p.reason)
        if any(r["source"] == src.url for r in self.installed()):
            raise repos.RepoError("This version is already installed.")
        project = f"{p.name[:40].strip('-')}-{src.sha[:7]}-{secrets.token_hex(2)}"
        about = (f"{p.name}: {KINDS[p.kind]}\n{p.summary or 'The repo has no description.'}\n\n"
                 f"From: {src.url}\nLicense: {src.license or 'none found, so you may not have permission to use this'}\n")
        if p.kind == "skill" and not p.has_scripts:
            return self._offer(p, project, about, False, "")
        steps = "\n".join("  " + s for s in p.setup) or "  nothing"
        trial = (f"{about}\nTrying it runs its code sealed off: it can't see your files or keys.\n"
                 f"Setup it will run:\n{steps}\n"
                 + (f"Setup needs the internet. {NET}\n" if p.setup else "It gets no internet.\n"))
        return self.jobs.propose("trial", f"Try {p.name}", trial, lambda _j: self._try(p, project, tar, about, internet))

    def _need(self, r: RunResult, what: str) -> RunResult:
        if r.code:
            raise RuntimeError(f"{what} {'took too long' if r.timed_out else 'failed'}.\n\n{r.out[-3000:]}")
        return r

    def _try(self, p, project, tar, about, internet) -> dict:
        self._change(add={"project": project, "kind": "trial", "source": ""})
        try:
            self._need(self.workspace.run(project, ["tar", "-xf", "-", "-C", "/work"], stdin=tar), "Unpacking")
            out = ""
            if p.setup:
                self._need(self.workspace.run(project, ["sh", "-c", " && ".join(p.setup)], net=True, seconds=900), "Setup")
            if p.kind == "mcp":
                out = self.workspace.run(project, p.command, net=internet, seconds=20, stdin=HELLO).out
            elif p.kind == "wrap":
                out = self.workspace.run(project, [*p.command, "--help"], seconds=60).out
            job = self._offer(p, project, about, internet, out)
        except Exception:
            self._discard(project)
            raise
        return {"message": "It ran. Check the result, then approve or decline installing it.", "next": job.id}

    def _offer(self, p, project, about, internet, out) -> Job:
        text = about
        if p.kind == "mcp":
            text += (f"\nWhile it's installed it can use the internet. {NET} That lasts until you remove it.\n" if internet
                     else "\nIt gets no internet. If it needs it, remove it and add it again with internet allowed.\n")
        elif p.kind == "skill":
            text += f"\nThe instructions Odysseus would follow:\n\n{p.skill_md[:15_000]}\n"
            if len(p.skill_md) > 15_000:
                text += "\n(cut here; the link above has the rest)\n"
        if out:
            text += f"\nWhat it printed when tried:\n\n{out[-4000:]}\n"
        return self.jobs.propose(
            "install", f"Install {p.name}", text, lambda j: self._install(p, project, internet, j.edit),
            edit=repos.draft_skill(p, project) if p.kind == "wrap" else None,
            cancel=(lambda: self._discard(project)) if p.kind != "skill" or p.has_scripts else None)

    def _install(self, p, project, internet, edited) -> dict:
        has_folder = p.kind != "skill" or p.has_scripts
        ody_id = ""
        try:
            if p.kind == "mcp":
                args = seal_args(project, p.command, net=internet, seconds=0)
                r = self.ody.call("POST", "/api/mcp/servers", form={
                    "name": p.name, "transport": "stdio", "command": args[0], "args": json.dumps(args[1:])}, wait=120)
                ody_id = r["id"]
                if not r.get("connected"):
                    raise RuntimeError(f"Odysseus couldn't connect to it: {r.get('error') or r.get('status')}")
            elif p.kind == "skill":
                ody_id = self.ody.call("POST", "/api/skills/import-from-url", {"url": p.source.url}, wait=120)["skill"]["name"]
                if p.has_scripts:
                    md = self.ody.call("GET", f"/api/skills/{ody_id}/markdown")["markdown"]
                    md += (f"\n\n## Running its scripts\nRun this skill's scripts only with the tool `studio_run`, "
                           f"project `{project}`. Its files are in the current folder there.\n")
                    self.ody.call("POST", f"/api/skills/{ody_id}/markdown", {"markdown": md})
                self.ody.call("PUT", f"/api/skills/{ody_id}", {"status": "published"})
            else:
                ody_id = self.ody.call("POST", "/api/skills/add", {
                    "name": p.name, "description": p.summary or f"Use {p.name}", "status": "published"})["skill"]["name"]
                self.ody.call("POST", f"/api/skills/{ody_id}/markdown", {"markdown": edited})
            old = [r for r in self.installed() if self._same_place(r["source"], p.source)]
            self._change(drop=project, add={
                "project": project, "kind": p.kind, "name": p.name, "source": p.source.url, "sha": p.source.sha,
                "internet": internet, "ody_id": ody_id, "folder": has_folder})
        except Exception:
            # Leave nothing half-installed. If Odysseus is down there's nothing in it to undo.
            if ody_id:
                self._ody_delete(p.kind, ody_id)
            if has_folder:
                self._discard(project)
            raise
        for r in old:  # the older version goes only after this one works
            self.remove(r["project"])
        return {"message": f"{p.name} is installed. Ask for it in a new Odysseus chat."}

    @staticmethod
    def _same_place(url: str, src: repos.Source) -> bool:
        head, _, tail = url.partition("/tree/")
        return head.lower() == f"https://github.com/{src.owner}/{src.repo}".lower() and tail.partition("/")[2] == src.path

    # ---- removing --------------------------------------------------------------------------------------
    def _ody_delete(self, kind: str, ody_id: str):
        path = f"/api/mcp/servers/{ody_id}" if kind == "mcp" else f"/api/skills/{ody_id}"
        self.ody.call("DELETE", path, missing_ok=True)

    def remove(self, project: str) -> dict:
        r = next((r for r in self.installed() if r["project"] == project), None)
        if not r:
            raise RuntimeError("That's already removed.")
        self._ody_delete(r["kind"], r["ody_id"])
        if r["folder"]:
            self.workspace.delete(project)
        self._change(drop=project)
        return {"message": f"{r['name']} is removed."}
