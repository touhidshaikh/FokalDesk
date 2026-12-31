"""Version 0.6: several microphones, two phones, hidden windows, terminal mode, cuts, app rules, reports."""
import os, sys, time, wave
import numpy as np, pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fokaldesk import editor, mixer, outputs, speech, terminal
from fokaldesk.sim import SimPhone
from test_engine import make
from test_link import wait

SR = 48000


def voice(n, seed=1):
    r = np.random.default_rng(seed); x = np.convolve(r.normal(size=n), np.ones(12) / 12, "same")
    return (x * .15 * (np.sin(np.arange(n) / SR * 2 * np.pi * 1.3) > -.2)).astype(np.float32)


def play(m, feeds, seconds, auto, monkeypatch):
    """feeds: {id: (sound, delay it arrives with in ms, clock error in ppm, time stamp error in ms)} in simulated time."""
    now = [100.0]; monkeypatch.setattr(mixer.time, "monotonic", lambda: now[0])
    out, at = [], {k: 0 for k in feeds}
    for step in range(int(seconds * 100)):
        now[0] = 100 + step / 100
        for k, (x, late, ppm, off) in feeds.items():
            while at[k] + 960 <= len(x) and (at[k] + 960) / SR * (1 + ppm / 1e6) + late / 1000 <= step / 100:
                m.push(k, (100 + at[k] / SR * (1 + ppm / 1e6) + off / 1000) * 1e6, x[at[k]:at[k] + 960]); at[k] += 960
        y, _ = m.pull(auto); out.append(y)
        if step % 100 == 99: m.compare()
    return np.concatenate(out)


def test_mix_keeps_both_and_auto_mix_follows_the_speaker(monkeypatch):
    n = SR * 8; t = np.arange(n) / SR
    a = (np.sin(2 * np.pi * 300 * t) * .2 * (t % 4 < 2)).astype(np.float32); b = (np.sin(2 * np.pi * 900 * t) * .2 * (t % 4 >= 2)).astype(np.float32)
    noise = np.random.default_rng(0).normal(size=(2, n)).astype(np.float32) * .004
    part = lambda y, f, s: abs(np.exp(-2j * np.pi * f * np.arange(SR // 2) / SR) @ y[s:s + SR // 2]) / SR * 4
    for auto in (False, True):
        m = mixer.Mixer(); m.set({"a": 0, "b": 0})
        y = play(m, {"a": (a + noise[0], 60, 0, 0), "b": (b + noise[1], 140, 0, 0)}, 7.5, auto, monkeypatch)
        assert abs(len(y) / SR - 7.5) < .5
        lv = [(part(y, 300, s), part(y, 900, s)) for s in range(SR // 2, 6 * SR, SR // 2)]
        assert any(p > .17 > .02 > q for p, q in lv) and any(q > .17 > .02 > p for p, q in lv), lv
        quiet = [y[i:i + 4800].std() for i in range(SR, 6 * SR, 4800)]; assert np.isfinite(quiet).all()
    m.set({"a": 0, "b": -120}); y = play(m, {"b": (b, 20, 0, 0)}, 2, False, monkeypatch); assert np.abs(y).max() < 1e-3


def test_same_voice_is_noticed_and_lined_up(monkeypatch):
    x = voice(SR * 14); m = mixer.Mixer(); m.set({"a": 0, "b": 0})
    y = play(m, {"a": (x, 50, 0, 0), "b": (x * .6, 90, 0, 18)}, 13, False, monkeypatch)      # the same voice, stamped 18 ms wrong
    assert m.same == ("a", "b") and abs(abs(m.src["b"].offset - m.src["a"].offset) - 18 * 48) < 30, (m.same, m.src["a"].offset, m.src["b"].offset)
    m = mixer.Mixer(); m.set({"a": 0, "b": 0}); play(m, {"a": (x, 50, 0, 0), "b": (voice(SR * 14, 2), 50, 0, 0)}, 8, False, monkeypatch); assert m.same is None


def test_drifting_clock_does_not_click(monkeypatch):
    t = np.arange(SR * 25) / SR; x = (np.sin(2 * np.pi * 200 * t) * .3).astype(np.float32)
    m = mixer.Mixer(); m.set({"a": 0}); y = play(m, {"a": (x, 40, 300, 0)}, 24, False, monkeypatch)[SR:-SR]      # 300 ppm is far worse than any phone
    assert np.abs(np.diff(y)).max() < .02 and abs(y.std() - .212) < .01


def two(tmp_path, monkeypatch):
    e, a, b = make(tmp_path, monkeypatch), SimPhone(name="A"), SimPhone(name="B")
    e.start(); la = e.connect(("tcp", "127.0.0.1", a.port)); assert wait(lambda: la.frame is not None)
    lb = e.connect(("tcp", "127.0.0.1", b.port)); assert wait(lambda: lb.frame is not None)
    return e, a, b, la, lb


def test_microphones_of_two_phones(tmp_path, monkeypatch):
    e, a, b, la, lb = two(tmp_path, monkeypatch); r = e.router
    kb, ka = "phone|" + b.id, "phone|" + a.id
    assert wait(lambda: list(r.route) == [ka]); e.do("angle"); time.sleep(.6); assert e.active is lb and list(r.route) == [ka]      # stays put
    e.S.set("sound.mode", "follow"); assert wait(lambda: list(r.route) == [kb])
    e.S.set("sound.mode", "one"); e.S.set("sound.phone", b.id); time.sleep(.5); assert list(r.route) == [kb]
    assert len(r.sources()) >= 4
    b.drop(); b.srv.close()                                                                     # its battery died
    assert wait(lambda: list(r.route) == [ka], 8); assert any("Using A until" in m for _, m in e.logs)
    b.close(); e.disconnect(lb); e.S.set("sound.phone", "")
    e.S.set("sound.mode", "mix"); e.S.set("sound.mix", [dict(phone=a.id, device="7", volume=-6, mute=False)])
    assert wait(lambda: any(m.get("t") == "mic" and m.get("device") == "7" for m in a.log)) and wait(lambda: r.levels.get(ka, -90) > -60)
    a.ch.send_json(t="set", key="sound.mic", value=""); assert wait(lambda: e.S["sound"]["mix"][0]["device"] == "")
    e.stop(); a.close()


def test_a_sound_file_for_each_microphone(tmp_path, monkeypatch):
    e, a, b, la, lb = two(tmp_path, monkeypatch)
    e.S.set("sound.mode", "auto"); e.S.set("record.tracks", True)
    e.S.set("sound.mix", [dict(phone=p.id, device="", volume=0, mute=p is b) for p in (a, b)])
    assert wait(lambda: len(e.router.route) == 2); time.sleep(1); e.do("record", "on"); time.sleep(4); e.do("record", "off")
    assert wait(lambda: any("Saved" in m for _, m in e.logs), 20)
    fs = sorted((tmp_path / "m").glob("*.wav")); assert len(fs) == 2 and " mic 1 A" in fs[0].name, fs
    xs = [np.frombuffer(wave.open(str(f)).readframes(10 ** 9), "<i2") for f in fs]
    assert all(3 < len(x) / SR < 5 for x in xs) and xs[0].std() > 5 and xs[1].std() == 0       # a muted one stays silent in its file too
    assert not [m for lv, m in e.logs if lv == "error" and "icrophone:" not in m], e.logs
    e.stop(); a.close(); b.close()


class Dev:
    def __init__(self, path, w, h): self.path, self.size, self.last = path, (w, h), None
    def write(self, im): self.last = im
    def close(self): pass


def test_a_camera_for_each_phone_and_both_in_one_scene(tmp_path, monkeypatch):
    monkeypatch.setattr(outputs, "find_device", lambda label="FokalDesk Camera": label)
    monkeypatch.setattr(outputs, "V4L2Out", Dev); monkeypatch.setattr(outputs, "video_users", lambda d: {"zoom"} if any(d) else set())
    red, blue = (lambda t, w, h: np.full((h, w, 3), (0, 0, 200), np.uint8)), (lambda t, w, h: np.full((h, w, 3), (200, 0, 0), np.uint8))
    e, a, b = make(tmp_path, monkeypatch), SimPhone(name="A"), SimPhone(name="B"); a.source, b.source = red, blue
    e.start(); assert "Two cameras" not in e.scenes(True)
    for p in (a, b):
        l = e.connect(("tcp", "127.0.0.1", p.port)); assert wait(lambda: l.frame is not None)
    assert e.phone_outs == [None, None]; e.S.set("output.phones", True); assert wait(lambda: all(e.phone_outs))
    hue = lambda im: "none" if im is None else "red" if im[180, 160, 2] > 120 > im[180, 160, 0] else "blue" if im[180, 160, 0] > 120 else "other"
    assert wait(lambda: [hue(d.last) for d in e.phone_outs] == ["red", "blue"])
    e.do("angle"); time.sleep(1); assert [hue(d.last) for d in e.phone_outs] == ["red", "blue"] and hue(e.cam_out.last) == "blue"      # they keep their phone
    assert e.do("scene", "two cameras") == "ok" and "Two cameras" in e.scenes(True); time.sleep(.8)
    p = e.program; assert p[180, 100, 2] > 120 and p[180, 540, 0] > 120
    e.S.set("scene.two_swap", True); time.sleep(.6); assert e.program[180, 100, 0] > 120
    e.S.set("scene.two", "corner"); e.S.set("scene.two_swap", False); time.sleep(.6); assert e.program[60, 60, 0] > 120 and e.program[300, 560, 2] > 120
    assert e.scenes()[4] == "Break" and e.scenes()[-1] == "Two cameras"
    e.do("cut"); time.sleep(1.2); assert all(hue(d.last) == "other" for d in e.phone_outs)
    e.stop(); a.close(); b.close()


@pytest.mark.parametrize("line,want", [
    ("user@host:~$ nmap -sV 10.0.0.5", "nmap -sV 10.0.0.5"), ("L$ sudo tcpdump -i eth0", "sudo tcpdump -i eth0"), ("root@kali:/tmp# id", "id"),
    ("PS C:\\Users\\me> Get-Process", "Get-Process"), ("C:\\tools>dir", "dir"), ("\u276f git status", "git status"), ("> npm run dev", "npm run dev"), ("$ ls", "ls"),
    ("It costs $5 or 10% more", None), ("total 48", None), ("user@host:~$", None), ("$HOME is set", None)])
def test_prompt_lines(line, want):
    assert terminal.command(line) == want


def test_terminal_mode_reads_the_picture():
    import cv2
    t = terminal.TermDemo(); t.on = True
    im = np.full((1080, 1920, 3), 20, np.uint8)
    cv2.putText(im, "user@kali:~$ ", (40, 600), cv2.FONT_HERSHEY_SIMPLEX, .9, (230, 230, 230), 2, cv2.LINE_AA); t.feed(im); time.sleep(.2)
    im = im.copy(); cv2.putText(im, "nmap -sV target", (260, 600), cv2.FONT_HERSHEY_SIMPLEX, .9, (230, 230, 230), 2, cv2.LINE_AA); t.feed(im)
    assert wait(lambda: t.caption(), 20), t.error
    assert "nmap" in t.caption() and "kali" not in t.caption() and abs(t.focus()[1] - 590 / 1080) < .03
    t.until = 0; assert t.caption() == "" and t.focus() is None


@pytest.mark.skipif(os.name == "nt" or not os.environ.get("DISPLAY"), reason="needs X11")
def test_chosen_windows_are_covered_wherever_they_go():
    from Xlib import X, display
    from fokaldesk.screen import Screen
    d = display.Display(); s = d.screen()
    w = s.root.create_window(100, 80, 300, 200, 0, s.root_depth, background_pixel=0xFFFFFF, override_redirect=1)
    w.set_wm_class("keepassxc", "KeePassXC"); w.map(); d.sync(); time.sleep(.3)
    sc = Screen(); sc.hidden.apps = ["keepassxc"]; sc.start()
    white = lambda: 0 if sc.frame is None else int((sc.frame.min(2) > 250).sum())
    assert wait(lambda: sc.frame is not None), sc.error
    seen = 0
    for i in range(25):
        w.configure(x=100 + 15 * i, y=80 + 8 * i); d.sync(); time.sleep(.05); seen = max(seen, white())
    assert seen < 400, seen                     # nothing but the arrow drawn for the cursor
    sc.hidden.reader = type("Bad", (), dict(areas=lambda *a: 1 / 0))(); sc.hidden.__class__.areas, keep = (lambda s: (_ for _ in ()).throw(OSError("gone"))), sc.hidden.__class__.areas
    try: assert wait(lambda: sc.frame is None and "gone" in sc.error)      # held back rather than shown
    finally: sc.hidden.__class__.areas = keep
    sc.hidden.apps = []; assert wait(lambda: white() > 50000); sc.stop(); w.destroy(); d.sync()


def test_languages():
    from fokaldesk import compose
    assert "hi" in speech.LANGS and compose.font_for("\u0928\u092e\u0938\u094d\u0924\u0947 Kali", 40).getlength("Kali") > 40
    c = compose.Composer.pill("\u0928\u092e\u0938\u094d\u0924\u0947", 40, (0, 0, 0), "SemiBold"); assert c[0].shape[1] > 60


def test_cuts(tmp_path):
    from test_editor import clip, frames, sound
    e = editor.Edit(clip(tmp_path / "a.mp4")); e.start, e.end = .5, 5.5
    e.cut(1.0, 2.0); e.cut(1.8, 2.5); e.cut(4, 4.5); assert e.cuts == [[1.0, 2.5], [4, 4.5]] and abs(e.kept() - 3) < 1e-6
    assert e.pieces() == [(.5, 1.0), (2.5, 4), (4.5, 5.5)] and abs(e.to_source(.6) - 2.6) < 1e-6 and abs(e.to_result(3) - 1) < 1e-6 and e.to_result(1.7) == .5
    f, x = frames(e.export(e.suggest())), sound(tmp_path / "a edited.mp4")
    clock = [(im[-10, :, 2] > 128).sum() / 1280 * 6 for _, im in f]
    assert len(f) == 60 and all(abs(c - e.to_source(i / 20)) < .09 for i, c in enumerate(clock)), clock
    assert abs(len(x) / SR - 3) < .08
    loud = [np.abs(x[int(SR * a):int(SR * b)]).mean() > .05 * np.abs(x).max() for a, b in ((.1, .4), (.6, .9), (1.1, 1.9), (2.1, 2.45), (2.6, 2.9))]
    assert loud == [False, False, True, False, True], loud        # .5-1, 2.5-3, 3-4 tone, 4.5-5, 5-5.5 tone
    e.uncut(1.5, 2.0); assert e.cuts == [[1.0, 1.5], [2.0, 2.5], [4, 4.5]]
    e.notes["words"] = [dict(t=t, e=t + .2, w=w) for t, w in ((.6, "one"), (1.1, "gone"), (1.6, "two"), (2.6, "three"))]; e.regroup()
    assert "gone" not in " ".join(c["text"] for c in e.cues); e.cues[0]["text"] = "ONE"; e.regroup(); assert e.cues[0]["text"] == "ONE"
    assert "00:00:00,100" in e.srt()
    q = editor.quiet(tmp_path / "a.mp4", .8, .2); assert [round(a) for a, _ in q] == [0, 2, 4] and all(.4 < b - a < .8 for a, b in q), q


def test_settings_for_one_app(tmp_path, monkeypatch):
    e = make(tmp_path, monkeypatch); e.S.set("apps.on", True)
    e.S.set("apps.rules", [dict(app="zoom", scene="Side by side", background="blur", name=None)])
    e._apps({"obs"}); assert e.S["scene"]["current"] == "Camera"
    e._apps({"zoom.real"}); assert e.S["scene"]["current"] == "Side by side" and e.S["look"]["background"] == "blur"
    e.S.set("scene.current", "Break"); e._apps(set())
    assert e.S["scene"]["current"] == "Break" and e.S["look"]["background"] == "none"       # their own change stays


def test_a_second_paired_phone_connects_by_itself(tmp_path, monkeypatch):
    e, a, b, la, lb = two(tmp_path, monkeypatch)
    e.disconnect(lb); e.no_auto = False; assert len(e.links) == 1
    e.reconnect({"x": ("B", "127.0.0.1", b.port)}); assert wait(lambda: len(e.links) == 2 and e.links[1].name == "B" and e.links[1].state == "connected")
    e.stop(); a.close(); b.close()


def test_new_versions(monkeypatch):
    import http.server, json, threading
    from fokaldesk import updates
    assert updates.newer("v0.7.0", "0.6.0") == "0.7.0" and updates.newer("0.10", "0.9.9") == "0.10.0"
    assert not any(updates.newer(t, "0.6.0") for t in ("v0.6.0", "0.5.9", "v9; rm", "", None, "<b>9.9.9</b>"))
    body = [200, json.dumps(dict(tag_name="v99.0.0")).encode()]

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self): self.send_response(body[0]); self.end_headers(); self.wfile.write(body[1])
        def log_message(self, *a): pass
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start()
    monkeypatch.setenv("no_proxy", "127.0.0.1"); u = "http://127.0.0.1:%d/" % s.server_port
    assert updates.look(u) == "99.0.0"
    body[1] = b"not json"; assert updates.look(u) == ""
    body[0] = 404; assert updates.look(u) == ""
    body[0] = 500; pytest.raises(OSError, updates.look, u); s.shutdown()


def test_bug_report_holds_nothing_private(tmp_path, monkeypatch):
    from pathlib import Path
    from fokaldesk import report
    e = make(tmp_path, monkeypatch); e.pairs.d["phones"]["abc123"] = dict(name="Touhid's Pixel", key="00" * 32); e.mics = [("alsa_input.usb-Blue", "Yeti of Ann")]
    e.S["live"]["server"] = "rtmp://live.example/app"; e.S["overlay"]["name"] = "Secret Client"; e.S["sound"]["mix"] = [dict(phone="abc123", device="")]
    r = report.build(e, [("Camera", "ok", "fine", [])], "Connected to Touhid's Pixel\nat 192.168.1.20 mail a@b.com\nSaved Client demo.mp4\n%s/x rtmp://a.b/live/key-1\nghp_AbCd1234EfGh5678IjKl" % Path.home())
    for bad in ("Touhid", "Yeti", "192.168", "a@b.com", "Client", "key-1", "ghp_", "live.example", "abc123", "0000", str(Path.home()) + "/"): assert bad not in r, (bad, r)
    assert "FokalDesk 0.6" in r and "[name]" in r and "Camera: fine" in r


def test_driver_setup_text():
    from fokaldesk import doctor
    assert "devices=2 video_nr=42,43 card_label=\"FokalDesk Camera,FokalDesk Clean\" exclusive_caps=1,1" in doctor.modprobe_text()
    assert "devices=4 video_nr=42,43,44,45" in doctor.modprobe_text(True) and doctor.modprobe_text(True).strip().endswith("Phone 2\" exclusive_caps=1,1,1,1")
