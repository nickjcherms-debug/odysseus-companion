"""Start, stop and watch an Odysseus server without a PowerShell window.

This does what launch-windows.ps1 does at start-up (CUDA_PATH, APP_PORT,
`python -m uvicorn app:app`), but as a hidden background process whose output
goes to a log file.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

from .config import Config, app_dir, log_dir

IS_WINDOWS = sys.platform == "win32"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0
CUDA_BASE = Path(r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA")


def venv_python(root: Path) -> Path:
    if IS_WINDOWS:
        return root / "venv" / "Scripts" / "python.exe"
    return root / "venv" / "bin" / "python"


def newest_cuda() -> Optional[str]:
    """Same rule as launch-windows.ps1: the highest vX.Y folder under CUDA_BASE."""
    if not CUDA_BASE.is_dir():
        return None
    best, best_ver = None, (-1, -1)
    for d in CUDA_BASE.iterdir():
        m = re.fullmatch(r"v(\d+)\.(\d+)", d.name)
        if d.is_dir() and m:
            ver = (int(m.group(1)), int(m.group(2)))
            if ver > best_ver:
                best, best_ver = d, ver
    return str(best) if best else None


def http_json(url: str, timeout: float = 3.0) -> tuple[int, Optional[dict]]:
    """GET a URL. Returns (status, json-or-None); status 0 means no answer."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            body = r.read()
            try:
                return r.status, json.loads(body)
            except ValueError:
                return r.status, None
    except urllib.error.HTTPError as e:
        return e.code, None
    except (urllib.error.URLError, OSError, TimeoutError):
        return 0, None


def is_healthy(port: int, host: str = "127.0.0.1") -> bool:
    status, body = http_json(f"http://{host}:{port}/api/health")
    return status == 200 and bool(body) and body.get("status") == "healthy"


def server_env(root: Path, port: int, extra: Optional[dict] = None) -> dict:
    env = dict(os.environ)
    env["APP_PORT"] = str(port)
    env["PYTHONUNBUFFERED"] = "1"
    cuda = newest_cuda()
    if cuda:
        env["CUDA_PATH"] = cuda
    if extra:
        env.update({k: v for k, v in extra.items() if v is not None})
    return env


def spawn_uvicorn(root: Path, host: str, port: int, log_path: Path,
                  extra_env: Optional[dict] = None,
                  python: Optional[Path] = None) -> subprocess.Popen:
    py = python or venv_python(root)
    if not py.exists():
        raise FileNotFoundError(
            f"No virtual environment at {py.parent.parent}. Run launch-windows.ps1 "
            "once in that folder so Odysseus installs itself, then try again."
        )
    log = open(log_path, "ab", buffering=0)
    log.write(f"\n==== start {time.strftime('%Y-%m-%d %H:%M:%S')} on {host}:{port} ====\n".encode())
    return subprocess.Popen(
        [str(py), "-m", "uvicorn", "app:app", "--host", host, "--port", str(port)],
        cwd=str(root),
        env=server_env(root, port, extra_env),
        stdout=log,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        creationflags=CREATE_NO_WINDOW,
    )


def kill_tree(pid: int) -> None:
    if IS_WINDOWS:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                       capture_output=True, creationflags=CREATE_NO_WINDOW)
    else:
        try:
            os.kill(pid, 15)
        except OSError:
            pass


def pid_listening_on(port: int) -> Optional[int]:
    """Find the process holding a TCP port (covers a server started from PowerShell)."""
    if not IS_WINDOWS:
        return None
    out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True,
                         text=True, creationflags=CREATE_NO_WINDOW).stdout
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[3].upper() == "LISTENING" and parts[1].endswith(f":{port}"):
            try:
                return int(parts[4])
            except ValueError:
                pass
    return None


def wait_healthy(port: int, seconds: float, proc: Optional[subprocess.Popen] = None) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if is_healthy(port):
            return True
        if proc is not None and proc.poll() is not None:
            return False
        time.sleep(1.0)
    return False


class ServerManager:
    """The live Odysseus server the user works with."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.proc: Optional[subprocess.Popen] = None
        self.log_path = log_dir() / "odysseus-server.log"
        self.last_error = ""
        self.studio_env: dict = {}  # set by Studio once it's connected
        self._spawned_env: Optional[dict] = None
        self._env_file = app_dir() / "server-env.json"  # Odysseus keeps running when this app closes or updates

    @property
    def root(self) -> Path:
        return Path(self.cfg.odysseus_dir)

    def extra_env(self) -> dict:
        return dict(self.studio_env)

    @property
    def started_env(self) -> Optional[dict]:
        """What the running Odysseus was started with. None if something else started it."""
        if self.proc is not None and self.proc.poll() is None:
            return self._spawned_env
        try:
            was = json.loads(self._env_file.read_text(encoding="utf-8"))
            return was["env"] if was["pid"] and was["pid"] == pid_listening_on(self.cfg.port) else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def status(self) -> dict:
        healthy = is_healthy(self.cfg.port)
        ours = self.proc is not None and self.proc.poll() is None
        return {
            "running": healthy,
            "started_by_app": ours and healthy,
            "starting": ours and not healthy,
            "port": self.cfg.port,
            "bind": self.cfg.bind_host,
            "error": self.last_error,
            "log": str(self.log_path),
        }

    def wait_running(self) -> bool:
        return wait_healthy(self.cfg.port, 300)

    def start(self, wait: float = 120) -> bool:
        self.last_error = ""
        if is_healthy(self.cfg.port):
            return True
        env = self.extra_env()
        try:
            self._spawned_env = env
            self.proc = spawn_uvicorn(self.root, self.cfg.bind_host, self.cfg.port,
                                      self.log_path, env)
        except Exception as e:  # noqa: BLE001 - shown to the user
            self.last_error = str(e)
            return False
        ok = wait_healthy(self.cfg.port, wait, self.proc)
        if not ok:
            self.last_error = "Odysseus did not start. Open the log for details."
        else:
            self._env_file.write_text(json.dumps({"pid": pid_listening_on(self.cfg.port), "env": env}), encoding="utf-8")
        return ok

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            kill_tree(self.proc.pid)
            try:
                self.proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                pass
        else:
            pid = pid_listening_on(self.cfg.port)
            if pid:
                kill_tree(pid)
        self.proc = None
        for _ in range(20):
            if not is_healthy(self.cfg.port):
                break
            time.sleep(0.5)

    def restart(self) -> bool:
        self.stop()
        return self.start()
