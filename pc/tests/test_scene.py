import copy, os, sys, time
import cv2, numpy as np, pytest
from PIL import Image, ImageDraw, ImageFont
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fokaldesk import compose, redact, screen
from fokaldesk.settings import DEFAULTS

MONO = "consola.ttf" if os.name == "nt" else "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
ALL = ["token", "ip", "email", "card", "key"]


@pytest.mark.parametrize("text,hide", [
    ("export T=ghp_abcdEFGH1234567890abcdEFGH123456", "ghp_abcdEFGH1234567890abcdEFGH123456"),
    ("ssh root@10.20.30.44 -p 22", "10.20.30.44"), ("mail jane.doe@example.com now", "jane.doe@example.com"),
    ("aws AKIAIOSFODNN7EXAMPLE x", "AKIAIOSFODNN7EXAMPLE"), ("password = hunter22", "hunter22"),
    ("card 4111 1111 1111 1111 ok", "4111 1111 1111 1111"),
    ("x 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b", "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b")])
def test_finds(text, hide):
    i = text.index(hide); hit = set()
    for a, b in redact.find_secrets(text, ALL): hit |= set(range(a, b))
    assert set(range(i, i + len(hide))) <= hit


@pytest.mark.parametrize("text", ["the quick brown fox jumps", "version 2.5.1 released", "4111 1111 1111 1112",
    "/usr/share/applications/org/kde/konsole", "git commit -m 'fix parser'"])
def test_no_false_alarm(text): assert not redact.find_secrets(text, ALL)


def term(lines, w=1280, h=480):
    im = Image.new("RGB", (w, h), (20, 22, 28)); d = ImageDraw.Draw(im)
    f = ImageFont.truetype(MONO, 18)
    for i, s in enumerate(lines): d.text((40, 30 + i * 40), s, font=f, fill=(220, 220, 220))
    return np.asarray(im)[:, :, ::-1].copy()


def settle(r, im):
    for _ in range(600):
        out = r.process(im.copy())
        with r._lock: done = not r._dirty(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)).any()
        if done: return r.process(im.copy())
        time.sleep(.05)
    raise AssertionError("never settled")


def test_redaction_fails_closed_then_reveals_safe_text():
    r = redact.Redactor(); r.enabled = True
    a = term(["$ ls -la documents", "nothing secret here"])
    first = r.process(a.copy()); assert (first == (46, 38, 34)).all()          # unscanned: covered
    out = settle(r, a); assert np.array_equal(out, a)                           # safe: shown exactly
    b = term(["$ ls -la documents", "nothing secret here", "key ghp_abcdEFGH1234567890abcdEFGH1234", "host 192.168.44.17"])
    leak = r.process(b.copy()); new = np.abs(b.astype(int) - a).max(2) > 14
    assert new.any() and (leak[new] == (46, 38, 34)).all()                       # new text covered at once
    out = settle(r, b)
    assert np.array_equal(out[:90], b[:90])
    for y, text, n in ((110, "key ", 34), (150, "host ", 13)):
        ch = ImageFont.truetype(MONO, 18).getlength("0"); x0 = 40 + int(len(text) * ch); x1 = x0 + int(n * ch)
        assert (out[y + 2:y + 18, x0 + 1:x1 - 1] == (46, 38, 34)).all(), y
    assert np.array_equal(out[108:130, 40:66], b[108:130, 40:66])               # label still readable


def test_reader_failure_stays_covered():
    def bad(im): raise RuntimeError("x")
    r = redact.Redactor(bad); r.enabled = True; im = term(["hello"])
    r.process(im.copy()); time.sleep(.2); assert (r.process(im.copy()) == (46, 38, 34)).all() and r.error


def test_keys_hide_plain_typing():
    k = screen.Keys(); k.mode = "shortcuts"
    for c in "hunter2": k.event(True, c)
    assert k.current() == ""
    k.event(True, "Control_L"); k.event(True, "c"); assert k.current() == "Ctrl + C"


def test_scenes_and_vertical():
    c = compose.Composer(); S = {**copy.deepcopy(DEFAULTS["scene"]), "transition": 0}
    cam = np.full((1080, 1920, 3), 200, np.uint8); scr = np.full((1440, 2560, 3), 90, np.uint8)
    O = {**DEFAULTS["overlay"], "name_on": True, "name": "Asha Rao", "title": "Security", "timer_on": True}
    for n in compose.SCENES:
        S["current"] = n
        assert c.overlays(c.compose(cam, scr, S, 1920, 1080), O, "Ctrl + C").shape == (1080, 1920, 3)
        assert c.vertical(cam, scr, S, .5).shape == (1920, 1080, 3)
    S["current"] = "Picture in picture"; o = c.compose(cam, scr, S, 1920, 1080)
    assert o[60, 60, 0] == 90 and o[960, 1750, 0] == 200


@pytest.mark.skipif(os.name == "nt", reason="Linux only")
def test_wayland_sizes_and_messages(monkeypatch):
    from fokaldesk import portal
    for w, h in ((1920, 1080), (1366, 768), (3840, 2160), (801, 603), (300, 1400)):
        a, b = portal.picture_size(w, h); assert a % 4 == 0 and b % 2 == 0 and a <= 2560 and b <= 1602 and abs(a / b - w / h) < .02
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland"); monkeypatch.setattr(portal, "missing", lambda: "install x")
    s = screen.Screen(); s.start(); s._thread.join(5)
    assert s.frame is None and s.blocked and "install x" in s.error       # says why, never a black picture
    t = s._thread; s.start(); assert s._thread is t                       # does not nag
    s.retry(); assert not s.blocked and not s.error
