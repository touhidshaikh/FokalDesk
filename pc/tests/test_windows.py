"""Windows code. The first part runs anywhere with stand-ins; the rest needs real Windows (GitHub Actions runs it)."""
import ctypes, json, os, sys, time, types
from unittest.mock import MagicMock

import numpy as np
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fokaldesk import control, plat, win_outputs as wo

REAL = os.name == "nt"


@pytest.fixture
def wi(monkeypatch):
    if not REAL:
        monkeypatch.setattr(ctypes, "windll", MagicMock(), raising=False)
        monkeypatch.delitem(sys.modules, "fokaldesk.win_input", raising=False)
    from fokaldesk import win_input
    return win_input


def test_control_needs_the_token(tmp_path, monkeypatch):
    monkeypatch.setattr(plat, "WINDOWS", True)
    monkeypatch.setattr(plat, "config_dir", lambda: tmp_path)
    assert control.send("status") is None
    done = []
    s = control.Server(types.SimpleNamespace(do=lambda c, a: done.append((c, a)) or "ok"))
    assert control.send("scene", "2") == "ok" and done == [("scene", "2")]
    f = tmp_path / "control.json"
    d = json.loads(f.read_text())
    assert len(d["token"]) == 48
    f.write_text(json.dumps({**d, "token": "guess"}))
    assert control.send("cut") is None and len(done) == 1
    s.close()
    assert not f.exists() and control.send("status") is None


def test_cable_names():
    assert wo.cable([(3, "Speakers"), (7, "CABLE Input (VB-Audio Virtual Cable)")]) == (
        7, "CABLE Output (VB-Audio Virtual Cable)")
    assert wo.cable([(3, "Speakers (Realtek)")]) is None


def test_mic_buffer():
    import threading
    from collections import deque
    m = wo.MicOut.__new__(wo.MicOut)
    m.buf, m.have, m.lock = deque(), 0, threading.Lock()
    x = np.arange(1, 1201, dtype="f4")
    m.write(x[:700])
    m.write(x[700:])
    out, got = np.zeros((480, 1), "f4"), []
    for _ in range(3):
        m._fill(out, 480, None, None)
        got.append(out[:, 0].copy())
    got = np.concatenate(got)
    assert np.array_equal(got[:1200], x) and not got[1200:].any()
    for _ in range(100):
        m.write(np.zeros(960, "f4"))
    assert m.have <= 9600


def test_keys(wi):
    assert wi.parse("ctrl+alt+m") == (0x4003, ord("M"))
    assert wi.parse("super+f5") == (0x4008, 0x74) and wi.parse("ctrl+nope") is None
    assert [wi.key_name(k) for k in (0x41, 0x0D, 0xA2, 0x73)] == ["a", "Return", "Control_L", "F4"]
    from fokaldesk.screen import Keys
    k = Keys()
    k.mode = "shortcuts"
    for c in (0x48, 0x49):
        k.event(True, wi.key_name(c))
    assert k.current() == ""   # plain typing is never shown
    k.event(True, wi.key_name(0xA2))
    k.event(True, wi.key_name(0x53))
    assert k.current() == "Ctrl + S"


@pytest.mark.skipif(not REAL, reason="needs Windows")
def test_prompter_is_hidden_from_recorders(tmp_path, monkeypatch, wi):
    import mss
    from fokaldesk import engine, settings
    from fokaldesk.gui import prompter, window
    monkeypatch.setenv("FOKALDESK_MEDIA", str(tmp_path))
    app = window.setup_app([])
    e = engine.Engine(settings.Settings(tmp_path / "s.json"), settings.Pairs(tmp_path / "p.json"))
    e.S.set("prompter.text", "SECRET SCRIPT " * 40)
    p = prompter.Prompter(e)
    p.do("start")
    p.move(40, 40)

    def grab():
        end = time.time() + 1.5
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)
        g, d = p.geometry(), p.devicePixelRatioF()
        with mss.mss() as s:
            a = np.array(s.grab(dict(left=int(g.x() * d), top=int(g.y() * d), width=int(g.width() * d),
                                     height=int(g.height() * d))))
        return (np.abs(a[:, :, :3].astype(int) - (29, 24, 22)).max(2) < 6).mean()   # the prompter's own background
    assert p.excluded and "Hidden" in p.note.text()
    assert grab() < 0.05
    wi.u.SetWindowDisplayAffinity(int(p.winId()), 0)   # and the check itself does see an ordinary window
    assert grab() > 0.2
    p.close()


@pytest.mark.skipif(not REAL, reason="needs Windows")
def test_system_calls(wi):
    x, _, down = wi.pointer()
    assert isinstance(x, int) and down in (True, False)
    assert isinstance(wo.mic_users(), set) and isinstance(wo.pc_mics(), list)


@pytest.mark.skipif(not REAL, reason="needs Windows")
def test_programs_with_windows():
    from fokaldesk import hidewin
    assert isinstance(hidewin.open_apps(), list)
    h = hidewin.HiddenWindows(); h.apps = ["nothing-has-this-name"]; assert h.areas() == [] and h.reader


def test_a_camera_name_for_each_dll(wo_=wo):
    assert [c[-2] for c in wo_.CLSID.values()] == list("1234") and len(set(wo_.DLLS.values())) == 4
