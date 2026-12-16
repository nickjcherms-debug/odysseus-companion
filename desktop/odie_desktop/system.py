"""Windows helpers: open at sign-in, Tailscale address, firewall rule."""
from __future__ import annotations

import ipaddress
import shutil
import subprocess
import sys
from pathlib import Path

from .server import CREATE_NO_WINDOW, IS_WINDOWS

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "OdysseusCompanion"
FIREWALL_RULE = "Odysseus (Tailscale only)"
TAILSCALE_NET = ipaddress.ip_network("100.64.0.0/10")


def launch_command() -> str:
    exe = Path(sys.executable)
    if getattr(sys, "frozen", False):
        return f'"{exe}" --background'
    # Running from source: pythonw avoids a console window.
    pyw = exe.with_name("pythonw.exe")
    runner = pyw if pyw.exists() else exe
    return f'"{runner}" -m odie_desktop --background'


def set_autostart(enabled: bool) -> None:
    if not IS_WINDOWS:
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(key, RUN_NAME)
            except FileNotFoundError:
                pass


def autostart_enabled() -> bool:
    if not IS_WINDOWS:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, RUN_NAME)
            return True
    except FileNotFoundError:
        return False


def tailscale_exe() -> str | None:
    found = shutil.which("tailscale")
    if found:
        return found
    default = Path(r"C:\Program Files\Tailscale\tailscale.exe")
    return str(default) if default.exists() else None


def tailscale_ip() -> str | None:
    """This PC's Tailscale IPv4 address, or None if Tailscale isn't running."""
    exe = tailscale_exe()
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "ip", "-4"], capture_output=True, text=True, timeout=10,
                             creationflags=CREATE_NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for line in out.split():
        try:
            if ipaddress.ip_address(line) in TAILSCALE_NET:
                return line
        except ValueError:
            continue
    return None


def add_firewall_rule(port: int) -> bool:
    """Allow the Odysseus port only from Tailscale addresses. Shows the Windows
    administrator prompt; returns False if it was declined or failed."""
    if not IS_WINDOWS:
        return False
    netsh = (f'advfirewall firewall add rule name=\\"{FIREWALL_RULE}\\" dir=in action=allow '
             f'protocol=TCP localport={port} remoteip=100.64.0.0/10')
    ps = (f"$p = Start-Process netsh -ArgumentList \"{netsh}\" -Verb RunAs -Wait -PassThru "
          "-WindowStyle Hidden; exit $p.ExitCode")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                       creationflags=CREATE_NO_WINDOW)
    return r.returncode == 0
