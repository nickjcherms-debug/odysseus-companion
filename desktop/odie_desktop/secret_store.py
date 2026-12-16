"""Keeps relay secrets and phone keys on disk, encrypted with Windows DPAPI
(readable only by your Windows account on this PC)."""
from __future__ import annotations

import base64
import ctypes
import json
import sys
from pathlib import Path

from .config import app_dir

IS_WINDOWS = sys.platform == "win32"


if IS_WINDOWS:
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def _blob(data: bytes) -> _Blob:
        buf = ctypes.create_string_buffer(data, len(data))
        blob = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        blob._keep = buf  # keep the buffer alive as long as the blob
        return blob

    def _call(fn, data: bytes) -> bytes:
        out = _Blob()
        source = _blob(data)
        if not fn(ctypes.byref(source), None, None, None, None, 0x1, ctypes.byref(out)):
            raise OSError("Windows could not protect or read the saved secrets")
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(out.pbData)

    def protect(data: bytes) -> bytes:
        return _call(ctypes.windll.crypt32.CryptProtectData, data)

    def unprotect(data: bytes) -> bytes:
        return _call(ctypes.windll.crypt32.CryptUnprotectData, data)
else:  # tests and development on other systems
    def protect(data: bytes) -> bytes:
        return data

    def unprotect(data: bytes) -> bytes:
        return data


class SecretStore:
    def __init__(self, name: str = "secrets.bin"):
        self.path: Path = app_dir() / name

    def load(self) -> dict:
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return {}
        return json.loads(unprotect(base64.b64decode(raw)))

    def save(self, data: dict) -> None:
        blob = base64.b64encode(protect(json.dumps(data).encode()))
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(blob)
        tmp.replace(self.path)
