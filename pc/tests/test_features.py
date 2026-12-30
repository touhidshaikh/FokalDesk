"""Auto scenes, plugins, controllers, live streaming, eye contact, OBS feed, backups."""
import json, os, socket, struct, sys, threading, time
import av, cv2, numpy as np, pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fokaldesk import autoscene, controllers, engine, gaze, live, outputs, plugins, settings
from fokaldesk.settings import Settings
from fokaldesk.sim import SimPhone
from test_engine import make
from test_link import wait


def test_auto_scenes():
    A, a = dict(on=True, talk="Camera", screen="Picture in picture", hold=4), autoscene.AutoScene()
    im, cur, log = np.zeros((720, 1280, 3), np.uint8), "Camera", []

    def run(t0, t1, voice=-70, work=False, caret=False):
        nonlocal cur
        for k in range(int(t0 * 10), int(t1 * 10)):
            f = im.copy()
            if work: cv2.putText(f, "x" * ((k - int(t0 * 10)) // 2 + 1), (50, 200 + int(t0) % 9 * 50), 0, .7, (210, 210, 210), 1)
            if caret and k // 5 % 2: f[300:320, 200:204] = 255
            n = a.next(k / 10, A, cur, f, voice)
            if n: log.append((k / 10, n)); cur = n
    run(100, 106, voice=-20); assert cur == "Camera" and not log
    run(106, 110, work=True); assert cur == "Picture in picture" and log[-1][0] < 107.5
    run(110, 113, voice=-20, caret=True); assert cur == "Picture in picture"          # not straight back
    run(113, 118, voice=-20, caret=True); assert cur == "Camera"                      # a blinking caret is not work
    run(118, 124, work=True); assert cur == "Picture in picture"
    n = len(log); a.manual(124); cur = "Screen"; run(124, 143, voice=-20); assert cur == "Screen" and len(log) == n   # your choice wins
    cur = "Break"; run(145, 160, voice=-20, work=True); assert cur == "Break"


def test_plugins_need_consent(tmp_path, monkeypatch):
    monkeypatch.setattr(plugins, "CONF", tmp_path); d = tmp_path / "plugins"; d.mkdir(); hit = tmp_path / "ran"
    f = d / "demo.py"; f.write_text("open(%r,'a').write('x')\n" % str(hit) + plugins.EXAMPLE)
    bad = []; P = plugins.Plugins(bad.append); P.scan([]); p = P.all[0]
    assert p.name == "Example" and not hit.exists() and P.scenes() == []              # found, not run
    P.scan([[p.id, p.sha]]); assert hit.read_text() == "x" and P.scenes() == ["Example"]
    im = np.full((90, 160, 3), 200, np.uint8); out = P.camera(im, {}); assert out.shape == im.shape and out[0, 0, 0] < out[45, 80, 0]
    assert P.draw("Example", None, None, 320, 180, {}).shape == (180, 320, 3)
    ok = [[p.id, p.sha]]; f.write_text(f.read_text() + "\n# changed"); P.scan(ok)
    assert P.on == [] and "changed" in P.all[0].error and hit.read_text() == "x"      # an edited file must be approved again
    f.write_text("NAME='Bad'\ndef camera(img, info):\n    return img / 0 * 1.0\n"); P.scan([]); P.scan([[P.all[0].id, P.all[0].sha]])
    assert P.camera(im, {}) is im and P.on == [] and bad and "line" not in bad[0].error or "TypeError" in bad[0].error
    f.write_text("def oops(:"); P.scan([]); P.scan([[P.all[0].id, P.all[0].sha]]); assert "SyntaxError" in P.all[0].error


def test_midi_and_stream_deck(tmp_path, monkeypatch):
    got = []; p = controllers.Parser(lambda *a: got.append(a))
    p.feed(bytes([0x90, 60, 100, 62, 0, 0xF8, 64, 0xF8, 90, 0xB1, 7, 127, 0xF0, 1, 2, 0xF7, 5, 0xC0, 3, 0x80, 60, 0]))
    assert got == [("note", 0, 60, 100), ("note", 0, 64, 90), ("knob", 1, 7, 127)]
    e = make(tmp_path, monkeypatch); m = e.midimap
    e.S["controls"]["midi"] = [["note", 0, 60, "scene 3"], ["knob", 1, 7, "camera.zoom"], ["knob", 0, 20, "mute"]]
    m.message("note", 0, 60, 100); assert e.S["scene"]["current"] == "Picture in picture"
    m.message("knob", 1, 7, 127); assert e.S["camera"]["zoom"] == 8
    for v in (127, 127, 0): m.message("knob", 0, 20, v)
    assert e.S["sound"]["mute"] is True                                                # one press, one action
    learned = []; m.learn = lambda *a: learned.append(a); m.message("note", 0, 60, 1); assert learned == [("note", 0, 60)] and m.learn is None

    class Deck:
        def __init__(s): s.images, s.cb = {}, None
        def open(s): pass
        def close(s): pass
        def reset(s): pass
        def set_brightness(s, v): pass
        def set_key_callback(s, f): s.cb = f
        def key_count(s): return 15
        def key_image_format(s): return dict(size=(72, 72), format="JPEG", flip=(True, True), rotation=0)
        def set_key_image(s, i, d): s.images[i] = (d, s.images.get(i, (0, 0))[1] + 1)
    d = Deck(); k = controllers.StreamDeck(e, [d]); k.start(); assert wait(lambda: len(d.images) == 15), k.error
    assert bytes(d.images[0][0])[:2] == b"\xff\xd8"; d.cb(d, 1, True); assert e.S["scene"]["current"] == "Screen"
    assert wait(lambda: d.images[1][1] == 2 and d.images[2][1] == 2) and d.images[0][1] == 1; k.stop()   # only changed keys are redrawn


def test_go_live(tmp_path, monkeypatch):
    e, p = make(tmp_path, monkeypatch), SimPhone()
    e.stream_keys = live.Keys(tmp_path / "keys.json"); port, got = 19357, {}

    def front():      # FFmpeg's test server takes one connection only, so empty ones (is anybody there?) stop here
        s = socket.create_server(("127.0.0.1", port))
        while True:
            a, _ = s.accept(); first = a.recv(4096)
            if first: break
            a.close()
        b = socket.create_connection(("127.0.0.1", port + 1)); b.sendall(first)

        def pump(x, y):
            try:
                while d := x.recv(65536): y.sendall(d)
            except OSError: pass
        threading.Thread(target=pump, args=(b, a), daemon=True).start(); pump(a, b); a.close(); b.close(); s.close()

    def server():
        with av.open("rtmp://127.0.0.1:%d/live/abcd-SECRETKEY" % (port + 1), options={"listen": "1"}, timeout=40) as c:
            for f in c.decode(video=0):
                got["size"] = (f.width, f.height); got["n"] = got.get("n", 0) + 1
                if got["n"] >= 40: break
    e.start(); e.connect(("tcp", "127.0.0.1", p.port)); assert wait(lambda: e.camera is not None)
    e.S["live"].update(service="youtube"); assert "stream key" in e.do("live", "on") and e.live is None
    e.S["live"].update(service="custom", server="http://x"); assert "rtmp" in e.do("live", "on")
    e.S["live"].update(server="rtmp://127.0.0.1:%d/live/" % port, kbps=1500); e.stream_keys.set("custom", " abcd-SECRETKEY ")
    assert os.name == "nt" or os.stat(tmp_path / "keys.json").st_mode & 0o77 == 0
    p.ch.send_json(t="cmd", do="live", arg="on"); assert wait(lambda: any("phone cannot" in m for _, m in e.logs)) and e.live is None
    e.do("live", "on"); assert wait(lambda: any("interrupted" in m for _, m in e.logs)), e.logs[-4:]      # nobody listens yet
    t = threading.Thread(target=server, daemon=True); t.start(); time.sleep(1); threading.Thread(target=front, daemon=True).start()
    assert wait(lambda: got.get("n", 0) >= 40, 45), (got, e.logs[-4:])
    assert got["size"] == (640, 360) and e.do("status")["live_stream"] in ("live", "reconnecting")
    t.join(5); e.do("live", "off"); assert e.live is None
    e.stop(); p.close(); assert not any("SECRETKEY" in m for _, m in e.logs) and "SECRETKEY" not in json.dumps(e.S.d)


def test_eye_contact_moves_only_the_eyes():
    data = pytest.importorskip("skimage.data")
    im = cv2.resize(data.astronaut()[0:288, :, ::-1], None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC); g = gaze.EyeContact()
    for _ in range(30): o = g.process(im, 100)
    assert g.error == "" and g.level > .9
    d = np.argwhere(cv2.absdiff(o, im).max(2) > 3); assert 50 < len(d) < 6000
    pts = g.landmarks(im); a, b = pts[33], pts[263]; assert d[:, 1].min() > a[0] - 15 and d[:, 1].max() < b[0] + 15 and np.ptp(d[:, 0]) < 60
    assert g.process(im, 0) is im
    blank = np.full((480, 640, 3), 90, np.uint8); assert gaze.EyeContact().process(blank, 100) is blank


@pytest.mark.skipif(os.name == "nt", reason="Linux only")
def test_obs_feed(tmp_path, monkeypatch):
    from fokaldesk import obs_feed
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path)); o = obs_feed.ObsOut(64, 36)
    assert os.stat(o.path).st_mode & 0o777 == 0o600
    for i in range(6): o.write(np.full((36, 64, 3), i, np.uint8))
    for _ in range(40): o.write_audio(np.ones(1500, np.float32))
    b = open(o.path, "rb").read(); assert len(b) == 4096 + 4 * 64 * 36 * 3 + 48000 * 4
    assert struct.unpack_from("<8sIIIIQQ", b) == (b"FKDOBS01", 64, 36, 4, 48000, 6, 60000) and b[4096 + 64 * 36 * 3] == 5
    o.close(); assert not os.path.exists(o.path)


def test_backup(tmp_path):
    a, b = Settings(tmp_path / "a.json"), Settings(tmp_path / "b.json")
    a.set("look.contrast", 33); a.set("general.folder", "/home/me/Videos"); a.set("plugins.on", [["x", "y"]])
    settings.export(a, tmp_path / "f.json"); assert "/home/me" not in (tmp_path / "f.json").read_text()
    b.set("general.folder", "/keep"); old = settings.restore_from(b, tmp_path / "f.json")
    assert b["look"]["contrast"] == 33 and b["general"]["folder"] == "/keep" and b["plugins"]["on"] == []
    b.restore(old); assert b["look"]["contrast"] == 0
    d = json.loads((tmp_path / "f.json").read_text()); d["settings"]["plugins"]["on"] = [["evil", "z"]]; (tmp_path / "g.json").write_text(json.dumps(d))
    settings.restore_from(b, tmp_path / "g.json"); assert b["plugins"]["on"] == []       # a file from someone else cannot turn on code
    (tmp_path / "h.json").write_text("[]"); pytest.raises(ValueError, settings.restore_from, b, tmp_path / "h.json")


def test_recording_with_notes_and_camera_file(tmp_path, monkeypatch):
    from fokaldesk import editor
    e, p = make(tmp_path, monkeypatch), SimPhone()
    e.S["record"]["camera"] = True; e.start(); e.connect(("tcp", "127.0.0.1", p.port)); assert wait(lambda: e.camera is not None)
    e.screen.start = lambda: None; e.screen.frame = np.full((720, 1280, 3), 80, np.uint8)
    e.do("record", "on"); time.sleep(1.2); e.do("scene", "3"); time.sleep(1); e.do("mark", "Attack"); e.do("cut"); time.sleep(.6); e.do("cut"); time.sleep(.6); e.do("record", "off")
    assert e.do("mark") == "not recording"; assert wait(lambda: sum("Saved" in m for _, m in e.logs) == 2, 20), e.logs
    main = next(f for f in (tmp_path / "m").glob("*.mp4") if "camera" not in f.name); x = editor.Edit(main)
    names = [s["scene"] for s in x.notes["scenes"]]; assert names[0] == "Camera" and "Picture in picture" in names and "Break" in names
    pip = next(s for s in x.notes["scenes"] if s["scene"] == "Picture in picture"); assert len(pip["camera"]) == 4 and .9 < pip["t"] < 1.7
    assert x.camera and x.notes["marks"][0]["text"] == "Attack"
    e.stop(); p.close()
