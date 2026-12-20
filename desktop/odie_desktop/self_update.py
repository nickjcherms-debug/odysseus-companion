"""Keeps the desktop app itself current: every published build of main (see the CI release job)
carries version.txt with its build number. A newer one is downloaded next to the running exe and
swapped in once this app has quit, then started again. Odysseus keeps running throughout."""
from __future__ import annotations

import os
import subprocess
import sys
import urllib.request
from pathlib import Path

from ._build import BUILD

RELEASES = "https://github.com/nickjcherms-debug/odysseus-companion/releases/latest/download/"


def latest_build() -> int:
    with urllib.request.urlopen(RELEASES + "version.txt", timeout=15) as r:
        return int(r.read(32).decode().strip())


def can_install() -> bool:
    """Only the packaged exe updates itself; a run from source is managed with git."""
    return bool(getattr(sys, "frozen", False)) and BUILD > 0 and os.name == "nt"


def download(log) -> Path:
    exe = Path(sys.executable)
    new = exe.with_name(exe.stem + ".new.exe")
    log("Downloading the new Odysseus desktop app")
    urllib.request.urlretrieve(RELEASES + "OdysseusDesktop.exe", new)
    data = new.read_bytes()[:2]
    if new.stat().st_size < 1_000_000 or data != b"MZ":
        new.unlink(missing_ok=True)
        raise OSError("The download isn't a Windows app; keeping this version")
    return new


def swap_after_exit(new: Path) -> None:
    """Starts a small script that waits for this process to end, replaces the exe and restarts it."""
    exe = Path(sys.executable)
    script = exe.with_name("odie-update.cmd")
    script.write_text(
        "@echo off\r\n"
        f":wait\r\ntasklist /fi \"PID eq {os.getpid()}\" | find \"{os.getpid()}\" >nul && "
        "(timeout /t 1 /nobreak >nul & goto wait)\r\n"
        f"move /y \"{new}\" \"{exe}\" >nul\r\n"
        f"start \"\" \"{exe}\"\r\n"
        "del \"%~f0\"\r\n")
    subprocess.Popen(["cmd", "/c", str(script)], creationflags=0x00000008 | 0x08000000)  # detached, no window
