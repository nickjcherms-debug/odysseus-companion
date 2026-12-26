"""A stand-in for the round device's BluFi side, written from ESP-IDF's blufi_prf.c, blufi_security.c and
Morpheus's setup.c, so the phone's code is checked against an independent implementation.
One frame per line on stdin and stdout, in hex. Run: python3 device.py CODE NETWORKS_JSON"""
import hashlib, json, secrets, sys
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

CODE, NETS = sys.argv[1], json.loads(sys.argv[2])
FRAG = 20  # the device's own fragment size with the default MTU, to exercise reassembly on the phone


def crc16(data):  # esp_crc16_be(0, ...): ROM CRC with the start and end inverted
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc ^ 0xFFFF


def cfb(key, seq, data, enc):
    c = Cipher(algorithms.AES(key), modes.CFB(bytes([seq]) + bytes(15)))
    op = c.encryptor() if enc else c.decryptor()
    return op.update(data) + op.finalize()


state = dict(recv=0, send=0, key=None, sec=0, parts=b"", dh_len=0, code_ok=False, ssid="", pw="")


def send(t, data):
    left = data
    while True:
        frag = len(left) > FRAG
        chunk = (len(left).to_bytes(2, "little") + left[:FRAG]) if frag else left
        left = left[FRAG:] if frag else b""
        seq = state["send"] & 0xFF
        state["send"] += 1
        fc = 0x04 | (0x10 if frag else 0)
        tail = b""
        data_frame = t & 3 == 1 and t >> 2 not in (0x00, 0x12)
        if data_frame and state["sec"] & 0x01:
            fc |= 0x02
            tail = crc16(bytes([seq, len(chunk)]) + chunk).to_bytes(2, "little")
        if data_frame and state["sec"] & 0x02:
            fc |= 0x01
            chunk = cfb(state["key"], seq, chunk, True)
        print((bytes([t, fc, seq, len(chunk)]) + chunk + tail).hex(), flush=True)
        if not left:
            return


def handle(t, data):
    kind, sub = t & 3, t >> 2
    if kind == 1 and sub == 0x00:  # negotiation (blufi_security.c)
        if data[0] == 0x00:
            state["dh_len"] = data[1] << 8 | data[2]
        elif data[0] == 0x01:
            assert len(data) >= state["dh_len"] + 1, "short DH params"
            b, i, nums = data[1:], 0, []
            for _ in range(3):
                n = b[i] << 8 | b[i + 1]
                nums.append(int.from_bytes(b[i + 2:i + 2 + n], "big"))
                i += 2 + n
            p, g, gy = nums
            size = (p.bit_length() + 7) // 8
            assert size <= 128, "the device's key buffer is 128 bytes"
            x = secrets.randbits(size * 8 - 1)
            mine = pow(g, x, p).to_bytes(size, "big")  # make_public pads to dhm_len
            k = pow(gy, x, p)
            shared = k.to_bytes((k.bit_length() + 7) // 8, "big")  # mpi_size: no leading zeros
            state["key"] = hashlib.md5(shared).digest()
            send(1 | 0x00 << 2, mine)
    elif kind == 0 and sub == 0x01:
        state["sec"] = data[0]
    elif kind == 1 and sub == 0x13:  # custom data: the screen code (setup.c)
        state["code_ok"] = data == f"code:{CODE}".encode()
        send(1 | 0x13 << 2, b"code ok" if state["code_ok"] else b"code wrong")
    elif kind == 0 and sub == 0x09:
        if state["code_ok"]:
            out = b"".join(bytes([len(n.encode()) + 1, r & 0xFF]) + n.encode() for n, r in NETS)
            send(1 | 0x11 << 2, out)
    elif kind == 1 and sub in (0x02, 0x03):
        if not state["code_ok"]:
            return send(1 | 0x12 << 2, bytes([1]))
        state["ssid" if sub == 0x02 else "pw"] = data.decode()
    elif kind == 0 and sub == 0x03:
        if not state["code_ok"]:
            return send(1 | 0x12 << 2, bytes([1]))
        send(1 | 0x0F << 2, bytes([1, 2, 0]))  # connecting
        ok = state["pw"] == "right password"
        send(1 | 0x0F << 2, bytes([1, 0 if ok else 1, 0]))
        print("joined " + json.dumps([state["ssid"], state["pw"]]), file=sys.stderr, flush=True)


for line in sys.stdin:
    f = bytes.fromhex(line.strip())
    t, fc, seq, n = f[:4]
    data = f[4:4 + n]
    assert fc & 0x04 == 0, "the phone must mark frames as phone-to-device"
    assert seq == state["recv"] & 0xFF, f"sequence {seq}, expected {state['recv']}"
    state["recv"] += 1
    assert n <= 255 and len(f) <= 4 + n + 2, "frame too long"
    if fc & 0x01:
        data = cfb(state["key"], seq, data, False)
    if fc & 0x02:
        assert int.from_bytes(f[4 + n:6 + n], "little") == crc16(bytes([seq, n]) + data), "checksum"
    if t & 3 == 1 and t >> 2 in (0x02, 0x03, 0x13):
        assert fc & 0x03 == 0x03, "Wi-Fi details and the code must be encrypted and checked"
    if fc & 0x10:
        state["parts"] += data[2:]
        continue
    data, state["parts"] = state["parts"] + data, b""
    handle(t, data)
