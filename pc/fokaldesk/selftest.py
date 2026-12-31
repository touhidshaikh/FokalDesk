"""Runs the packaged app against a simulated phone, so every build proves itself before it is published."""
import os, sys, tempfile, time, traceback
from pathlib import Path


def wait(f, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        if f():
            return True
        time.sleep(0.05)
    return False


def main(camera=False, report=None):
    lines, bad = [], []

    def step(name, f):
        t = time.time()
        try:
            r = f()
            lines.append("ok    %-28s %s (%.1f s)" % (name, r or "", time.time() - t))
        except Exception as e:
            bad.append(name)
            lines.append("FAIL  %-28s %s: %s\n%s" % (name, type(e).__name__, e, traceback.format_exc()))
        print(lines[-1], flush=True)
    tmp = Path(tempfile.mkdtemp(prefix="fokaldesk-test-"))
    os.environ["FOKALDESK_MEDIA"] = str(tmp / "media")
    import cv2
    import numpy as np
    from . import engine, look, native, outputs, plat, redact, settings
    from .sim import SimPhone
    st = settings.Settings(tmp / "settings.json")
    st["output"].update(width=1280, height=720)
    st["stream"]["height"] = 720
    e, phone = engine.Engine(st, settings.Pairs(tmp / "pairs.json")), SimPhone()
    logs = []
    e.on_log = lambda lv, m: logs.append("%s: %s" % (lv, m))
    e.confirm = lambda code, name: True

    def need(ok, what):
        if not ok:
            raise AssertionError(what + "\n" + "\n".join(logs[-12:]))

    def connect():
        e.start()
        e.connect(("tcp", "127.0.0.1", phone.port))
        need(wait(lambda: e.camera is not None), "no picture arrived")
        return "%dx%d" % e.camera.shape[1::-1]

    def picture():
        e.S.set("look.background", "color")
        e.S.set("look.contrast", 20)
        need(wait(lambda: e.look.seg.prev is not None and e.look.seg.prev.max() > 0.8), "the person was not found")
        need(e.look.grade.key is not None, "no colour grading")
        return "fast colour" if native.lib else "slow colour"

    def record():
        e.do("record", "on")
        time.sleep(3)
        e.do("record", "off")
        need(wait(lambda: any("Saved" in m for m in logs), 30), "nothing was saved")
        f = next((tmp / "media").glob("*.mp4"))
        import av
        with av.open(str(f)) as c:
            n = sum(1 for _ in c.decode(video=0))
        need(n > 10 and f.stat().st_size > 10000, "the recording is empty")
        return "%d frames" % n

    def secrets_():
        im = np.full((120, 900, 3), 28, np.uint8)
        cv2.putText(im, "host 192.168.44.17 up", (20, 70), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (230, 230, 230), 2, cv2.LINE_AA)
        text = " ".join(t for t, _, _ in redact.Reader.read(im))
        need(redact.find_secrets(text, ["ip"]), "read %r" % text)
        return repr(text)

    def edit():
        from . import editor
        x = editor.Edit(next((tmp / "media").glob("*.mp4")))
        x.start, x.end, x.layout, x.burn, x.cues = 0.5, 1.5, "reel", True, [dict(t0=0, t1=9, text="self-test")]
        o = editor.Source(x.export(tmp / "reel.mp4"))
        need((o.w, o.h) == (1080, 1920) and abs(o.length - 1) < 0.2, "wrong size or length")
        return "%dx%d, %.1f s" % (o.w, o.h, o.length)

    def two_phones():
        from .compose import Composer
        other = SimPhone(name="Second")
        l = e.connect(("tcp", "127.0.0.1", other.port))
        need(wait(lambda: l.frame is not None), "the second phone sent no picture")
        e.S.set("sound.mix", [dict(phone=p.id, device="", volume=0, mute=False) for p in (phone, other)])
        e.S.set("sound.mode", "auto")
        need(e.do("scene", "Two cameras") == "ok" and wait(lambda: e.second.img is not None and len(e.router.route) == 2), "not both in use")
        need(wait(lambda: e.router.mixer.out is not None), "nothing was mixed")
        need(Composer.pill("\u0928\u092e\u0938\u094d\u0924\u0947", 40, (0, 0, 0), "Bold")[0].shape[1] > 60, "no Hindi letters")
        e.disconnect(l)
        other.close()
        return "picture and sound"

    def eyes():
        from .gaze import EyeContact
        g = EyeContact()
        g.process(np.full((480, 640, 3), 90, np.uint8), 100)
        need(not g.error, g.error)
        return "models load"

    def controllers_():
        from StreamDeck.DeviceManager import DeviceManager
        return "Stream Deck library loads" if DeviceManager else ""

    def captions():
        import vosk   # the speech model itself is downloaded on first use
        return "vosk loads" if vosk.KaldiRecognizer else ""

    def window():
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from .gui import window as w
        app = w.setup_app([])
        from .gui import editor_page, settings_page   # noqa: F401
        from .gui.widgets import Preview
        p = Preview()
        p.resize(640, 360)
        p.show_frame(e.program, "live")
        app.processEvents()
        need(not p.grab().isNull(), "nothing was drawn")
        return app.platformName()

    def virtual_camera():
        need(plat.WINDOWS, "only on Windows")
        need(outputs.find_device(), "FokalDesk Camera is not registered")
        need(wait(lambda: e.cam_out is not None), "could not be opened")
        need(not e.cam_out.in_use(), "claims to be in use")
        e.S.set("look.background", "none")
        time.sleep(1)
        cap = next((c for c in (cv2.VideoCapture(i, cv2.CAP_DSHOW) for i in range(4)) if c.isOpened()), None)
        need(cap, "Windows does not offer it to apps")
        try:
            good = wait(lambda: cap.read()[0] and e.cam_out.in_use(), 15)
            need(good, "no frames came through")
            got = None
            for _ in range(20):
                ok, got = cap.read()
            want = cv2.resize(e.program, (160, 90), interpolation=cv2.INTER_AREA).astype(int)
            diff = np.abs(cv2.resize(got, (160, 90), interpolation=cv2.INTER_AREA).astype(int) - want).mean()
            cv2.imwrite(str(Path(report or tmp / "x").with_suffix(".png")), got)
            need(diff < 12, "the picture is wrong (difference %.1f)" % diff)
        finally:
            cap.release()
        need(wait(lambda: not e.cam_out.in_use(), 15), "still in use after the app closed it")
        return "%dx%d, difference %.1f" % (got.shape[1], got.shape[0], diff)
    for name, f in (("phone link", connect), ("person and colour", picture), ("recording", record), ("editor", edit), ("two phones", two_phones), ("eye contact", eyes),
                    ("controllers", controllers_), ("secret hiding", secrets_),
                    ("captions", captions), ("window", window), *((("virtual camera", virtual_camera),) if camera else ())):
        step(name, f)
    e.stop()
    phone.close()
    lines.append("Self-test %s" % ("FAILED: " + ", ".join(bad) if bad else "passed"))
    print(lines[-1], flush=True)
    if report:
        Path(report).write_text("\n".join(lines + ["", "Log:"] + logs), encoding="utf-8")
    sys.stdout.flush()
    os._exit(1 if bad else 0)   # leftover worker threads must not keep a build waiting
