"""From a GitHub link to something Odysseus can use: read it, try it sealed off, then install it. Two approvals."""
from __future__ import annotations

import json
import re
import secrets
import threading
from pathlib import Path

from . import repos
from .jobs import Job, Jobs
from .ody_api import OdyApi
from .workspace import RunResult, SealUnavailable, Workspace, seal_args

NET = "This also lets it reach other devices on your home network."
KINDS = {"skill": "a skill for Odysseus", "mcp": "a connector Odysseus can use", "wrap": "a command-line tool Odysseus can run"}
HELLO = "".join(json.dumps(m) + "\n" for m in (
    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "studio", "version": "1"}}},
    {"jsonrpc": "2.0", "method": "notifications/initialized"},
    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})).encode()


TRIAL_WAIT = 20  # seconds a connector gets to say what it can do


def _kinds(tools) -> dict:
    """Which of a connector's tools only read, by its own labels. Unlabeled ones count as changing something."""
    names = [(str(t["name"]), (t.get("annotations") or {}).get("readOnlyHint") is True) for t in tools
             if re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", str(t.get("name")))]
    return {"reads": [n for n, r in names if r], "writes": [n for n, r in names if not r]} if names else {}


class Installer:
    def __init__(self, workspace: Workspace, jobs: Jobs, ody: OdyApi, records: Path, declare=lambda: None):
        self.declare = declare  # tells Odysseus which tools the installed connectors have
        self.workspace, self.jobs, self.ody, self.file = workspace, jobs, ody, records
        self._lock = threading.Lock()
        self._live: set[str] = set()  # projects a card or a running job still needs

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
        """Clears up what an earlier trial or install left behind, wherever it got stuck."""
        for r in self._load():
            if r["kind"] == "trial" and r["project"] not in self._live:
                self._undo(r["project"])

    def _undo(self, project: str):
        """Takes a project out of Odysseus and the workspace. What can't be reached now stays on record for the next sweep."""
        self._live.discard(project)
        r = next((r for r in self._load() if r["project"] == project), {})
        done = True
        steps = [lambda: self._forget(project, r.get("ody_id"))] if r.get("installing") else []
        for step in [*steps, lambda: self.workspace.delete(project)]:
            try:
                step()
            except Exception:  # noqa: BLE001 - the original problem is what the owner needs to see
                done = False
        if done:
            self._change(drop=project)

    def _forget(self, project: str, skill: str | None):
        """Removes whatever carries this project's id from Odysseus, even if Odysseus never said what it was called."""
        for s in self.ody.call("GET", "/api/mcp/servers"):
            if project in s["args"]:
                self.ody.call("DELETE", f"/api/mcp/servers/{s['id']}", missing_ok=True)
        for s in self.ody.call("GET", "/api/skills")["skills"]:
            if s["name"] == skill or project in (s.get("tags") or []):
                self.ody.call("DELETE", f"/api/skills/{s['name']}", missing_ok=True)

    # ---- adding ------------------------------------------------------------------------------------
    def read(self, url: str) -> Job:
        """Reads the repo and puts up the first card. Raises RepoError with the reason if it can't be used."""
        src = repos.resolve(url)
        tar = repos.download(src)
        found, skipped = repos.find(src, tar)
        have = {r["source"] for r in self.installed()}
        tools = [p for p in found if p.source.url not in have]
        if not tools:
            raise repos.RepoError("This version is already installed.")
        threading.Thread(target=self.sweep, daemon=True).start()
        if len(found) > 1:
            return self._choose(src, tar, tools, skipped, len(found) - len(tools))
        p, = tools
        tar = self._part(src, p, tar)
        project = self._project(p)
        about = f"{p.name}: {KINDS[p.kind]}\n{p.summary or 'The repo has no description.'}\n\n{self._origin(p.source)}"
        if p.kind == "skill":  # nothing to try: its instructions and files are what there is to check
            return self._offer(p, project, tar, about, "")
        steps = "\n".join("  " + s for s in p.setup) or "  nothing"
        trial = (f"{about}\nTrying it runs its code sealed off: it can't see your files or keys.\n"
                 f"Setup it will run:\n{steps}\n"
                 + (f"Setup needs the internet. {NET}\n" if p.setup else "It gets no internet.\n"))
        return self.jobs.propose("trial", f"Try {p.name}", trial, lambda _j: self._try(p, project, tar, about))

    @staticmethod
    def _project(p) -> str:
        return f"{p.name[:40].strip('-')}-{p.source.sha[:7]}-{secrets.token_hex(2)}"

    @staticmethod
    def _part(src, p, tar) -> bytes:
        """A skill gets its own folder only."""
        return repos.part(tar, p.source.path[len(src.path):].strip("/")) if p.kind == "skill" else tar

    @staticmethod
    def _origin(src) -> str:
        return f"From: {src.url}\nLicense: {src.license or 'none found, so you may not have permission to use this'}\n"

    # ---- several at once -----------------------------------------------------------------------------
    def _choose(self, src, tar, tools, skipped, have) -> Job:
        """One card for a repo with several tools. Skills are installed from it. Anything with code to start is tried first,
        and what worked comes back on one more card."""
        runs = [p for p in tools if p.kind != "skill"]
        text = f"{src.about or 'The repo has no description.'}\n\n{self._origin(src)}"
        if have:
            text += f"\nAlready installed: {have}\n"
        if skipped:
            text += "\nCan't be used:\n" + "\n".join("- " + s for s in skipped) + "\n"
        sealed = [p for p in tools if p.kind != "skill" or p.files]
        if sealed:
            try:
                self.workspace.need()
            except SealUnavailable:
                text += (f"\nThe sealed workspace isn't set up, and {len(sealed)} of these {len(tools)} need it. Press Set up on the "
                         "Studio page first. Without it only skills that are just instructions can be installed.\n")
        if len(runs) < len(tools):
            text += "\nOdysseus will follow the instructions of every skill you install. Open one to read them.\n"
        if runs:
            text += ("\nConnectors and command-line tools are tried first, sealed off: they can't see your files or keys. Their setup "
                     f"needs the internet. {NET} You then approve the ones that worked on one more card.\n")

        def choice(p):
            if p.kind == "skill":
                what = "\n\nFiles it brings, which stay in the sealed workspace:\n" + "\n".join("- " + f for f in p.files) if p.files else ""
                return {"name": p.name, "about": f"skill. {p.summary}", "text": f"{p.source.url}{what}\n\n{p.skill_md}"}
            return {"name": p.name, "about": f"{'connector' if p.kind == 'mcp' else 'command-line tool'}. {p.summary}",
                    "text": p.source.url + "\n\nSetup it will run:\n" + ("\n".join("  " + s for s in p.setup) or "  nothing")}

        def go(job):
            ready = []

            def one(p):
                mine, project = self._part(src, p, tar), self._project(p)
                if p.kind == "skill":
                    self._install(p, project, mine, None)
                else:
                    ready.append((p, project, mine, *self._trial(p, project, mine)))
            wanted = [tools[i] for i in (range(len(tools)) if job.picked is None else job.picked)]
            result = self._each(job, wanted, one, "installed")
            if ready:
                result["next"] = self._offer_all(src, ready).id
                result["message"] += "\nCheck the next card to install what was tried."
            return result
        return self.jobs.propose("install_many", f"Install tools from {src.owner}/{src.repo}", text, go, choices=[choice(p) for p in tools])

    def _offer_all(self, src, ready) -> Job:
        def go(job):
            wanted = ready if job.picked is None else [ready[i] for i in job.picked]
            for t in ready:
                if t not in wanted:
                    self._undo(t[1])

            def one(t):
                p, project, tar, tools, _out = t
                self._install(p, project, tar, repos.draft_skill(p, project), tools)
            try:
                result = self._each(job, wanted, one, "installed", name=lambda t: t[0].name)
            finally:
                for t in wanted:  # any it never got to
                    if t[1] in self._live:
                        self._undo(t[1])
            if any(r["project"] == t[1] and r["kind"] == "mcp" for r in self.installed() for t in wanted):
                self.declare()  # once, because Odysseus restarts for it
            return result
        text = (f"These started and answered.\n\n{self._origin(src)}\nThey get no internet, so tools that go online won't work. Odysseus "
                "restarts once to add connectors.\n\nOnce installed, Odysseus can use the tools a connector calls read-only in any chat "
                "without asking you. The others work only when your message names them.\n")
        return self.jobs.propose(
            "install_many", f"Install what worked from {src.owner}/{src.repo}", text, go,
            cancel=lambda: [self._undo(t[1]) for t in ready],
            choices=[{"name": p.name, "about": "connector" if p.kind == "mcp" else "command-line tool",
                      "text": out[-4000:] + (f"\n\nInstructions Odysseus will follow:\n\n{repos.draft_skill(p, project)}" if p.kind == "wrap" else "")}
                     for p, project, _tar, _tools, out in ready])

    def _each(self, job, items, one, verb, name=lambda p: p.name) -> dict:
        """Does them one by one. One that fails doesn't stop the others, unless Odysseus itself has gone."""
        self.ody.call("GET", "/api/skills")  # stopped or signed out: says so before anything is changed
        done, failed = [], {}  # reason -> names, so one problem is told once
        for n, item in enumerate(items):
            job.result = {"message": f"{n + 1} of {len(items)}: {name(item)}…"}
            try:
                one(item)
                done.append(name(item))
            except Exception as e:  # noqa: BLE001 - listed on the card
                failed.setdefault(str(e)[:600], []).append(name(item))
                try:
                    self.ody.call("GET", "/api/skills")
                except Exception as gone:  # noqa: BLE001
                    failed.setdefault(f"Not started. {gone}", []).extend(name(i) for i in items[n + 1:])
                    break
        why = "\n".join(f"- {', '.join(names)}: {reason}" for reason, names in failed.items() if names)
        if not done:
            raise RuntimeError("Nothing was " + verb + ".\n" + why)
        return {"message": f"Finished {len(done)} of {len(items)}: {', '.join(done)}." + ("\nDidn't work:\n" + why if why else "")}

    def _need(self, r: RunResult, what: str) -> RunResult:
        if r.code:
            raise RuntimeError(f"{what} {'took too long' if r.timed_out else 'failed'}.\n\n{r.out[-3000:]}")
        return r

    def _try(self, p, project, tar, about) -> dict:
        tools, out = self._trial(p, project, tar)
        job = self._offer(p, project, tar, about, out, tools)
        return {"message": "It ran. Check the result, then approve or decline installing it.", "next": job.id}

    def _trial(self, p, project, tar) -> tuple[list, str]:
        self.workspace.need()  # before anything is on record, because undoing it needs the workspace too
        self._begin(project)
        try:
            self._unpack(project, tar)
            tools, out = [], ""
            if p.setup:
                self._need(self.workspace.run(project, ["sh", "-c", " && ".join(p.setup)], net=True, seconds=900), "Setup")
            if p.kind == "mcp":
                tools, out = self._hello(project, p.command)
            elif p.kind == "wrap":
                r = self.workspace.run(project, [*p.command, "--help"], seconds=60)
                if r.code in (126, 127):
                    self._need(r, "Starting it")
                out = r.out + (f"\n(it ended with code {r.code})" if r.code else "")
            return tools, out
        except Exception:
            self._undo(project)
            raise

    def _begin(self, project):
        self._live.add(project)
        self._change(add={"project": project, "kind": "trial", "source": ""})

    def _unpack(self, project, tar):
        self._need(self.workspace.run(project, ["tar", "-xf", "-", "-C", "/work"], stdin=tar), "Unpacking")

    def _hello(self, project, command) -> tuple[list, str]:
        """Asks a connector for its tools. One that doesn't answer here wouldn't answer Odysseus either."""
        # The pause keeps its input open: many servers quit as soon as that closes, before answering.
        talk = ["sh", "-c", f'(cat; sleep {TRIAL_WAIT}) | timeout {TRIAL_WAIT + 5} "$@"', "sh", *command]
        r = self.workspace.run(project, talk, seconds=TRIAL_WAIT + 15, stdin=HELLO)
        for line in r.out.splitlines():
            try:
                tools = json.loads(line)["result"]["tools"]
                return tools, "Its tools:\n" + "\n".join(f"- {t['name']}: {' '.join(str(t.get('description') or '').split())[:300]}" for t in tools)
            except (ValueError, KeyError, TypeError):
                continue
        raise RuntimeError("The connector started but didn't answer, so it can't be installed."
                           + " Connectors that need the internet to start don't work in Studio yet."
                           + f"\n\n{r.out[-3000:]}")

    def _offer(self, p, project, tar, about, out, tools=()) -> Job:
        text = about
        if p.kind == "mcp":
            text += ("\nIt gets no internet, so tools that go online won't work. Odysseus restarts once to add it.\n"
                     "\nOnce it's installed, Odysseus can use the tools it calls read-only in any chat without asking you. "
                     "The others work only when your message names them.\n")
        elif p.kind == "skill":
            if p.files:
                text += ("\nIt also brings these files. They stay in the sealed workspace; Odysseus can read and run them "
                         "there. Open the link above to check them:\n" + "\n".join("- " + f for f in p.files) + "\n")
            text += f"\nThe instructions Odysseus would follow:\n\n{p.skill_md}\n"
        if out:
            text += f"\nWhat it printed when tried:\n\n{out[-4000:]}\n"
        return self.jobs.propose(
            "install", f"Install {p.name}", text, lambda j: self._install_one(p, project, tar, j.edit, tools),
            edit=repos.draft_skill(p, project) if p.kind == "wrap" else None,
            cancel=(lambda: self._undo(project)) if p.kind != "skill" else None)

    def _install_one(self, p, project, tar, edited, tools) -> dict:
        self._install(p, project, tar, edited, tools)
        if p.kind == "mcp":
            self.declare()
        return {"message": f"{p.name} is installed. Ask for it in a new Odysseus chat."}

    def _install(self, p, project, tar, edited, tools=()):
        has_folder = p.kind != "skill" or bool(p.files)
        if has_folder:
            self.workspace.need()
        if p.kind == "skill":
            self._begin(project)
        self._change(drop=project, add={"project": project, "kind": "trial", "source": "", "installing": True})
        try:
            if p.kind == "mcp":
                args = seal_args(project, p.command, seconds=0)
                r = self.ody.call("POST", "/api/mcp/servers", form={
                    "name": p.name, "transport": "stdio", "command": args[0], "args": json.dumps(args[1:])}, wait=120)
                ody_id = r["id"]
                if not r.get("connected"):
                    raise RuntimeError(f"Odysseus couldn't connect to it: {r.get('error') or r.get('status')}")
            else:
                # Only the instructions go to Odysseus. Every other file stays in the seal.
                text = edited if p.kind == "wrap" else p.skill_md
                if p.files:
                    self._unpack(project, tar)
                    text += (f"\n\n## Its files\nThis skill's files are in the Studio project `{project}`. Read and run them only "
                             f"with the tool `studio_run`, for example with the command `ls`.\n")
                # The tag finds it again if Odysseus stops before telling us its name; after that the name does.
                ody_id = self.ody.call("POST", "/api/skills/add", {
                    "name": p.name, "description": p.summary or f"Use {p.name}", "tags": [project], "status": "draft"})["skill"]["name"]
                self._change(drop=project, add={"project": project, "kind": "trial", "source": "", "installing": True, "ody_id": ody_id})
                self.ody.call("POST", f"/api/skills/{ody_id}/markdown", {"markdown": text})
                self.ody.call("PUT", f"/api/skills/{ody_id}", {"status": "published", "tags": [project]})
            old = [r for r in self.installed() if self._same_place(r["source"], p.source)]
            self._change(drop=project, add={
                "project": project, "kind": p.kind, "name": p.name, "source": p.source.url, "sha": p.source.sha,
                "ody_id": ody_id, "folder": has_folder, **_kinds(tools)})
            self._live.discard(project)
        except Exception:
            self._undo(project)
            raise
        for r in old:  # the older version goes only after this one works
            self._remove(r)

    @staticmethod
    def _same_place(url: str, src: repos.Source) -> bool:
        head, _, tail = url.partition("/tree/")
        return head.lower() == f"https://github.com/{src.owner}/{src.repo}".lower() and tail.partition("/")[2] == src.path

    # ---- removing --------------------------------------------------------------------------------------
    def _ody_delete(self, kind: str, ody_id: str):
        path = f"/api/mcp/servers/{ody_id}" if kind == "mcp" else f"/api/skills/{ody_id}"
        self.ody.call("DELETE", path, missing_ok=True)

    def _remove(self, r: dict):
        self._ody_delete(r["kind"], r["ody_id"])
        if r["folder"]:
            self.workspace.delete(r["project"])
        self._change(drop=r["project"])

    def remove(self, project: str) -> dict:
        r = next((r for r in self.installed() if r["project"] == project), None)
        if not r:
            raise RuntimeError("That's already removed.")
        self._remove(r)
        if r["kind"] == "mcp":
            self.declare()
        return {"message": f"{r['name']} is removed."}
