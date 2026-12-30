import os, socket, sys, threading, time
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fokaldesk import proto, transport
from fokaldesk.device import PhoneLink
from fokaldesk.settings import Pairs
from fokaldesk.sim import SimPhone

V = dict(width=640, height=360, fps=30, codec="h264", bitrate=2)


def wait(f, t=10):
    end = time.time() + t
    while time.time() < end:
        if f():
            return True
        time.sleep(0.02)
    return False


def link(p, pairs, confirm=lambda c, n: True):
    return PhoneLink(("tcp", "127.0.0.1", p.port), pairs, "pc", lambda *a: None, confirm)


def test_pair_stream_reconnect(tmp_path):
    pairs, p, codes = Pairs(tmp_path / "p.json"), SimPhone(), []
    assert os.name == "nt" or os.stat(tmp_path / "p.json").st_mode & 0o77 == 0
    l = link(p, pairs, lambda c, n: codes.append(c) or True)
    assert wait(lambda: l.state == "connected")
    assert codes == [p.code] and len(p.code) == 6
    got = []
    l.on_audio = lambda *a: got.append(a)
    l.send("camera", zoom=2.0)
    l.start(V)
    assert wait(lambda: l.frame is not None and l.frame.shape == (360, 640, 3) and got)
    assert wait(lambda: l.offset_us is not None)
    assert abs(l.offset_us - 5_000_000) < 20_000
    time.sleep(1)
    assert 0 < l.latency_ms < 250
    n = len(p.log); p.drop()
    assert wait(lambda: l.state == "connected" and l.frame is not None and len(p.log) > n + 1)
    assert any(m["t"] == "camera" and m["zoom"] == 2.0 for m in p.log[n:])   # settings replayed
    assert len(codes) == 1                                                    # no second pairing
    l.close(); p.close()


def test_decline_and_refusal(tmp_path):
    p, pairs = SimPhone(auto_confirm=False), Pairs(tmp_path / "p.json")
    l = link(p, pairs)
    assert wait(lambda: l.state in ("failed", "closed")) and not pairs.phones
    p2 = SimPhone(); l2 = link(p2, pairs, lambda c, n: False)
    assert wait(lambda: l2.state == "failed") and not pairs.phones


def test_wrong_key_is_rejected(tmp_path):
    p, pairs = SimPhone(), Pairs(tmp_path / "p.json")
    pairs.add(p.id, "x", b"\1" * 32, []); p.keys[pairs.id] = b"\2" * 32
    l = link(p, pairs, None)
    assert wait(lambda: l.state != "connecting", 5) and l.state != "connected"
    l.close()


class Pipe:
    def __init__(self, s): self.io = transport.TcpIO(s)


def test_interception_changes_code():
    """A relay with its own keys on each side cannot make the codes match."""
    codes = {}
    a, b = socket.socketpair(); c, d = socket.socketpair()
    class IO(transport.TcpIO):
        def __init__(self, s): self.s, self.f = s, s.makefile("rb")
    def run(f):
        try: f()
        except Exception: pass
    ts = [threading.Thread(target=run, args=(f,), daemon=True) for f in (
        lambda: proto.pc_handshake(IO(a), "pc", "pc", lambda i: None, lambda c_, n: codes.__setitem__("pc", c_) or False),
        lambda: proto.phone_handshake(IO(b), "ph", "ph", lambda i: None, lambda c_, n: codes.__setitem__("m1", c_) or False),
        lambda: proto.pc_handshake(IO(c), "pc", "pc", lambda i: None, lambda c_, n: codes.__setitem__("m2", c_) or False),
        lambda: proto.phone_handshake(IO(d), "ph", "ph", lambda i: None, lambda c_, n: codes.__setitem__("phone", c_) or False))]
    [t.start() for t in ts]; [t.join(5) for t in ts]
    assert codes["pc"] == codes["m1"] and codes["m2"] == codes["phone"] and codes["pc"] != codes["phone"]


def test_tampering_detected():
    a, b = socket.socketpair()
    class IO(transport.TcpIO):
        def __init__(self, s): self.s, self.f = s, s.makefile("rb")
    tx, rx = proto.Channel(IO(a), b"a" * 32, b"b" * 32), proto.Channel(IO(b), b"b" * 32, b"a" * 32)
    tx.send(1, b"hi"); assert bytes(rx.recv()[1]) == b"hi"
    orig = tx.io.write; tx.io.write = lambda d: orig(d[:-1] + bytes([d[-1] ^ 1]))
    tx.send(1, b"hi")
    with pytest.raises(proto.ProtocolError):
        rx.recv()


@pytest.mark.parametrize("n", [1, 511, 512, 1024, 16384, 16896, 32768, 40000])
def test_usb_transfers_always_terminate(n):
    parts = transport.split_short(b"x" * n)
    assert sum(map(len, parts)) == n
    assert all(len(p) == 16384 or len(p) % 512 for p in parts)
