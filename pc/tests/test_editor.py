"""Editor: what is exported must match the selection, and secrets must be covered in every frame."""
import json, os, sys, time
import av, cv2, numpy as np, pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fokaldesk import editor, notes, redact
from fokaldesk.recorder import Recorder

SECRET = "GITHUB_TOKEN=ghp_AbCd1234EfGh5678IjKl9012MnOp3456"


def clip(path, seconds=6, draw=None, fps=20, size=(1280, 720)):
    w, h = size
    with av.open(str(path), "w") as c:
        v = c.add_stream("libx264", rate=fps); v.width, v.height, v.pix_fmt = w, h, "yuv420p"; v.options = {"crf": "14", "preset": "veryfast"}
        a = c.add_stream("aac", rate=48000, layout="mono")
        for i in range(seconds * fps):
            im = np.full((h, w, 3), 24, np.uint8)
            cv2.rectangle(im, (0, h - 30), (int(w * i / seconds / fps), h), (0, 0, 255), -1)       # a clock made of pixels
            if draw: draw(im, i / fps)
            for p in v.encode(av.VideoFrame.from_ndarray(im, "bgr24")): c.mux(p)
        t = np.arange(seconds * 48000) / 48000
        x = (np.sin(2 * np.pi * 440 * t) * (np.floor(t) % 2 == 1) * 12000).astype(np.int16)       # tone in odd seconds only
        for k in range(0, len(x), 1024):
            f = av.AudioFrame.from_ndarray(x[None, k:k + 1024], "s16", "mono"); f.sample_rate, f.pts = 48000, k
            for p in a.encode(f): c.mux(p)
        for s in (v, a):
            for p in s.encode(None): c.mux(p)
    return path


def frames(p):
    with av.open(str(p)) as c:
        return [(f.time, f.to_ndarray(format="bgr24")) for f in c.decode(video=0)]


def sound(p):
    with av.open(str(p)) as c:
        return np.concatenate([f.to_ndarray().reshape(-1, 1024 if False else f.samples)[0] for f in c.decode(audio=0)])


def test_trim_is_exact_and_in_sync(tmp_path):
    e = editor.Edit(clip(tmp_path / "a.mp4")); assert abs(e.length - 6) < .1
    e.start, e.end = 1.5, 4.5
    out = e.export(e.suggest()); f, x = frames(out), sound(out)
    assert out.name == "a edited.mp4" and len(f) == 60 and not list(tmp_path.glob("*.part*"))
    clock = (f[0][1][-10, :, 2] > 128).sum() / 1280 * 6; assert abs(clock - 1.5) < .08, clock
    assert abs(len(x) / 48000 - 3) < .08
    loud = [np.abs(x[int(48000 * a):int(48000 * b)]).mean() > .05 * np.abs(x).max() for a, b in ((.1, .4), (.6, 1.4), (1.6, 2.4), (2.6, 2.9))]
    assert loud == [True, False, True, False], loud        # 1.5-2 tone, 2-3 quiet, 3-4 tone, 4-4.5 quiet
    e.layout = "reel"; r = e.export(e.suggest()); assert frames(r)[0][1].shape == (1920, 1080, 3)
    with pytest.raises(ValueError): e.export(e.path)
    e.start = e.end; pytest.raises(ValueError, e.export, tmp_path / "x.mp4"); assert not (tmp_path / "x.mp4").exists()


def test_secret_check_finds_and_covers(tmp_path):
    def draw(im, t):
        if 1.7 <= t < 3.4:       # appears, and scrolls up while visible
            cv2.putText(im, SECRET, (60, int(420 - 90 * max(0, t - 2.4))), cv2.FONT_HERSHEY_SIMPLEX, .95, (235, 235, 235), 2, cv2.LINE_AA)
        cv2.putText(im, "build finished without errors", (60, 120), cv2.FONT_HERSHEY_SIMPLEX, .95, (235, 235, 235), 2, cv2.LINE_AA)
    p = clip(tmp_path / "s.mp4", 5, draw)
    seen = []
    r = editor.scan(p, ["token", "ip", "email", "card", "key"], progress=lambda f, n: seen.append(f))
    assert r and all(f["kind"] == "token" for f in r), r
    assert min(f["t0"] for f in r) <= 1.7 and max(f["t1"] for f in r) >= 3.4 and seen[-1] > .95
    assert "AbCd1234EfGh" not in json.dumps(r)                       # the result itself must not hold the secret
    e = editor.Edit(p); e.findings = r
    for t, im in frames(e.export(e.suggest())):
        text = " ".join(x for x, _, _ in redact.Reader.read(im)) if 1.6 < t < 3.5 and round(t * 20) % 3 == 0 else ""
        assert "1234EfGh" not in text and "ghp_AbCd" not in text, (t, text)
        if text: assert "finished" in text
    for f in r: f["on"] = False                                       # a finding can be switched off
    e.start, e.end = 1.9, 2.3
    assert any("ghp" in x for x, _, _ in redact.Reader.read(frames(e.export(e.suggest()))[2][1]))
    with pytest.raises(editor.Stopped): editor.scan(p, ["ip"], stop=lambda: True)


def test_reel_uses_the_scene_notes(tmp_path):
    def wide(im, t):
        im[:] = (200, 60, 20)
        if t < 2: im[500:700, 900:1240] = (40, 220, 40)               # the small camera picture
    p = clip(tmp_path / "w.mp4", 4, wide)
    clip(tmp_path / "w camera.mp4", 4, lambda im, t: im.__setitem__(slice(None), (30, 30, 230)))
    n = dict(scenes=[dict(t=0, scene="Picture in picture", screen=[0, 0, 1, 1], camera=[900 / 1280, 500 / 720, 1240 / 1280, 700 / 720]),
                     dict(t=2, scene="Screen", screen=[0, 0, 1, 1])], words=[], marks=[], camera="../w camera.mp4")
    notes.path_for(p).write_text(json.dumps(n))
    e = editor.Edit(p); assert e.camera and e.camera.name == "w camera.mp4" and e.camera.parent == tmp_path
    e.layout = "reel"; f = dict((round(t, 2), im) for t, im in frames(e.export(e.suggest())))
    im = f[1.0]; assert im[300, 540, 0] > 150 and im[1500, 540, 2] > 180          # screen above, camera file below
    e.camera = None; f = frames(e.export(e.suggest()))
    assert f[20][1][1300, 540, 1] > 180                                           # without that file: cut from the picture
    assert f[60][1][960, 540, 0] > 150 and f[60][1][100, 540].max() < 60          # screen alone sits in the middle


def test_captions_srt_and_chapters(tmp_path):
    W = lambda s, t, d=.3: [dict(t=round(t + i * d, 2), e=round(t + i * d + d * .9, 2), w=w) for i, w in enumerate(s.split())]
    words = W("today we attack a test network", 0) + W("first scan the subnet for open ports", 14) + W("that is all for now", 40)
    cues = editor.group(words); assert all(len(c["text"]) <= 40 and c["t1"] > c["t0"] for c in cues)
    assert " ".join(c["text"] for c in cues) == " ".join(w["w"] for w in words)
    assert all(a["t1"] <= b["t0"] for a, b in zip(cues, cues[1:]))
    s = editor.srt(cues, 13, 20); assert s.startswith("1\n00:00:01,000 --> ") and "today" not in s
    n = dict(scenes=[dict(t=0, scene="Camera"), dict(t=12, scene="Screen"), dict(t=15, scene="Camera"), dict(t=30, scene="Side by side"), dict(t=38, scene="Camera")],
             marks=[dict(t=33, text="The exploit")], words=words)
    ch = editor.chapters(n, 60); assert ch[0][0] == 0 and all(b[0] - a[0] >= 10 for a, b in zip(ch, ch[1:]))
    assert editor.chapter_text(ch) == "0:00 Today we attack a test network\n0:12 First scan the subnet for open\n0:30 The exploit"
    assert editor.chapter_text([(0, "A"), (3700, "B")]).endswith("1:01:40 B")
    e = editor.Edit(clip(tmp_path / "c.mp4", 2)); e.cues, e.burn = [dict(t0=.5, t1=1.2, text="hello from the test")], True
    f = frames(e.export(e.suggest())); read = lambda im: " ".join(x for x, _, _ in redact.Reader.read(im)).lower()
    assert "hello" in read(f[15][1]) and "hello" not in read(f[2][1])


def test_transcribe(tmp_path):
    class Fake:
        got = 0
        def SetWords(self, on): assert on
        def AcceptWaveform(self, b): self.got += len(b) // 2; return False
        def FinalResult(self): return json.dumps(dict(result=[dict(word="ok", start=.1, end=.4)]))
    k = Fake(); assert editor.transcribe(clip(tmp_path / "t.mp4", 3), recognizer=k) == [dict(t=.1, e=.4, w="ok")]
    assert abs(k.got / 16000 - 3) < .1
