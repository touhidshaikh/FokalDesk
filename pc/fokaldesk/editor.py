"""Edits finished recordings: trim, captions, vertical reels, chapters, and a check for secrets that slipped through."""
import copy, json, re, threading, time
from fractions import Fraction
from pathlib import Path

import av
import cv2
import numpy as np

from . import notes, speech
from .compose import Composer, font, stamp
from .look import cover, fit_box
from .recorder import SR, best_encoder
from .redact import Reader, Redactor, find_secrets, span_box

KINDS = {"token": "Token or password", "ip": "IP address", "email": "Email address", "card": "Card number", "key": "Private key",
         "custom": "Your own word", "manual": "Added by hand"}


class Stopped(Exception):
    pass


class Source:
    """A video that can be read anywhere. Not thread safe: use one per thread."""

    def __init__(self, path):
        self.path = Path(path)
        self.c = av.open(str(path))
        if not self.c.streams.video:
            self.c.close()
            raise ValueError("there is no picture in this file")
        self.v = self.c.streams.video[0]
        self.v.thread_type = "AUTO"
        self.w, self.h = self.v.codec_context.width, self.v.codec_context.height
        self.fps = float(self.v.average_rate or 30)
        self.start = float((self.v.start_time or 0) * self.v.time_base)
        d = self.v.duration * self.v.time_base if self.v.duration else (self.c.duration or 0) / av.time_base
        self.length = float(d)
        self.sound = bool(self.c.streams.audio)
        self.it, self.last, self.at, self.next = None, None, -1.0, None

    def _decode(self):
        for f in self.c.decode(self.v):
            if f.pts is not None:
                yield float(f.pts * self.v.time_base) - self.start, f

    def seek(self, t):
        self.c.seek(max(0, int((t + self.start) / self.v.time_base)), stream=self.v, backward=True)
        self.it, self.last, self.at, self.next = self._decode(), None, -1.0, None

    def frame(self, t):
        """The picture that is on screen at time t."""
        t = max(0.0, t)
        if self.it is None or t < self.at - 1e-3 or t > self.at + 2.5:
            self.seek(t)
        while True:
            if self.next is None:
                self.next = next(self.it, None)
            if self.next is None or (self.next[0] > t + 1e-3 and self.last is not None):
                break
            self.at, f = self.next
            self.last, self.next = f, None
        return None if self.last is None else self.last.to_ndarray(format="bgr24")

    def close(self):
        self.c.close()


# -- secrets -------------------------------------------------------------------
def classify(text, kinds, custom=""):
    """[(kind, start, end)] without the same place twice."""
    out = []
    for k in kinds:
        for a, b in find_secrets(text, [k]):
            if not any(x < b and a < y for _, x, y in out):
                out.append((k, a, b))
    out += [("custom", a, b) for a, b in find_secrets(text, [], custom)]
    return out


def mask(s):
    """Enough to recognise it, not enough to use it."""
    s = s.strip()
    return s[:4] + "\u2022" * min(8, max(3, len(s) - 4)) if len(s) > 8 else s[:1] + "\u2022" * 4


def read_secrets(img, kinds, custom, read=Reader.read):
    """[(kind, masked text, (x0, y0, x1, y1) as fractions)]"""
    h, w = img.shape[:2]
    lines, out, in_key = sorted(read(img), key=lambda l: (l[1][1], l[1][0])), [], False
    for ln in lines:
        text = ln[0]
        spans = classify(text, kinds, custom)
        if "key" in kinds:
            in_key = in_key or bool(re.search(r"BEGIN[^-]*KEY", text))
            if in_key:
                spans = [("key", 0, len(text))]
            if re.search(r"END[^-]*KEY", text):
                in_key = False
        for k, a, b in spans:
            x0, y0, x1, y1 = span_box(ln, a, b)
            box = tuple(round(float(np.clip(v, 0, 1)), 4) for v in ((x0 - 4) / w, (y0 - 3) / h, (x1 + 4) / w, (y1 + 3) / h))
            out.append((k, mask(text[a:b]), box))
    return out


def overlap(a, b):
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    return w * h / min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))


def scan(path, kinds, custom="", progress=lambda f, found: None, stop=lambda: False, every=0.5, read=Reader.read):
    """Reads the video like a person would, but every line of it.

    A frame is read whenever the picture has changed since the last one read, at most twice a second. A finding covers
    the time from the last frame without it to the next frame without it, so nothing between two looks is left open.
    -> [{"kind", "text", "t0", "t1", "boxes": [[t, x0, y0, x1, y1], ...], "on"}]
    """
    src = Source(path)
    open_, done, last, t, seen_at = [], [], None, 0.0, 0.0
    try:
        while t < src.length + every:
            if stop():
                raise Stopped()
            img = src.frame(min(t, max(src.length - 0.02, 0)))
            if img is None:
                break
            g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            if last is None or np.count_nonzero(cv2.absdiff(g, last) > 14) > 24:
                last = g
                now = read_secrets(img, kinds, custom, read)
                still = []
                for k, text, box in now:
                    f = next((o for o in open_ if o["kind"] == k and o not in still and
                              (overlap(o["boxes"][-1][1:], box) > 0.3 or o["text"] == text and abs(o["boxes"][-1][1] - box[0]) < 0.05)), None)
                    if f is None:
                        f = dict(kind=k, text=text, t0=max(0.0, seen_at if seen_at < t else t - every), t1=t, boxes=[], on=True)
                    f["boxes"].append([round(t, 2), *box])
                    still.append(f)
                for o in open_:
                    if o not in still:
                        o["t1"] = t
                        done.append(o)
                open_ = still
            for o in open_:
                o["t1"] = t
            seen_at = t
            progress(min(1.0, t / max(src.length, 0.1)), len(done) + len(open_))
            t += every
    finally:
        src.close()
    for o in open_:
        o["t1"] = src.length + 1
    r = done + open_
    r.sort(key=lambda f: f["t0"])
    for f in r:
        f["t0"], f["t1"] = round(f["t0"], 2), round(f["t1"], 2)
    return r


def cover_at(finding, t):
    """The boxes to hide at time t. While a line moves, both its old and its new place are hidden, and all between."""
    if not finding["on"] or not finding["t0"] - 0.05 <= t <= finding["t1"] + 0.05:
        return None
    b = finding["boxes"]
    i = max([n for n, x in enumerate(b) if x[0] <= t], default=0)
    near = [b[i]] + ([b[i + 1]] if i + 1 < len(b) else [])
    return [min(x[1] for x in near), min(x[2] for x in near), max(x[3] for x in near), max(x[4] for x in near)]


# -- captions ------------------------------------------------------------------
def group(words, longest=34, seconds=3.2):
    """Words with times -> short lines that can be read at a glance."""
    out, cur = [], []

    def flush():
        if cur:
            out.append(dict(t0=round(cur[0]["t"], 2), t1=round(max(cur[-1]["e"], cur[0]["t"] + 0.6), 2), text=" ".join(w["w"] for w in cur)))
            cur.clear()
    for w in words:
        if cur and (sum(len(x["w"]) + 1 for x in cur) + len(w["w"]) > longest or w["t"] - cur[-1]["e"] > 0.7 or w["e"] - cur[0]["t"] > seconds):
            flush()
        cur.append(w)
    flush()
    for a, b in zip(out, out[1:]):
        a["t1"] = min(a["t1"] + 0.25, b["t0"]) if b["t0"] > a["t1"] else b["t0"]
    return out


def transcribe(path, progress=lambda f: None, stop=lambda: False, recognizer=None, lang="en-us"):
    """Words with times, transcribed on this computer."""
    recognizer = recognizer or speech.recognizer(lang)
    recognizer.SetWords(True)
    words = []

    def take(js):
        words.extend(dict(t=w["start"], e=w["end"], w=w["word"]) for w in json.loads(js).get("result", ()))
    with av.open(str(path)) as c:
        if not c.streams.audio:
            raise ValueError("this video has no sound")
        a = c.streams.audio[0]
        length = float(a.duration * a.time_base) if a.duration else (c.duration or 1) / av.time_base
        rs = av.AudioResampler("s16", "mono", 16000)
        for f in c.decode(a):
            if stop():
                raise Stopped()
            for o in rs.resample(f):
                if recognizer.AcceptWaveform(o.to_ndarray().tobytes()):
                    take(recognizer.Result())
            progress(min(1.0, (f.time or 0) / max(length, 0.1)))
        take(recognizer.FinalResult())
    return words


def quiet(path, longest=0.9, keep=0.25, progress=lambda f: None, stop=lambda: False):
    """Pauses as [(start, end)], leaving a breath of `keep` seconds on both sides. What counts as quiet is measured from
    the recording itself, so a noisy room works too."""
    level = []
    with av.open(str(path)) as c:
        if not c.streams.audio:
            raise ValueError("this video has no sound")
        a, v = c.streams.audio[0], c.streams.video[0] if c.streams.video else None
        zero = float((v.start_time or 0) * v.time_base) if v else 0.0
        length = float(a.duration * a.time_base) if a.duration else (c.duration or 1) / av.time_base
        rs, buf, first = av.AudioResampler("flt", "mono", 16000), np.zeros(0, np.float32), None
        for f in c.decode(a):
            if stop():
                raise Stopped()
            first = float(f.time or 0) - zero if first is None else first
            buf = np.concatenate([buf] + [o.to_ndarray().ravel() for o in rs.resample(f)])
            n = len(buf) // 320            # 20 ms
            level += list(10 * np.log10((buf[:n * 320].reshape(-1, 320) ** 2).mean(1) + 1e-9))
            buf = buf[n * 320:]
            progress(min(1.0, (f.time or 0) / max(length, 0.1)))
    if not level:
        return []
    lv = np.array(level)
    floor, loud = np.percentile(lv, 10), np.percentile(lv, 95)
    if loud - floor < 12:          # no clear difference between talking and not
        return []
    low = lv < max(min(floor + 0.35 * (loud - floor), loud - 15), -70)
    out, i = [], 0
    edges = np.flatnonzero(np.diff(np.concatenate([[0], low.astype(int), [0]])))
    for i in range(0, len(edges), 2):
        a, b = first + edges[i] * 0.02, first + edges[i + 1] * 0.02
        if b - a >= longest:
            out.append((round(max(0.0, a + keep), 2), round(b - keep, 2)))
    return out


def srt(cues, start=0.0, end=1e9):
    def stamp_(t):
        ms = round(max(0, t) * 1000)
        return "%02d:%02d:%02d,%03d" % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, ms % 1000)
    keep = [c for c in cues if c["t1"] > start and c["t0"] < end and c["text"].strip()]
    return "\n".join("%d\n%s --> %s\n%s\n" % (i + 1, stamp_(c["t0"] - start), stamp_(min(c["t1"], end) - start), c["text"].strip())
                     for i, c in enumerate(keep))


# -- chapters ------------------------------------------------------------------
def chapters(n, length, start=0.0, end=None):
    """YouTube chapters from scene changes, marks and what was said. YouTube needs three or more, the first at 0:00,
    each at least ten seconds long."""
    end = length if end is None else end
    pts = [(s["t"], None, s["scene"]) for s in n["scenes"]] + [(m["t"], m.get("text") or None, "") for m in n["marks"]]
    pts = sorted([(max(t, start) - start, name, sc) for t, name, sc in pts if t < end - 5], key=lambda p: p[0])
    before = [p for p in pts if p[0] <= 0]
    pts = [(0.0, before[-1][1] if before else None, before[-1][2] if before else "")] + [p for p in pts if p[0] > 0]
    out = []
    for t, name, sc in pts:
        if out and t - out[-1][0] < 10:
            if name:      # a mark made by hand wins over a scene change close by
                out[-1] = (out[-1][0], name)
            continue
        if name is None:
            said = [w["w"] for w in n["words"] if t + start - 0.3 <= w["t"] <= t + start + 12][:6]
            name = " ".join(said).capitalize() if len(said) >= 3 else {"Camera": "Introduction" if t == 0 else "Talk", "Screen": "Demo",
                                                                      "Picture in picture": "Demo", "Side by side": "Demo", "Break": "Break"}.get(sc, sc or "Start")
        if not out or name != out[-1][1]:
            out.append((t, name))
    while len(out) > 1 and end - start - out[-1][0] < 10:
        out.pop()
    return out


def chapter_text(ch):
    long = ch and ch[-1][0] >= 3600
    return "\n".join(("%d:%02d:%02d %s" % (t // 3600, t // 60 % 60, t % 60, n)) if long else "%d:%02d %s" % (t // 60, t % 60, n) for t, n in ch)


# -- the edit ------------------------------------------------------------------
class Edit:
    def __init__(self, path):
        self.path = Path(path)
        s = Source(path)
        self.w, self.h, self.fps, self.length, self.sound = s.w, s.h, s.fps, s.length, s.sound
        s.close()
        self.start, self.end = 0.0, self.length
        self.layout = "wide"                    # wide or reel
        self.notes = notes.load(path)
        cam = self.path.parent / self.notes["camera"] if self.notes["camera"] else None
        self.camera = cam if cam and cam.is_file() else None
        self.cues, self.burn = [], bool(self.notes["words"])
        self.findings, self.style, self.scanned = [], "solid", False
        self.face = None                        # x0, y0, x1, y1 of the face in the picture, set by hand
        self.quality = 20
        self.cuts = []                          # removed parts as [start, end], sorted, never touching
        self.regroup()
        self._sprites = {}
        self._cover = Redactor(reader=lambda im: [])
        self._subject = (0.5, -9.0)

    # -- removed parts ----------------------------------------------------------
    def cut(self, a, b):
        a, b = max(0.0, a), min(self.length, b)
        if b - a < 0.02:
            return
        rest = [c for c in self.cuts if c[1] < a - 0.02 or c[0] > b + 0.02]
        hit = [c for c in self.cuts if c not in rest]
        self.cuts = sorted(rest + [[round(min([a] + [c[0] for c in hit]), 3), round(max([b] + [c[1] for c in hit]), 3)]])

    def uncut(self, a, b):
        """Brings back whatever was removed between a and b."""
        out = []
        for x, y in self.cuts:
            out += [[p, q] for p, q in ((x, min(y, a)), (max(x, b), y)) if q - p > 0.02]
        self.cuts = out

    def is_cut(self, t):
        return any(a <= t < b for a, b in self.cuts)

    def pieces(self):
        """What is kept, as [(start, end)] in the recording."""
        out, at, end = [], max(0.0, self.start), min(self.length, self.end)
        for a, b in self.cuts:
            if b <= at or a >= end:
                continue
            if a - at > 0.02:
                out.append((at, a))
            at = max(at, b)
        if end - at > 0.02:
            out.append((at, end))
        return out

    def kept(self):
        return sum(b - a for a, b in self.pieces())

    def to_result(self, t):
        """Time in the recording -> time in the finished video."""
        return sum(max(0.0, min(t, b) - a) for a, b in self.pieces() if t > a)

    def to_source(self, o):
        """Time in the finished video -> time in the recording."""
        p = self.pieces()
        for a, b in p:
            if o < b - a - 1e-6:
                return a + max(0.0, o)
            o -= b - a
        return p[-1][1] if p else self.start

    def words(self, kept=True):
        return [w for w in self.notes["words"] if not (kept and self.is_cut((w["t"] + w["e"]) / 2))]

    def word_span(self, i, j):
        """The time of words i to j. The cut runs from the middle of the gap before to the middle of the gap after, so the
        next word is not clipped, but takes no more than 0.15 s of a long pause."""
        w = self.notes["words"]
        a, b = w[i]["t"], w[j]["e"]
        before = w[i - 1]["e"] if i else 0.0
        after = w[j + 1]["t"] if j + 1 < len(w) else self.length
        return max((a + before) / 2, a - 0.15) if before < a else a, min((b + after) / 2, b + 0.15) if after > b else b

    def fillers(self):
        """Places of um, uh and the like, as word numbers."""
        return [i for i, w in enumerate(self.notes["words"]) if w["w"].lower().strip(".,") in speech.FILLERS and not self.is_cut((w["t"] + w["e"]) / 2)]

    def regroup(self):
        """Captions again from the words that are left. Lines corrected by hand stay as they are."""
        fixed = {(c.get("was"), c["t0"]): c["text"] for c in self.cues if c.get("was") not in (None, c["text"])}
        self.cues = group(self.words())
        for c in self.cues:
            c["was"] = c["text"]
            c["text"] = fixed.get((c["was"], c["t0"]), c["text"])

    def srt(self):
        keep = []
        for c in self.cues:
            a, b = self.to_result(c["t0"]), self.to_result(c["t1"])
            if b - a > 0.05:
                keep.append(dict(c, t0=a, t1=b))
        return srt(keep)

    def chapters(self):
        n = self.notes
        at = lambda x: dict(x, t=self.to_result(x["t"]))
        return chapters(dict(n, scenes=[at(s) for s in n["scenes"]], marks=[at(m) for m in n["marks"] if not self.is_cut(m["t"])],
                             words=[at(w) for w in self.words() if self.start <= w["t"] <= self.end]), self.kept())

    def snapshot(self):
        """A copy for a background job, so changes made meanwhile cannot disturb it."""
        e = copy.copy(self)
        e.cues, e.findings, e.cuts = copy.deepcopy(self.cues), copy.deepcopy(self.findings), copy.deepcopy(self.cuts)
        e._sprites, e._subject, e._cover = {}, (0.5, -9.0), Redactor(reader=lambda im: [])
        e.__dict__.pop("_eyes", None)
        return e

    def scene_at(self, t):
        s = None
        for x in self.notes["scenes"]:
            if x["t"] > t + 0.02:
                break
            s = x
        return s

    def _hide(self, img, t):
        self._cover.style = self.style
        h, w = img.shape[:2]
        for f in self.findings:
            b = cover_at(f, t)
            if b:
                self._cover.cover(img, (b[0] * w, b[1] * h, b[2] * w, b[3] * h))
        return img

    def _caption(self, img, t):
        c = next((c for c in self.cues if c["t0"] <= t < c["t1"] and c["text"].strip()), None) if self.burn else None
        if c is None:
            return
        H, W = img.shape[:2]
        reel = H > W
        px = W // 15 if reel else H // 22
        key = (c["text"], px)
        if key not in self._sprites:
            if len(self._sprites) > 40:
                self._sprites.clear()
            f, lines = font(px, "Bold" if reel else "SemiBold"), [""]
            for w in c["text"].split():
                if lines[-1] and f.getlength(lines[-1] + " " + w) > W * 0.82:
                    lines.append("")
                lines[-1] = (lines[-1] + " " + w).strip()
            self._sprites[key] = Composer.pill("\n".join(lines), px, (12, 13, 16), "Bold" if reel else "SemiBold", 214)
        sp = self._sprites[key]
        y = int(H * 0.70) if reel else H - sp[0].shape[0] - H // 14
        stamp(img, sp, (W - sp[0].shape[1]) // 2, y)

    def _face_x(self, cam, t):
        """Where the person is, looked up twice a second and followed smoothly."""
        x, at = self._subject
        if abs(t - at) >= 0.5:
            if not hasattr(self, "_eyes"):
                from .gaze import EyeContact
                self._eyes = EyeContact()
                self._eyes._load()
            r = self._eyes.find(cam)
            if r:
                n = r[0] / cam.shape[1]
                x = n if at < 0 or t < at else x + 0.4 * (n - x)
            self._subject = (x, t)
        return x

    def _reel(self, img, cam, t, W=1080, H=1920):
        s = self.scene_at(t)
        h, w = img.shape[:2]
        cut = lambda b: img[int(b[1] * h):max(int(b[3] * h), int(b[1] * h) + 2), int(b[0] * w):max(int(b[2] * w), int(b[0] * w) + 2)]
        face = self.face or (s or {}).get("camera")
        if s and s.get("screen") or self.face:
            screen = cut(s["screen"]) if s and s.get("screen") else img
            sh = min(W * screen.shape[0] // screen.shape[1], H * 6 // 10)
            out = np.full((H, W, 3), (29, 24, 22), np.uint8)
            who = cam if cam is not None else cut(face) if face else None
            if who is None:       # the screen alone: centred
                out[(H - sh) // 2:(H - sh) // 2 + sh] = fit_box(screen, W, sh, (29, 24, 22))
                return out
            out[:sh] = fit_box(screen, W, sh, (29, 24, 22))
            ph, pw = H - sh, W
            if cam is not None:
                cw = min(cam.shape[1], cam.shape[0] * pw // ph)
                x = int(np.clip(self._face_x(cam, t) * cam.shape[1] - cw / 2, 0, cam.shape[1] - cw))
                who = cam[:, x:x + cw]
            out[sh:] = cover(who, pw, ph)
            return out
        pic = cam if cam is not None and s and s["scene"] == "Camera" else img
        if s and s["scene"] == "Break":
            return fit_box(img, W, H, (29, 24, 22))
        ph, pw = pic.shape[:2]
        cw = min(pw, ph * W // H)
        x = int(np.clip(self._face_x(pic, t) * pw - cw / 2, 0, pw - cw))
        return cover(pic[:, x:x + cw], W, H)

    def render(self, img, cam, t):
        """One finished frame."""
        img = self._hide(img.copy(), t)
        if self.layout == "reel":
            img = self._reel(img, cam, t)
        self._caption(img, t)
        return img

    @property
    def size(self):
        return (1080, 1920) if self.layout == "reel" else (self.w & ~1, self.h & ~1)

    def suggest(self):
        n = self.path.with_name("%s %s.mp4" % (self.path.stem, "reel" if self.layout == "reel" else "edited"))
        i = 2
        while n.exists():
            n = n.with_name("%s %s %d.mp4" % (self.path.stem, "reel" if self.layout == "reel" else "edited", i))
            i += 1
        return n

    def export(self, out, progress=lambda f: None, stop=lambda: False):
        out = Path(out)
        if out.resolve() == self.path.resolve():
            raise ValueError("choose a new file, so the original is kept")
        tmp = out.with_name(out.stem + ".part.mp4")
        try:
            self._export(tmp, progress, stop)
            tmp.replace(out)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        return out

    def _export(self, out, progress, stop):
        W, H = self.size
        length = self.kept()
        if length < 0.2:
            raise ValueError("the selection is too short")
        src = Source(self.path)
        cam = Source(self.camera) if self.camera and self.layout == "reel" else None
        fps = Fraction(round(min(max(src.fps, 10), 60) * 1000), 1000).limit_denominator(1001)
        o = av.open(str(out), "w", options={"movflags": "+faststart"})
        name = best_encoder()
        v = o.add_stream(name, rate=fps)
        cc = v.codec_context
        cc.width, cc.height, cc.pix_fmt, cc.time_base = W, H, "nv12" if name == "h264_qsv" else "yuv420p", Fraction(1, 90000)
        cc.options = {"libx264": {"preset": "fast", "crf": str(self.quality)}, "h264_nvenc": {"rc": "vbr", "cq": str(self.quality), "b": "0"},
                      "h264_qsv": {"global_quality": str(self.quality)}}[name]
        a = o.add_stream("aac", rate=SR, layout="stereo") if src.sound else None
        if a:
            a.codec_context.bit_rate = 192_000
        snd = self.joined() if a else iter(())
        try:
            n, total, heard = 0, int(length * fps), 0.0
            for n in range(max(total, 1)):
                if stop():
                    raise Stopped()
                t = self.to_source(n / float(fps))
                img = src.frame(t)
                if img is None:
                    break
                pic = self.render(img, cam.frame(t) if cam else None, t)
                f = av.VideoFrame.from_ndarray(np.ascontiguousarray(pic[:H, :W]), "bgr24")
                f.pts, f.time_base = round(n * 90000 / fps), Fraction(1, 90000)
                for p in v.encode(f):
                    o.mux(p)
                while a and heard <= n / float(fps) + 0.5:
                    fr = next(snd, None)
                    if fr is None:
                        break
                    heard = fr.pts / SR
                    for p in a.encode(fr):
                        o.mux(p)
                progress((n + 1) / max(total, 1))
            for fr in snd:
                for p in a.encode(fr):
                    o.mux(p)
            for s in filter(None, (v, a)):
                for p in s.encode(None):
                    o.mux(p)
        finally:
            o.close()
            src.close()
            if cam:
                cam.close()

    def joined(self, start=None):
        """The sound of all kept parts in a row, from `start` in the recording. Joints fade for 5 ms so they do not click."""
        sent, n = 0, SR // 200
        ramp = np.repeat(np.linspace(0, 1, n), 2)
        pieces = [(max(a, start or 0), b) for a, b in self.pieces() if b > (start or 0) + 0.02]
        for i, (a, b) in enumerate(pieces):
            last, first = None, i > 0
            for f in self._sound(a, b):
                x = f.to_ndarray().reshape(1, -1).copy()
                if first and x.shape[1] >= 2 * n:
                    x[0, :2 * n] = x[0, :2 * n] * ramp
                first = False
                if last is not None:
                    yield self._frame(last, sent)
                    sent += last.shape[1] // 2
                last = x
            if last is not None:
                if i + 1 < len(pieces) and last.shape[1] >= 2 * n:
                    last[0, -2 * n:] = last[0, -2 * n:] * ramp[::-1]
                yield self._frame(last, sent)
                sent += last.shape[1] // 2

    @staticmethod
    def _frame(x, at):
        f = av.AudioFrame.from_ndarray(np.ascontiguousarray(x), "s16", "stereo")
        f.sample_rate, f.pts, f.time_base = SR, at, Fraction(1, SR)
        return f

    def _sound(self, start, end):
        """The chosen part of the sound as 48 kHz frames that begin at zero, silence where there is none."""
        rs, want, sent = av.AudioResampler("s16", "stereo", SR), int((end - start) * SR), 0

        def make(x):
            nonlocal sent
            for i in range(0, x.shape[1], 2 * 4096):
                p = x[:, i:i + 2 * 4096]
                f = av.AudioFrame.from_ndarray(np.ascontiguousarray(p), "s16", "stereo")
                f.sample_rate, f.pts, f.time_base = SR, sent, Fraction(1, SR)
                sent += p.shape[1] // 2
                yield f
        with av.open(str(self.path)) as c:
            s = c.streams.audio[0]
            v = c.streams.video[0]
            zero = float((v.start_time or 0) * v.time_base)
            c.seek(max(0, int((start + zero) / s.time_base)), stream=s, backward=True)
            for f in c.decode(s):
                t = float(f.pts * s.time_base) - zero
                f.pts = None
                for r in rs.resample(f):
                    x = r.to_ndarray().reshape(1, -1)
                    at = round((t - start) * SR)      # where this belongs in the result
                    t += r.samples / SR
                    if at > sent + SR // 50:
                        yield from make(np.zeros((1, 2 * min(at - sent, want - sent)), np.int16))
                    skip = max(0, sent - at) if at < sent and (at < 0 or sent - at > SR // 50) else 0
                    x = x[:, 2 * skip:][:, :2 * max(0, want - sent)]
                    if x.shape[1]:
                        yield from make(x)
                if sent >= want:
                    return


class Job:
    """Runs one long task at a time in the background."""

    def __init__(self):
        self._stop = threading.Event()
        self.name, self.part, self.note, self.running = "", 0.0, "", False
        self.began = 0.0

    def start(self, name, work, done):
        """work(progress, stop) -> result; done(result, error) is called from the worker."""
        if self.running:
            return False
        self._stop.clear()
        self.name, self.part, self.note, self.running, self.began = name, 0.0, "", True, time.time()

        def go():
            r = err = None
            try:
                r = work(self._progress, self._stop.is_set)
            except Stopped:
                err = "Stopped"
            except Exception as e:
                err = str(e) or type(e).__name__
            self.running = False
            done(r, err)
        threading.Thread(target=go, daemon=True, name="editor-job").start()
        return True

    def _progress(self, f, found=None):
        self.part = f
        if found is not None:
            self.note = "%d found so far" % found

    def left(self):
        return (time.time() - self.began) * (1 - self.part) / self.part if self.part > 0.03 else None

    def stop(self):
        self._stop.set()
