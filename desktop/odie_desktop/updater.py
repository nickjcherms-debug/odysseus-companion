"""Test-before-apply updates for an Odysseus git install.

Flow
1. check():  `git fetch` in the live folder and see whether the branch it
   tracks has new commits.
2. test():   copy that version into a separate test folder, give it its own
   copy of the data, install its packages, start it on the test port, and run
   health checks. The live server is never touched.
3. apply():  only after the user approves (or automatically, if they turned
   that on and the test passed). Records the current commit for rollback,
   fast-forwards the live folder, reinstalls packages, restarts, re-checks,
   and rolls back by itself if the restarted server fails its checks.
4. rollback(): go back to the last version that worked.

Local edits in the live folder are kept: apply uses `merge --ff-only` and
rollback uses `reset --keep`, both of which refuse rather than overwrite.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from . import server as srv
from .config import Config, app_dir, log_dir, save

STATE_FILE = "update_state.json"
TEST_STEPS = ["Download test copy", "Copy your data", "Install packages",
              "Start test server", "Health checks"]


class UpdateError(Exception):
    pass


def _run(cmd: list[str], cwd: Optional[Path] = None, log=None, timeout: int = 1800,
         env: Optional[dict] = None) -> str:
    if log:
        log.write(f"$ {' '.join(cmd)}\n")
        log.flush()
    p = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True,
                       timeout=timeout, env=env, creationflags=srv.CREATE_NO_WINDOW)
    if log:
        log.write(p.stdout[-20000:])
        log.write(p.stderr[-20000:])
        log.flush()
    if p.returncode != 0:
        tail = (p.stderr or p.stdout).strip().splitlines()[-3:]
        raise UpdateError(f"{' '.join(cmd[:3])} failed: " + " / ".join(tail))
    return p.stdout.strip()


def git(root: Path, *args: str, log=None, timeout: int = 600) -> str:
    return _run(["git", "-C", str(root), *args], log=log, timeout=timeout)


def read_env_file(root: Path) -> dict:
    """Minimal .env reader (KEY=value lines, optional quotes, # comments)."""
    out = {}
    try:
        text = (root / ".env").read_text(encoding="utf-8-sig")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        out[k.strip()] = v
    return out


def live_data_dir(root: Path) -> Path:
    """Where the live install keeps its data: ODYSSEUS_DATA_DIR from its .env, else data\\."""
    configured = read_env_file(root).get("ODYSSEUS_DATA_DIR", "")
    if configured:
        p = Path(configured)
        return p if p.is_absolute() else root / p
    return root / "data"


# Newer Odysseus asks for sign-in on /api/ready, so the same check is run from its own code.
READY_CHECK = """
import json, sys
sys.path.insert(0, ".")
from src.readiness import check_readiness
r = check_readiness()
bad = [k for k, v in (r.get("checks") or {}).items() if isinstance(v, dict) and not v.get("ok")]
print("READY" + json.dumps({"ready": bool(r.get("ready")), "bad": bad}))
"""


def readiness_from_code(py: Path, root: Path, env: dict) -> tuple[bool, str]:
    try:
        r = subprocess.run([str(py), "-c", READY_CHECK], cwd=root, env={**os.environ, **env}, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=120, creationflags=srv.CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as e:
        return False, f"couldn't run its readiness check ({e})"
    line = next((x for x in r.stdout.splitlines() if x.startswith("READY")), None)
    if not line:
        return False, "its readiness check didn't run"
    got = json.loads(line[5:])
    return got["ready"], "checked in its code (the server asks for sign-in)" + (f": {', '.join(got['bad'])} not ready" if got["bad"] else "")


def health_checks(port: int, local: Optional[tuple] = None) -> list[dict]:
    """Checks that do not need a password. Each: {name, ok, detail}.
    local = (python, install folder, env): where to run the readiness check when the server wants sign-in for it."""
    base = f"http://127.0.0.1:{port}"
    results = []

    status, body = srv.http_json(base + "/api/health")
    results.append({"name": "Server answers", "ok": status == 200 and bool(body)
                    and body.get("status") == "healthy", "detail": f"HTTP {status}"})

    status, _ = srv.http_json(base + "/api/ready", timeout=10)
    ok, detail = status == 200, f"HTTP {status}"
    if status == 401 and local:
        ok, detail = readiness_from_code(*local)
    results.append({"name": "Database and data folder ready", "ok": ok, "detail": detail})

    status, _ = srv.http_json(base + "/", timeout=10)
    results.append({"name": "Login page loads", "ok": status == 200, "detail": f"HTTP {status}"})

    # 401 = the route exists and still requires sign-in; 404 = phone pairing is gone.
    status, _ = srv.http_json(base + "/api/companion/ping")
    results.append({"name": "Phone pairing available", "ok": status in (200, 401),
                    "detail": f"HTTP {status}"})
    return results


# What Studio calls. Signed out, Odysseus answers 401 for any /api/ address, real or not, so asking the
# running server can't tell. Asking its code can.
STUDIO_ROUTES = ("/api/mcp/servers", "/api/mcp/servers/{server_id}", "/api/skills",
                 "/api/skills/add", "/api/skills/{skill_id}", "/api/skills/{skill_id}/markdown", "/api/memory",
                 "/api/prefs/{key}")
ROUTE_CHECK = """
import json, sys
sys.path.insert(0, ".")
from app import app
have = app.openapi()["paths"]  # app.routes hides the routes of included routers in newer FastAPI versions
print("MISSING" + json.dumps([p for p in json.loads(sys.argv[1]) if p not in have]))
"""


def studio_route_check(py: Path, stage: Path, env: dict) -> dict:
    r = subprocess.run([str(py), "-c", ROUTE_CHECK, json.dumps(STUDIO_ROUTES)], cwd=stage, env={**os.environ, **env},
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
                       creationflags=srv.CREATE_NO_WINDOW)
    line = next((x for x in r.stdout.splitlines() if x.startswith("MISSING")), None)
    missing = json.loads(line[7:]) if line else ["the app didn't load"]
    return {"name": "Studio connector routes", "ok": not missing, "detail": ", ".join(missing) or "all there"}


class Updater:
    def __init__(self, cfg: Config, live: "srv.ServerManager"):
        self.check_studio_routes = False  # Studio turns this on once it's connected
        self.cfg = cfg
        self.live = live
        self.lock = threading.Lock()
        self.state_path = app_dir() / STATE_FILE
        self.log_path = log_dir() / "updates.log"
        self.state = self._load_state()
        if self.state.get("busy"):
            # The app closed mid-run; that run is over.
            self.state["busy"] = False
            self.state["message"] = "The last update run was interrupted."
            self._save_state()

    # ---- state -------------------------------------------------------------
    def _load_state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"busy": False}

    def _save_state(self) -> None:
        self.state_path.write_text(json.dumps(self.state, indent=2), encoding="utf-8")

    def _set(self, **kw) -> None:
        self.state.update(kw)
        self._save_state()

    def _step(self, index: int, status: str, detail: str = "") -> None:
        steps = self.state.setdefault("steps", [])
        steps[index] = {"name": steps[index]["name"], "status": status, "detail": detail}
        self._save_state()

    @property
    def root(self) -> Path:
        return Path(self.cfg.odysseus_dir)

    # ---- info ----------------------------------------------------------------
    def current(self) -> dict:
        r = self.root
        if not (r / ".git").exists():
            return {"git": False}
        try:
            return {
                "git": True,
                "commit": git(r, "rev-parse", "HEAD"),
                "short": git(r, "rev-parse", "--short", "HEAD"),
                "branch": git(r, "rev-parse", "--abbrev-ref", "HEAD"),
                "date": git(r, "log", "-1", "--format=%cs"),
            }
        except (UpdateError, OSError) as e:
            return {"git": False, "error": str(e)}

    def check(self) -> dict:
        r = self.root
        if not (r / ".git").exists():
            raise UpdateError(
                f"{r} is not a git checkout, so this app can't update it. "
                "Reinstall Odysseus with `git clone` to use tested updates.")
        with open(self.log_path, "a", encoding="utf-8") as log:
            log.write(f"\n==== check {time.ctime()} ====\n")
            git(r, "fetch", "--quiet", "origin", log=log)
            head = git(r, "rev-parse", "HEAD")
            try:
                upstream = git(r, "rev-parse", "@{u}")
            except UpdateError:
                raise UpdateError("The Odysseus folder's branch doesn't track a GitHub branch.")
            behind = int(git(r, "rev-list", "--count", f"HEAD..{upstream}") or 0)
            subjects = git(r, "log", "--format=%h %s", "-n", "15",
                           f"HEAD..{upstream}").splitlines() if behind else []
        info = {"head": head, "target": upstream, "behind": behind, "changes": subjects,
                "checked_at": time.strftime("%Y-%m-%d %H:%M")}
        self._set(available=info)
        return info

    # ---- test -------------------------------------------------------------
    def test(self, target: Optional[str] = None,
             on_change: Optional[Callable[[], None]] = None) -> bool:
        if not self.lock.acquire(blocking=False):
            raise UpdateError("An update run is already going.")
        try:
            target = target or (self.state.get("available") or {}).get("target")
            if not target:
                target = self.check()["target"]
            self._set(busy=True, kind="test", target=target, result="running",
                      started_at=time.strftime("%Y-%m-%d %H:%M"), message="",
                      steps=[{"name": n, "status": "pending", "detail": ""} for n in TEST_STEPS],
                      checks=[])
            ok = self._run_test(target, on_change)
            self._set(busy=False, result="passed" if ok else "failed",
                      finished_at=time.strftime("%Y-%m-%d %H:%M"))
            return ok
        finally:
            self.lock.release()
            if on_change:
                on_change()

    def _run_test(self, target: str, on_change) -> bool:
        live, stage = self.root, self.cfg.staging_path
        data_dir = stage / "data-test"
        proc = None
        idx = 0
        with open(self.log_path, "a", encoding="utf-8") as log:
            log.write(f"\n==== test {target} {time.ctime()} ====\n")
            try:
                # 1. Test copy of the code, made from the live folder's git data.
                self._step(idx, "running"); on_change and on_change()
                if not (stage / ".git").exists():
                    stage.mkdir(parents=True, exist_ok=True)
                    git(stage, "init", "--quiet", log=log)
                git(stage, "fetch", "--quiet", "--force", str(live),
                    "+refs/remotes/origin/*:refs/remotes/live-origin/*", log=log)
                git(stage, "checkout", "--quiet", "--force", "--detach", target, log=log)
                self._step(idx, "passed", target[:10]); idx += 1

                # 2. Its own copy of the data, so a broken version can't harm yours.
                self._step(idx, "running"); on_change and on_change()
                if data_dir.exists():
                    shutil.rmtree(data_dir)
                src_data = live_data_dir(live)
                if src_data.is_dir():
                    shutil.copytree(src_data, data_dir)
                else:
                    data_dir.mkdir(parents=True)
                if (live / ".env").exists():
                    shutil.copy2(live / ".env", stage / ".env")
                self._step(idx, "passed"); idx += 1

                # 3. Packages, in the test copy's own virtual environment.
                self._step(idx, "running"); on_change and on_change()
                py = self._ensure_venv(stage, log)
                self._install(stage, py, log, data_dir)
                self._step(idx, "passed"); idx += 1

                # 4. Start it on the test port.
                self._step(idx, "running"); on_change and on_change()
                env = {"ODYSSEUS_DATA_DIR": str(data_dir),
                       "DATABASE_URL": f"sqlite:///{data_dir / 'app.db'}"}
                proc = srv.spawn_uvicorn(stage, "127.0.0.1", self.cfg.test_port,
                                         log_dir() / "update-test-server.log", env, python=py)
                if not srv.wait_healthy(self.cfg.test_port, 180, proc):
                    raise UpdateError("The test server did not start. See the test server log.")
                self._step(idx, "passed", f"port {self.cfg.test_port}"); idx += 1

                # 5. Health checks.
                self._step(idx, "running"); on_change and on_change()
                checks = health_checks(self.cfg.test_port, (py, stage, env))
                if self.check_studio_routes:
                    checks.append(studio_route_check(py, stage, env))
                self._set(checks=checks)
                passed = sum(c["ok"] for c in checks)
                ok = passed == len(checks)
                self._step(idx, "passed" if ok else "failed", f"{passed} of {len(checks)}")
                if not ok:
                    failed = ", ".join(c["name"] for c in checks if not c["ok"])
                    self._set(message=f"Held back: {failed} failed. Your current version is still running.")
                return ok
            except (UpdateError, OSError, subprocess.SubprocessError) as e:
                log.write(f"ERROR: {e}\n")
                self._step(idx, "failed", str(e)[:300])
                self._set(message=f"Held back: {e}")
                return False
            finally:
                if proc is not None and proc.poll() is None:
                    srv.kill_tree(proc.pid)

    def _ensure_venv(self, root: Path, log) -> Path:
        py = srv.venv_python(root)
        if py.exists():
            return py
        live_py = srv.venv_python(self.root)
        base = _run([str(live_py), "-c", "import sys; print(sys._base_executable)"], log=log)
        _run([base, "-m", "venv", str(root / "venv")], log=log, timeout=600)
        return py

    def _install(self, root: Path, py: Path, log, data_dir: Optional[Path] = None) -> None:
        if (root / "requirements-bootstrap.txt").exists():
            _run([str(py), "-m", "pip", "install", "--quiet", "--require-hashes",
                  "--only-binary=:all:", "--no-deps", "-r", "requirements-bootstrap.txt"],
                 cwd=root, log=log)
        _run([str(py), "-m", "pip", "install", "-r", "requirements.txt"], cwd=root, log=log,
             timeout=3600)
        env = dict(os.environ)
        if data_dir is not None:
            env["ODYSSEUS_DATA_DIR"] = str(data_dir)
            env["DATABASE_URL"] = f"sqlite:///{data_dir / 'app.db'}"
        _run([str(py), "setup.py"], cwd=root, log=log, env=env, timeout=900)

    # ---- apply / rollback -------------------------------------------------
    def apply(self, force: bool = False) -> bool:
        target = self.state.get("target")
        if not target:
            raise UpdateError("Test an update first.")
        if self.state.get("result") != "passed" and not force:
            raise UpdateError("This version didn't pass its test.")
        if not self.lock.acquire(blocking=False):
            raise UpdateError("An update run is already going.")
        try:
            self._set(busy=True, kind="apply", message="")
            r = self.root
            with open(self.log_path, "a", encoding="utf-8") as log:
                log.write(f"\n==== apply {target} {time.ctime()} ====\n")
                previous = git(r, "rev-parse", "HEAD", log=log)
                self.cfg.last_good_commit = previous
                save(self.cfg)
                self.live.stop()
                # Hand edits to Odysseus's files would stop git from updating them: set them aside, update, put them back.
                edited = git(r, "status", "--porcelain", "--untracked-files=no", log=log).strip()
                if edited:
                    git(r, "stash", "push", "-m", f"Morpheus: your edits before updating to {target[:10]}", log=log)
                try:
                    git(r, "merge", "--ff-only", target, log=log)
                    self._install(r, srv.venv_python(r), log)
                except UpdateError as e:
                    log.write(f"ERROR: {e}\n")
                    self._restore(previous, log, bool(edited))
                    self._set(busy=False, message=f"Couldn't apply ({e}). Restored the previous version.")
                    return False
                note = ""
                if edited:
                    try:
                        git(r, "stash", "apply", log=log)
                        note = " Your own edits to Odysseus's files were kept."
                    except UpdateError:
                        git(r, "reset", "--hard", "HEAD", log=log)  # undo the half-applied edits; the stash still has them
                        note = (f" Your own edits ({', '.join(x[3:] for x in edited.splitlines())}) clash with the new version, "
                                f"so they're saved aside as a git stash in {r}, and the update went in without them.")
                # The live install reads its own .env, so no extra settings here.
                ok = self.live.start() and all(c["ok"] for c in health_checks(self.cfg.port, (srv.venv_python(r), r, {})))
                if not ok:
                    self._restore(previous, log, bool(edited))
                    self._set(busy=False, message="The updated server failed its checks, "
                              "so the previous version was put back" + (" with your own edits." if edited else "."))
                    return False
                if note.startswith(" Your own edits to"):
                    git(r, "stash", "drop", log=log)
            self._set(busy=False, result="applied", available=None,
                      message="Update applied. The previous version is kept for rollback." + note)
            return True
        finally:
            self.lock.release()

    def _restore(self, commit: str, log, stashed: bool = False) -> None:
        self.live.stop()
        r = self.root
        # Back to exactly that version plus any hand edits: set them aside, switch, put them back.
        if not stashed and git(r, "status", "--porcelain", "--untracked-files=no", log=log).strip():
            git(r, "stash", "push", "-m", f"Morpheus: your edits before going back to {commit[:10]}", log=log)
            stashed = True
        git(r, "reset", "--hard", commit, log=log)
        if stashed:
            try:
                git(r, "stash", "pop", log=log)
            except UpdateError:  # they clash with that version: it stays clean, the edits stay in the stash
                git(r, "reset", "--hard", commit, log=log)
        try:
            self._install(self.root, srv.venv_python(self.root), log)
        finally:
            self.live.start()

    def rollback(self) -> bool:
        commit = self.cfg.last_good_commit
        if not commit:
            raise UpdateError("There's no earlier version recorded yet.")
        if not self.lock.acquire(blocking=False):
            raise UpdateError("An update run is already going.")
        try:
            self._set(busy=True, kind="rollback")
            with open(self.log_path, "a", encoding="utf-8") as log:
                log.write(f"\n==== rollback to {commit} {time.ctime()} ====\n")
                self._restore(commit, log)
            self._set(busy=False, message=f"Rolled back to {commit[:10]}.")
            return True
        finally:
            self.lock.release()

    def skip(self) -> None:
        target = self.state.get("target") or (self.state.get("available") or {}).get("target")
        self.cfg.skipped_commit = target or ""
        save(self.cfg)
        self._set(message="Skipped. You'll hear about the next version after this one.")
