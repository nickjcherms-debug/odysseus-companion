"""The Studio workspace: a separate Linux (WSL2) named OdieStudio where code from GitHub runs sealed off.

Windows drives and Windows programs are switched off in it, and guest/studio-seal seals every run again.
If the seal can't be established, nothing runs: there is no unsealed way through this file."""
from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

DISTRO = "OdieStudio"
SEAL = "/usr/local/bin/studio-seal"
GUEST = (Path(sys._MEIPASS) / "studio" / "guest" if getattr(sys, "frozen", False)
         else Path(__file__).parent / "guest") / "studio-seal"
# From https://releases.ubuntu.com/noble/SHA256SUMS, 2026-12-26.
IMAGE_URL = "https://releases.ubuntu.com/noble/ubuntu-24.04.5-wsl-amd64.wsl"
IMAGE_SHA256 = "bb415d824822c4b878125729af451a5d18fb13d1cf5cbed9a7393ad64ac6039e"
KEEP = 20_000  # characters of output kept, from the end
NO_WSL = ("Windows' Linux support isn't installed. Open Terminal as administrator, run "
          "wsl --install --no-distribution, restart the PC, then press Set up again.")
INSTALLING_WSL = ("Windows is installing its Linux support in another window. When that window says it's done, restart the PC, "
                  "then come back here and press Set up again.")
NOT_READY = "The sealed workspace isn't set up. Press Set up on the Studio page, then read the repo again."

WSL_CONF = """[boot]
systemd=true
[automount]
enabled=false
mountFsTab=false
[interop]
enabled=false
appendWindowsPath=false
[user]
default=studio
"""


class SealUnavailable(Exception):
    """The workspace isn't safe to use. The message is shown to the owner."""


@dataclass
class RunResult:
    code: int
    out: str
    timed_out: bool


def _popen(args, **kw) -> subprocess.Popen:
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    return subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            creationflags=flags, env={**os.environ, "WSL_UTF8": "1"}, **kw)


def _collect(args, stdin: bytes, timeout: float) -> tuple[int, str]:
    """Runs a command and keeps only the end of what it prints, however much that is."""
    p = _popen(args)

    def feed():
        try:
            p.stdin.write(stdin)
            p.stdin.close()
        except OSError:
            pass  # the command ended without reading everything
    threading.Thread(target=feed, daemon=True).start()
    timer = threading.Timer(timeout, p.kill)
    timer.start()
    try:
        tail = b""
        while chunk := p.stdout.read1(65536):
            tail = (tail + chunk)[-4 * KEEP:]
        return p.wait(), tail.decode("utf-8", "replace")[-KEEP:]
    finally:
        timer.cancel()


def _wsl(*args: str, stdin: bytes = b"", timeout: float = 60) -> tuple[int, str]:
    return _collect(["wsl.exe", *args], stdin, timeout)


def seal_args(project: str, command: list[str], net: bool = False, seconds: int = 120) -> list[str]:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", project):
        raise ValueError("bad project id")
    # --exec skips the shell, and base64 keeps quotes and backslashes away from Windows' argument rules.
    return ["wsl.exe", "-d", DISTRO, "-u", "root", "--exec", SEAL, "--project", project, "--seconds", str(seconds),
            *(["--net"] if net else []), "--cmd", base64.b64encode(json.dumps(command).encode()).decode()]


def check_image(path: Path) -> None:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    if h.hexdigest() != IMAGE_SHA256:
        path.unlink()
        raise SealUnavailable("The Linux download didn't match its official checksum, so it was deleted. Try again.")


def install_wsl() -> str:
    """Starts Windows' own installer, which asks the owner for permission. Returns what to tell them."""
    if sys.platform != "win32":
        return NO_WSL
    wsl = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "wsl.exe")
    started = ctypes.windll.shell32.ShellExecuteW(None, "runas", wsl, "--install --no-distribution", None, 1) > 32
    return INSTALLING_WSL if started else NO_WSL


def limit_memory(wslconfig: Path) -> None:
    """WSL may use half the PC's memory. Set a lower limit, unless the owner already has WSL settings."""
    if not wslconfig.exists():
        wslconfig.write_text("[wsl2]\nmemory=12GB\n", encoding="ascii")


class Workspace:
    def __init__(self):
        self._ok = False
        self._lock = threading.Lock()

    def _exists(self) -> bool:
        code, out = _wsl("--list", "--quiet")
        return code == 0 and DISTRO in out.split()

    def _guest(self, script: str, timeout: float = 60) -> tuple[int, str]:
        return _wsl("-d", DISTRO, "-u", "root", "--exec", "sh", "-s", stdin=script.encode(), timeout=timeout)

    def _install_seal(self) -> bool:
        body = base64.b64encode(GUEST.read_bytes().replace(b"\r\n", b"\n")).decode()
        return self._guest(f"echo {body} | base64 -d > {SEAL} && chmod 755 {SEAL}")[0] == 0

    def _probe(self) -> bool:
        """Is the workspace there, cut off from Windows, and does the seal hold? Checked once per app start."""
        with self._lock:
            if self._ok:
                return True
            try:
                self._ok = (self._exists() and self._install_seal()
                            and self._guest("systemctl is-system-running --wait >/dev/null 2>&1; test ! -e /mnt/c && test -z \"$WSL_INTEROP\"")[0] == 0
                            and _collect(seal_args("probe", ["true"], seconds=20), b"", 60)[0] == 0)
            except OSError:
                self._ok = False
            return self._ok

    def status(self) -> dict:
        ready = self._probe()
        return {"ready": ready, "detail": "Ready. Code from GitHub runs sealed off from Windows." if ready
                else "Not set up yet. Press Set up to add the sealed workspace (about a 370 MB download)."}

    def setup(self, log: Callable[[str], None]) -> None:
        try:
            if _wsl("--status")[0] != 0:
                raise SealUnavailable(install_wsl())
        except FileNotFoundError:
            raise SealUnavailable(install_wsl()) from None
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "OdysseusCompanion" / "studio"
        limit_memory(Path.home() / ".wslconfig")
        if not self._exists():
            base.mkdir(parents=True, exist_ok=True)
            image = base / "ubuntu.wsl"
            if not image.exists():
                log("Downloading Linux (about 370 MB)…")
                part = base / "ubuntu.part"
                urllib.request.urlretrieve(IMAGE_URL, part)
                part.replace(image)
            check_image(image)
            log("Adding the workspace…")
            code, out = _wsl("--import", DISTRO, str(base / "disk"), str(image), "--version", "2", timeout=900)
            if code:
                raise SealUnavailable(f"Windows couldn't add the workspace: {out.strip()[-300:]}")
            image.unlink()
        log("Installing tools in the workspace…")
        conf = base64.b64encode(WSL_CONF.encode()).decode()
        code, out = self._guest(
            "set -e; export DEBIAN_FRONTEND=noninteractive; apt-get update -q -o DPkg::Lock::Timeout=600; "
            "apt-get install -y -q -o DPkg::Lock::Timeout=600 bubblewrap git nodejs npm python3-venv build-essential; "
            "id studio >/dev/null 2>&1 || useradd --create-home --shell /usr/sbin/nologin studio; "
            # A limited disk for all projects. Built under another name first, so a broken one is never used.
            "mkdir -p /srv/studio; test -f /var/lib/studio.img || { rm -f /var/lib/studio.new; truncate -s 40G /var/lib/studio.new; "
            "mkfs.ext4 -q -F /var/lib/studio.new; mv /var/lib/studio.new /var/lib/studio.img; }; "
            f"echo {conf} | base64 -d > /etc/wsl.conf", timeout=1800)
        if code:
            raise SealUnavailable(f"Installing tools failed: {out.strip()[-300:]}")
        _wsl("--terminate", DISTRO)  # wsl.conf takes effect on the next start
        self._ok = False
        if not self._probe():
            raise SealUnavailable("The workspace was added, but its safety check failed, so nothing will run in it.")
        log("The workspace is ready.")

    def need(self) -> None:
        if not self._probe():
            raise SealUnavailable(NOT_READY)

    def run(self, project: str, command: list[str], net: bool = False, seconds: int = 120, stdin: bytes = b"") -> RunResult:
        args = seal_args(project, command, net, seconds)
        self.need()
        code, out = _collect(args, stdin, seconds + 30)
        return RunResult(code, out, code in (124, 137))

    def delete(self, project: str) -> None:
        args = seal_args(project, [])
        self.need()
        code, out = _collect(args[:args.index("--seconds")] + ["--delete"], b"", 120)
        if code:
            raise SealUnavailable(f"Couldn't delete the project: {out.strip()[-200:]}")
