"""FokalDesk wire protocol (see docs/PROTOCOL.md).

Any ordered byte stream works: TCP over Wi-Fi, an adb tunnel or USB accessory
bulk endpoints. The handshake is ephemeral P-256 ECDH. First-time pairing is
authenticated by a 6-digit comparison code protected by a commitment; later
sessions mix in the pairing key. Everything after it is AES-256-GCM.
"""
import base64, hashlib, hmac, json, os, struct, threading
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

VERSION = 1
PORT = 47110
MAX_RECORD = 16 * 1024 * 1024
MAX_HELLO = 4096
JSON, VCONFIG, VIDEO, AUDIO = 1, 2, 3, 4
FLAG_KEY = 1


class ProtocolError(Exception):
    pass


class NotPaired(ProtocolError):
    pass


def b64(b):
    return base64.b64encode(b).decode()


def unb64(s):
    return base64.b64decode(s, validate=True)


def hkdf(ikm, salt, info, n=32):
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    out, t, i = b"", b"", 1
    while len(out) < n:
        t = hmac.new(prk, t + info + bytes([i]), hashlib.sha256).digest()
        out += t
        i += 1
    return out[:n]


def transcript(mode, *parts):
    h = hashlib.sha256(b"fokaldesk/1")
    for p in (mode.encode(),) + parts:
        h.update(struct.pack(">I", len(p)) + p)
    return h.digest()


def sas_code(t):
    n = struct.unpack(">I", hashlib.sha256(b"sas" + t).digest()[:4])[0]
    return "%06d" % (n % 1_000_000)


def _send_plain(io, obj):
    d = json.dumps(obj, separators=(",", ":")).encode()
    io.write(struct.pack(">I", len(d)) + d)


def _recv_plain(io):
    n = struct.unpack(">I", io.read_exact(4))[0]
    if n > MAX_HELLO:
        raise ProtocolError("oversized handshake message")
    try:
        m = json.loads(io.read_exact(n))
    except ValueError as e:
        raise ProtocolError("malformed handshake") from e
    if not isinstance(m, dict):
        raise ProtocolError("malformed handshake")
    if m.get("t") == "err":
        if m.get("code") == "unpaired":
            raise NotPaired("this phone does not recognise this PC; pair again")
        raise ProtocolError(str(m.get("msg") or m.get("code")))
    return m


class Channel:
    """Encrypted record layer. send() is thread-safe; recv() has one reader."""

    def __init__(self, io, tx, rx):
        self.io, self._tx, self._rx = io, AESGCM(tx), AESGCM(rx)
        self._ns = self._nr = 0
        self._lock = threading.Lock()
        self.bytes_in = 0

    def send(self, kind, body=b""):
        with self._lock:
            nonce = struct.pack(">IQ", 0, self._ns)
            self._ns += 1
            ct = self._tx.encrypt(nonce, bytes([kind]) + body, None)
            self.io.write(struct.pack(">I", len(ct)) + ct)

    def send_json(self, **obj):
        self.send(JSON, json.dumps(obj).encode())

    def recv(self):
        n = struct.unpack(">I", self.io.read_exact(4))[0]
        if not 17 <= n <= MAX_RECORD:
            raise ProtocolError("bad record length %d" % n)
        ct = self.io.read_exact(n)
        nonce = struct.pack(">IQ", 0, self._nr)
        self._nr += 1
        try:
            pt = self._rx.decrypt(nonce, ct, None)
        except Exception as e:
            raise ProtocolError("record failed authentication") from e
        self.bytes_in += n + 4
        return pt[0], memoryview(pt)[1:]

    def close(self):
        self.io.close()


def _keypair():
    k = ec.generate_private_key(ec.SECP256R1())
    pub = k.public_key().public_bytes(serialization.Encoding.X962,
                                      serialization.PublicFormat.UncompressedPoint)
    return k, pub


def _shared(priv, peer):
    return priv.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), peer))


def _finish(io, z, t, psk, is_pc):
    ikm = z + (psk or b"")
    a, b = hkdf(ikm, t, b"pc->phone"), hkdf(ikm, t, b"phone->pc")
    return Channel(io, a, b) if is_pc else Channel(io, b, a)


def pc_handshake(io, my_id, my_name, lookup_psk, confirm=None):
    """lookup_psk(phone_id) returns the stored pairing key, or None to pair.

    The phone id from "who" is unauthenticated and only selects a key: a liar
    ends up with session keys it cannot compute.
    confirm(code, phone_name) -> bool is called while pairing.
    Returns (channel, phone_id, phone_name, new_psk_or_None).
    """
    _send_plain(io, dict(t="who", id=my_id))
    w = _recv_plain(io)
    psk = lookup_psk(str(w.get("id"))) if w.get("known") else None
    if not psk and not confirm:
        raise NotPaired("pair this phone first")
    mode = "session" if psk else "pair"
    priv, pk = _keypair()
    n = os.urandom(16)
    _send_plain(io, dict(t="hello", v=VERSION, id=my_id, name=my_name, mode=mode,
                         commit=b64(hashlib.sha256(pk + n).digest())))
    r = _recv_plain(io)
    try:
        rid, rname, rpk, rn = str(r["id"]), str(r["name"])[:64], unb64(r["pk"]), unb64(r["n"])
        z = _shared(priv, rpk)
    except (KeyError, ValueError) as e:
        raise ProtocolError("malformed handshake") from e
    if rid != str(w.get("id")):
        raise ProtocolError("phone identity changed during the handshake")
    _send_plain(io, dict(t="reveal", pk=b64(pk), n=b64(n)))
    t = transcript(mode, my_id.encode(), rid.encode(), pk, rpk, n, rn)
    ch = _finish(io, z, t, psk, True)
    if mode == "pair":
        if not confirm or not confirm(sas_code(t), rname):
            ch.close()
            raise ProtocolError("pairing cancelled")
    ch.send_json(t="ok")
    kind, body = ch.recv()
    if kind != JSON or json.loads(bytes(body)).get("t") != "ok":
        raise ProtocolError("the phone declined")
    return ch, rid, rname, (hkdf(z, t, b"psk") if mode == "pair" else None)


def phone_handshake(io, my_id, my_name, get_psk, confirm):
    """Phone side, used by the simulator. The Android app mirrors this."""
    w = _recv_plain(io)
    if w.get("t") != "who":
        raise ProtocolError("unexpected message")
    _send_plain(io, dict(t="who", id=my_id, known=bool(get_psk(str(w.get("id"))))))
    h = _recv_plain(io)
    if h.get("t") != "hello" or h.get("v") != VERSION:
        _send_plain(io, dict(t="err", code="version", msg="incompatible FokalDesk version"))
        raise ProtocolError("version mismatch")
    mode, pid = h["mode"], str(h["id"])
    psk = get_psk(pid) if mode == "session" else None
    if mode == "session" and not psk:
        _send_plain(io, dict(t="err", code="unpaired"))
        raise NotPaired("unknown PC")
    priv, pk = _keypair()
    n = os.urandom(16)
    _send_plain(io, dict(t="hello", id=my_id, name=my_name, pk=b64(pk), n=b64(n)))
    r = _recv_plain(io)
    rpk, rn = unb64(r["pk"]), unb64(r["n"])
    if not hmac.compare_digest(hashlib.sha256(rpk + rn).digest(), unb64(h["commit"])):
        raise ProtocolError("commitment mismatch: possible interception")
    z = _shared(priv, rpk)
    t = transcript(mode, pid.encode(), my_id.encode(), rpk, pk, rn, n)
    ch = _finish(io, z, t, psk, False)
    if mode == "pair" and not confirm(sas_code(t), h["name"]):
        ch.close()
        raise ProtocolError("pairing declined")
    kind, body = ch.recv()
    if kind != JSON or json.loads(bytes(body)).get("t") != "ok":
        raise ProtocolError("the PC declined")
    ch.send_json(t="ok")
    return ch, pid, h["name"], (hkdf(z, t, b"psk") if mode == "pair" else None)
