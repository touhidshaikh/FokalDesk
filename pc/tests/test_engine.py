import os, sys, time
import av, numpy as np, pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fokaldesk import engine, outputs
from fokaldesk.settings import Pairs, Settings
from fokaldesk.sim import SimPhone
from test_link import wait


def make(tmp_path, monkeypatch):
    monkeypatch.setenv("FOKALDESK_MEDIA", str(tmp_path / "m"))
    e = engine.Engine(Settings(tmp_path / "s.json"), Pairs(tmp_path / "p.json"))
    e.logs = []; e.on_log = lambda l, m: e.logs.append((l, m)); e.confirm = lambda c, n: True
    e.S["output"].update(width=640, height=360); e.S["stream"]["height"] = 360
    return e


def probe(p):
    with av.open(str(p)) as c:
        v = [f for f in c.decode(video=0)]
    with av.open(str(p)) as c:
        a = np.concatenate([f.to_ndarray().ravel() for f in c.decode(audio=0)])
    return v, a, v[-1].time - v[0].time


def test_everything_end_to_end(tmp_path, monkeypatch):
    e, p = make(tmp_path, monkeypatch), SimPhone()
    e.start(); l = e.connect(("tcp", "127.0.0.1", p.port))
    assert wait(lambda: e.camera is not None)
    e.S.set("camera.zoom", 2.5); assert wait(lambda: p.cam.get("zoom") == 2.5)
    e.S.set("record.vertical", True); e.S.set("record.replay", True); e.S.set("record.replay_s", 5)
    e.do("record", "on"); time.sleep(6); e.do("record", "off")
    r = e.do("replay")
    assert wait(lambda: sum("Saved" in m for _, m in e.logs) == 3, 30), e.logs
    files = sorted((tmp_path / "m").glob("*.mp4")); assert len(files) == 3 and len(list((tmp_path / "m").glob("*.json"))) == 1
    for f in files:
        v, a, d = probe(f); print(f.name, v[0].width, v[0].height, len(v), round(d, 2), len(a) / 48000)
        assert abs(d - len(a) / 48000) < .35 and a.std() > 0
        assert (v[0].width, v[0].height) == ((1080, 1920) if "vertical" in f.name else (640, 360))
    assert not [m for lv, m in e.logs if lv == "error" and "icrophone" not in m]
    e.S.set("record.replay", False)
    # kill switch closes the lens and clears the picture
    e.do("cut"); assert wait(lambda: p.stream is None); assert e.camera is None or wait(lambda: e.camera is None)
    e.do("cut"); assert wait(lambda: e.camera is not None)
    # on demand: nobody watching, so the lens closes; it opens again for an app
    e.preview_on = False; assert wait(lambda: p.stream is None, 12)
    monkeypatch.setattr(outputs, "video_users", lambda d: {"zoom"}); assert wait(lambda: p.stream is not None, 6)
    assert e.do("status")["camera_users"] == ["zoom"]
    # remote control from the phone
    p.ch.send_json(t="cmd", do="scene", arg="Break"); assert wait(lambda: e.S["scene"]["current"] == "Break")
    p.ch.send_json(t="cmd", do="mute"); assert wait(lambda: e.S["sound"]["mute"])
    e.stop(); p.close()


def test_two_phones(tmp_path, monkeypatch):
    e, a, b = make(tmp_path, monkeypatch), SimPhone(name="A"), SimPhone(name="B")
    e.start(); e.connect(("tcp", "127.0.0.1", a.port)); e.connect(("tcp", "127.0.0.1", b.port))
    assert wait(lambda: all(l.frame is not None for l in e.links) and len(e.links) == 2)
    assert e.active.name == "A"; e.do("angle"); assert e.active.name == "B"
    e.stop(); a.close(); b.close()


@pytest.mark.skipif(os.name == "nt", reason="reads /proc")
def test_open_file_detection(tmp_path):
    import subprocess
    f = tmp_path / "video9"; f.write_text("x")
    q = subprocess.Popen(["sleep", "5"], stdin=open(f))
    assert outputs.video_users([str(f)]) == {"sleep"}; q.kill()


def test_settings_reject_bad_types(tmp_path):
    (tmp_path / "s.json").write_text('{"camera":{"iso":"boom","zoom":2,"evil":1},"look":[]}')
    s = Settings(tmp_path / "s.json"); assert s["camera"]["iso"] == 200 and s["camera"]["zoom"] == 2 and "evil" not in s["camera"]


def test_phone_changes_settings(tmp_path, monkeypatch):
    import math
    e, p = make(tmp_path, monkeypatch), SimPhone()
    e.start(); e.connect(("tcp", "127.0.0.1", p.port)); assert wait(lambda: e.camera is not None)
    send = lambda k, v: p.ch.send_json(t="set", key=k, value=v)
    send("camera.zoom", 3.0); assert wait(lambda: e.S["camera"]["zoom"] == 3.0 and p.cam.get("zoom") == 3.0)
    send("stream.aspect", "1:1"); assert wait(lambda: e.active.frame is not None and e.active.frame.shape[:2] == (360, 360))
    send("stream.height", 720); send("stream.bitrate", 9)          # the phone's own bitrate wins over the default
    assert wait(lambda: e.S["stream"]["bitrate"] == 9 and e.video_request()["width"] == 720)
    before = json_copy(e.S.d)
    for k, v in (("demo.redact", False), ("overlay.logo", "/etc/passwd"), ("camera.zoom", math.nan), ("camera.zoom", "x"),
                 ("camera.zoom", True), ("stream.height", 9999), ("camera.awb", ["auto"]), ("sound.mic", "a" * 99), ("x", 1)): send(k, v)
    send("sound.gain", 5); assert wait(lambda: e.S["sound"]["gain"] == 5)
    before["sound"]["gain"] = 5; assert e.S.d == before
    p.log.clear(); p.ch.send_json(t="sync"); assert wait(lambda: {"settings", "camera"} <= {m["t"] for m in p.log})
    e.stop(); p.close()


def json_copy(d):
    import json
    return json.loads(json.dumps(d))


def test_reset_undo_and_microphones(tmp_path, monkeypatch):
    e, p = make(tmp_path, monkeypatch), SimPhone()
    monkeypatch.setattr(outputs, "pc_mics", lambda: [("usb.mic", "USB Mic")])
    opened = []

    class Fake:
        alive = True
        def __init__(self, n, cb): self.name = n; opened.append(n); self.cb = cb
        def close(self): opened.append("closed")
    monkeypatch.setattr(outputs, "PcMic", Fake)
    e.start(); e.connect(("tcp", "127.0.0.1", p.port)); assert wait(lambda: e.camera is not None)
    e.mic = type("M", (), dict(write=lambda s, x: None, close=lambda s: None))()
    assert wait(lambda: any(m["t"] == "settings" and m["sound"]["pc_mics"] for m in p.log))
    p.ch.send_json(t="set", key="sound.pc_mic", value="/etc/passwd"); p.ch.send_json(t="set", key="sound.pc_mic", value="usb.mic")
    assert wait(lambda: opened == ["usb.mic"]) and e.pc_mic
    before = e.voice.count = 0
    e.set_cut(True); assert opened == ["usb.mic", "closed"]; time.sleep(1.3); assert len(opened) == 2   # stays closed
    e.set_cut(False); assert wait(lambda: opened[-1] == "usb.mic")
    keys = ["camera.zoom", "camera.tilt", "sound.pc_mic"]
    e.S.set("camera.zoom", 4.0); e.S.set("camera.tilt", 12.5)
    old = e.S.reset(keys); assert [e.S.get(k) for k in keys] == [1.0, 0.0, ""]
    assert wait(lambda: p.cam.get("tilt") == 0 and p.cam.get("zoom") == 1)
    e.S.restore(old); assert [e.S.get(k) for k in keys] == [4.0, 12.5, "usb.mic"]
    # the prompter goes only where it was asked to
    got = []; e.on_event = lambda k, d=None: got.append(d) if k == "prompt" else None
    p.log.clear(); e.do("prompter", "start"); assert wait(lambda: any(m["t"] == "prompt" for m in p.log)) and not got
    e.S.set("prompter.show", "pc"); assert wait(lambda: p.log[-1] == {"t": "prompt", "do": "hide"} or any(m.get("do") == "hide" for m in p.log))
    p.log.clear(); e.do("prompter", "start"); time.sleep(.3); assert got == ["start"] and not any(m["t"] == "prompt" for m in p.log)
    e.stop(); p.close()
