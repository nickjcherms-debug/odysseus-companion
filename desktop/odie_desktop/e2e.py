"""End-to-end encryption between a paired phone and this PC.

The pairing QR code gives the phone a random 32-byte key K, shown only on
this PC's screen. Each connection then:

1. phone -> PC  {"t":"hello","n":<16 random bytes>}
2. PC -> phone  {"t":"hello","n":<16 random bytes>}
3. both derive two one-direction keys with HKDF-SHA256(K, salt=phone_n||pc_n)
4. every message is {"t":"msg","c":<counter>,"d":<ChaCha20-Poly1305 sealed>}
   with nonce = 4 zero bytes + 8-byte big-endian counter and the device id as
   associated data. Counters must strictly increase, so replays are refused.

Fresh nonces on every connection mean each connection has its own keys.
The relay sees only hello nonces and sealed bytes.
"""
from __future__ import annotations

import base64
import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

INFO_TO_PC = b"odie-relay v1 phone->pc"
INFO_TO_PHONE = b"odie-relay v1 pc->phone"


class E2EError(Exception):
    pass


def b64e(b: bytes) -> str:
    return base64.b64encode(b).decode()


def b64d(s: str) -> bytes:
    return base64.b64decode(s, validate=True)


def derive(key: bytes, salt: bytes, info: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=info).derive(key)


def nonce(counter: int) -> bytes:
    return b"\x00" * 4 + counter.to_bytes(8, "big")


class Channel:
    """One encrypted conversation with one phone connection (PC side)."""

    def __init__(self, key: bytes, device_id: str, phone_nonce: bytes, pc_nonce: bytes,
                 side: str = "pc"):
        if len(key) != 32 or len(phone_nonce) != 16 or len(pc_nonce) != 16:
            raise E2EError("bad key or nonce length")
        salt = phone_nonce + pc_nonce
        to_pc = ChaCha20Poly1305(derive(key, salt, INFO_TO_PC))
        to_phone = ChaCha20Poly1305(derive(key, salt, INFO_TO_PHONE))
        self._send, self._recv = (to_phone, to_pc) if side == "pc" else (to_pc, to_phone)
        self._aad = device_id.encode()
        self._sent = 0
        self._last_received = 0

    def seal(self, obj) -> str:
        self._sent += 1
        data = json.dumps(obj, separators=(",", ":")).encode()
        ct = self._send.encrypt(nonce(self._sent), data, self._aad)
        return json.dumps({"t": "msg", "c": self._sent, "d": b64e(ct)})

    def open(self, frame: dict):
        c = frame.get("c")
        if not isinstance(c, int) or c <= self._last_received:
            raise E2EError("replayed or out-of-order message")
        try:
            data = self._recv.decrypt(nonce(c), b64d(frame.get("d", "")), self._aad)
        except (InvalidTag, ValueError) as e:
            raise E2EError("message failed to decrypt") from e
        self._last_received = c
        return json.loads(data)


def new_nonce() -> bytes:
    return os.urandom(16)
