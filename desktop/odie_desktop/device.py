"""The round Morpheus device over USB-C: find it, flash the newest firmware, set its Wi-Fi."""
from __future__ import annotations

import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Optional

FIRMWARE_URL = ("https://github.com/nickjcherms-debug/odysseus-companion/"
                "releases/latest/download/odie-firmware.bin")
ESPRESSIF_VID = 0x303A
# firmware/partitions.csv: bootloader + partition table end before NVS (0x9000); the update-slot
# record (otadata) is at 0xF000 and the first app slot at 0x20000.
NVS_OFFSET, OTADATA_OFFSET, OTADATA_SIZE, APP_OFFSET = 0x9000, 0xF000, 0x2000, 0x20000


def split_image(merged: bytes) -> tuple[bytes, bytes, bytes]:
    """The merged release image, minus the NVS area that holds Morpheus's Wi-Fi and link.
    The blank otadata is written too, so Morpheus boots the freshly flashed first slot."""
    if len(merged) <= APP_OFFSET or merged[:1] != b"\xe9" or merged[APP_OFFSET:APP_OFFSET + 1] != b"\xe9":
        raise OSError("The firmware download isn't a Morpheus firmware image")
    return merged[:NVS_OFFSET], merged[OTADATA_OFFSET:OTADATA_OFFSET + OTADATA_SIZE], merged[APP_OFFSET:]


def find_port() -> Optional[str]:
    from serial.tools import list_ports
    for p in list_ports.comports():
        if p.vid == ESPRESSIF_VID:
            return p.device
    return None


def flash(port: str, log) -> None:
    import esptool

    path = Path(tempfile.gettempdir()) / "odie-firmware.bin"
    log("Downloading the newest Morpheus firmware from GitHub")
    urllib.request.urlretrieve(FIRMWARE_URL, path)
    parts = dict(zip(("boot", "otadata", "app"), split_image(path.read_bytes())))
    for name, data in parts.items():
        (path.parent / f"odie-{name}.bin").write_bytes(data)
    log(f"Flashing {len(parts['app']) // 1024} KB to {port}")
    esptool.main(["--chip", "esp32s3", "--port", port, "-b", "460800", "write-flash",
                  "0x0", str(path.parent / "odie-boot.bin"),
                  hex(OTADATA_OFFSET), str(path.parent / "odie-otadata.bin"),
                  hex(APP_OFFSET), str(path.parent / "odie-app.bin")])
    log("Flashed. Morpheus is restarting")


def send_commands(port: str, lines: list[str]) -> None:
    """Sends set-up commands; each must answer "ok". See firmware/main/main.c usb_task."""
    import serial

    with serial.Serial(port, 115200, timeout=3) as s:
        time.sleep(0.5)
        s.reset_input_buffer()
        for line in lines:
            s.write((line + "\n").encode())
            deadline = time.time() + 5
            while True:
                answer = s.readline().decode(errors="replace").strip()
                if answer == "ok":
                    break
                if answer.startswith("error") or time.time() > deadline:
                    raise OSError(f"Morpheus didn't accept '{line.split()[0]}': {answer or 'no answer'}")


def set_up(port: str, ssid: str, password: str, url: str) -> None:
    for name, v in (("Wi-Fi name", ssid), ("Wi-Fi password", password), ("Worker address", url)):
        if "\n" in v or "\r" in v:
            raise ValueError(f"The {name} can't contain line breaks")
    if not ssid or len(ssid.encode()) > 32:
        raise ValueError("The Wi-Fi name must be 1 to 32 characters")
    if len(password.encode()) > 64:
        raise ValueError("The Wi-Fi password can be 64 characters at most")
    if not url.startswith("https://"):
        raise ValueError("The Worker address should start with https://")
    send_commands(port, [f"ssid {ssid}", f"pass {password}" if password else "pass", f"url {url}", "restart"])
