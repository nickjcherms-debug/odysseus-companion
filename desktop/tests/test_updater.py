"""End-to-end test of start/stop and test-before-apply updates against a fake
Odysseus git repo (a tiny Starlette app with the same health routes).

Run:  python -m pytest -q desktop/tests
Needs network once to pip-install uvicorn + starlette into throwaway venvs.
"""
import os
import socket
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

GOOD_APP = textwrap.dedent('''
    import os
    from starlette.applications import Starlette
    from starlette.responses import HTMLResponse, JSONResponse
    from starlette.routing import Route

    def data_dir():
        return os.environ.get("ODYSSEUS_DATA_DIR", "data")

    async def health(r): return JSONResponse({"status": "healthy", "timestamp": "t"})
    async def ready(r):
        return JSONResponse({"ok": True}) if os.path.isdir(data_dir()) else JSONResponse({}, status_code=503)
    async def index(r): return HTMLResponse("login")
    async def ping(r): return JSONResponse({"detail": "Not authenticated"}, status_code=401)

    ROUTES = [Route("/api/health", health), Route("/api/ready", ready), Route("/", index),
              Route("/api/companion/ping", ping)]
    app = Starlette(routes=ROUTES)
''')
# A "broken" release: phone pairing route removed.
BAD_APP = GOOD_APP.replace('Route("/api/companion/ping", ping)', 'Route("/moved", ping)')
# Newer Odysseus: /api/ready needs sign-in, so the updater asks the code itself (src/readiness.py).
SIGNED_IN_READY_APP = GOOD_APP.replace('Route("/api/ready", ready)', 'Route("/api/ready", ping)')
READINESS = textwrap.dedent('''
    import os
    def check_readiness():
        d = os.environ.get("ODYSSEUS_DATA_DIR", "data")
        ok = os.path.isdir(d)
        return {"ready": ok, "checks": {"data_dir": {"ok": ok}, "database": {"ok": ok}}}
''')
assert BAD_APP != GOOD_APP


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def sh(*args, cwd=None):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


def commit(repo, msg):
    sh("git", "add", "-A", cwd=repo)
    sh("git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", msg, cwd=repo)


@pytest.fixture()
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    origin = tmp_path / "origin.git"
    sh("git", "init", "-q", "--bare", "-b", "dev", str(origin))
    work = tmp_path / "work"
    sh("git", "clone", "-q", str(origin), str(work))
    sh("git", "checkout", "-q", "-b", "dev", cwd=work)
    (work / "app.py").write_text(GOOD_APP)
    (work / "requirements.txt").write_text("uvicorn\nstarlette\n")
    (work / "setup.py").write_text(
        "import os\nos.makedirs(os.environ.get('ODYSSEUS_DATA_DIR', 'data'), exist_ok=True)\n")
    (work / ".gitignore").write_text("venv/\ndata/\n.env\n")
    commit(work, "v1")
    sh("git", "push", "-q", "-u", "origin", "dev", cwd=work)

    live = tmp_path / "odysseus"
    sh("git", "clone", "-q", "-b", "dev", str(origin), str(live))
    sh(sys.executable, "-m", "venv", str(live / "venv"))
    from odie_desktop import server as srv
    sh(str(srv.venv_python(live)), "-m", "pip", "install", "-q", "uvicorn", "starlette")
    (live / "data").mkdir()
    (live / "data" / "app.db").write_text("live data")
    (live / ".env").write_text("SOME_SETTING=1\n")

    from odie_desktop.config import Config
    cfg = Config(odysseus_dir=str(live), port=free_port(), test_port=free_port())
    return {"origin": origin, "work": work, "live": live, "cfg": cfg}


def test_start_stop_and_updates(world):
    from odie_desktop import server as srv
    from odie_desktop.server import ServerManager
    from odie_desktop.updater import Updater, UpdateError, git

    cfg, live, work = world["cfg"], world["live"], world["work"]
    server = ServerManager(cfg)
    assert server.start(wait=60), server.last_error
    assert server.status()["running"]
    up = Updater(cfg, server)
    first = up.current()["commit"]

    # Nothing new yet.
    assert up.check()["behind"] == 0

    # A good release appears on GitHub.
    (work / "app.py").write_text(GOOD_APP + "\n# v2\n")
    commit(work, "v2 good")
    sh("git", "push", "-q", "origin", "dev", cwd=work)
    info = up.check()
    assert info["behind"] == 1 and "v2 good" in info["changes"][0]

    assert up.test() is True, up.state
    assert [s["status"] for s in up.state["steps"]] == ["passed"] * 5
    # The test copy got its own data, and the live server never stopped.
    assert (cfg.staging_path / "data-test" / "app.db").read_text() == "live data"
    assert srv.is_healthy(cfg.port)
    assert up.current()["commit"] == first

    assert up.apply() is True, up.state
    assert up.current()["commit"] == info["target"]
    assert cfg.last_good_commit == first
    assert srv.is_healthy(cfg.port)

    # Odysseus starts asking for sign-in on /api/ready: the check runs its readiness code instead.
    (work / "app.py").write_text(SIGNED_IN_READY_APP)
    (work / "src").mkdir()
    (work / "src" / "readiness.py").write_text(READINESS)
    commit(work, "v2b ready needs sign-in")
    sh("git", "push", "-q", "origin", "dev", cwd=work)
    signed = up.check()
    assert up.test(signed["target"]) is True, up.state
    ready = next(c for c in up.state["checks"] if c["name"] == "Database and data folder ready")
    assert ready["ok"] and "sign-in" in ready["detail"]
    # Someone edited the live app.py by hand: the update still goes in, and the edit is kept.
    (live / "app.py").write_text("# my own note\n" + (live / "app.py").read_text())
    assert up.apply() is True, up.state
    assert up.current()["commit"] == signed["target"]
    assert (live / "app.py").read_text().startswith("# my own note\n")
    assert "kept" in up.state["message"]
    assert git(live, "stash", "list") == ""

    # A broken release: held back, live untouched.
    (work / "app.py").write_text(BAD_APP)
    commit(work, "v3 broken")
    sh("git", "push", "-q", "origin", "dev", cwd=work)
    bad = up.check()
    assert up.test(bad["target"]) is False
    assert up.state["result"] == "failed"
    assert any(not c["ok"] and c["name"] == "Phone pairing available" for c in up.state["checks"])
    with pytest.raises(UpdateError):
        up.apply()
    assert up.current()["commit"] == signed["target"]

    # Forcing it: the post-apply check fails, so the previous version comes back, hand edit included.
    assert up.apply(force=True) is False
    assert up.current()["commit"] == signed["target"]
    assert (live / "app.py").read_text().startswith("# my own note\n")
    assert srv.is_healthy(cfg.port)

    # Rollback to the version before the last successful apply.
    cfg.last_good_commit = first
    assert up.rollback() is True
    assert git(live, "rev-parse", "HEAD") == first
    assert srv.is_healthy(cfg.port)

    # A hand edit that clashes with the update: the update goes in, the edit is saved aside as a git stash.
    (live / "app.py").write_text(GOOD_APP.replace('Route("/api/ready", ready)', 'Route("/api/ready",  ready)'))
    assert up.test(signed["target"]) is True, up.state
    assert up.apply() is True, up.state
    assert (live / "app.py").read_text() == SIGNED_IN_READY_APP
    assert "saved aside" in up.state["message"]
    assert "your edits" in git(live, "stash", "list")

    server.stop()
    assert not srv.is_healthy(cfg.port)


def test_read_env_and_data_dir(tmp_path):
    from odie_desktop.updater import live_data_dir, read_env_file
    (tmp_path / ".env").write_text('# c\nODYSSEUS_DATA_DIR="store"\nX = y\n', encoding="utf-8")
    assert read_env_file(tmp_path)["X"] == "y"
    assert live_data_dir(tmp_path) == tmp_path / "store"
    (tmp_path / ".env").write_text("", encoding="utf-8")
    assert live_data_dir(tmp_path) == tmp_path / "data"


def test_studio_route_check_names_what_is_gone(tmp_path):
    from odie_desktop.updater import STUDIO_ROUTES, studio_route_check
    app = "class App:\n    def openapi(self): return {'paths': dict.fromkeys(%r)}\napp = App()\n"
    (tmp_path / "app.py").write_text(app % (STUDIO_ROUTES,))
    assert studio_route_check(Path(sys.executable), tmp_path, {})["ok"]
    (tmp_path / "app.py").write_text(app % (STUDIO_ROUTES[1:],))
    got = studio_route_check(Path(sys.executable), tmp_path, {})
    assert not got["ok"] and got["detail"] == "/api/mcp/servers"
    (tmp_path / "app.py").write_text("raise RuntimeError('broken release')")
    assert not studio_route_check(Path(sys.executable), tmp_path, {})["ok"]
