"""Hides secrets on screen before they reach the camera feed or a recording.

Text recognition takes a moment, so strict mode fails closed: anything that
changed since it was last scanned stays covered until it has been checked.
"""
import math, re, threading, time
from collections import Counter

import cv2
import numpy as np

TILE = 32
PATTERNS = {
    "token": [r"(?:gh[pousr]_|github_pat_|glpat-|npm_|hf_|xox[abprs]-|sk-|sk_live_|rk_live_|pypi-|dop_v1_)[\w-]{12,}",
              r"\b(?:AKIA|ASIA)[A-Z0-9]{12,}", r"AIza[\w-]{20,}", r"eyJ[\w-]{8,}[.,][\w-]{8,}(?:[.,][\w-]*)?",
              r"(?i)\b(?:bearer|basic)\s+[\w.~+/=-]{12,}",
              r"(?i)(?:passw(?:or)?d|passwd|pwd|secret|token|api[_-]?key|access[_-]?key)[\"']?\s*[:=]\s*[\"']?[^\s\"']{4,}"],
    "ip": [r"(?<![\d.])(?:\d{1,3}\s?[.,]\s?){3}\d{1,3}(?![\d.])", r"\b(?:[0-9a-fA-F]{1,4}:){4,7}[0-9a-fA-F]{1,4}\b"],
    "email": [r"[\w.+-]+\s?@\s?[\w-]+(?:\s?\.\s?[\w-]+)+"],
    "card": [r"\b(?:\d[ -]?){13,19}\b"],
    "key": [r"-{2,}\s*BEGIN[^-]*KEY.*"],
}


def luhn(s):
    d = [int(c) for c in s if c.isdigit()][::-1]
    total = sum(d[::2]) + sum(sum(divmod(2 * x, 10)) for x in d[1::2])
    return 13 <= len(d) <= 19 and total % 10 == 0


def entropy(s):
    return -sum(n / len(s) * math.log2(n / len(s)) for n in Counter(s).values())


def find_secrets(text, kinds, custom=""):
    """Character spans in text that should be hidden."""
    out = []
    for k in kinds:
        for p in PATTERNS.get(k, ()):
            for m in re.finditer(p, text):
                if k == "card" and not luhn(m.group()):
                    continue
                out.append(m.span())
    if "token" in kinds:   # long random-looking strings, whatever their format
        for m in re.finditer(r"[A-Za-z0-9+/_=-]{28,}", text):
            s = m.group()
            if entropy(s) > 3.6 and re.search(r"\d", s) and re.search(r"[A-Za-z]", s) and s.count("/") < 4:
                out.append(m.span())
    for term in filter(None, (t.strip() for t in custom.split(","))):
        out += [m.span() for m in re.finditer(re.escape(term), text, re.I)]
    return out


class Reader:
    _engine = None
    _lock = threading.Lock()

    @classmethod
    def _load(cls):
        if cls._engine is None:
            import logging
            from rapidocr import RapidOCR
            cls._engine = RapidOCR(params={"Global.log_level": "error"})
            logging.getLogger("RapidOCR").setLevel(logging.ERROR)

    @classmethod
    def read_line(cls, img):
        """Text of a picture that holds exactly one line. Many times faster than read()."""
        with cls._lock:
            cls._load()
            r = cls._engine(img, use_det=False, use_cls=False, use_rec=True)
        return r.txts[0] if r.txts and r.scores[0] > 0.6 else ""

    @classmethod
    def read(cls, img):
        """-> [(text, (x0, y0, x1, y1), [(word, (x0, x1)), ...])]"""
        with cls._lock:
            cls._load()
            r = cls._engine(img, return_word_box=True, use_cls=False)
        out = []
        if r.boxes is None:
            return out
        for i, (t, b) in enumerate(zip(r.txts, r.boxes)):
            words = []
            for w in (r.word_results[i] if r.word_results and i < len(r.word_results) else ()):
                if w and w[2]:
                    xs = [p[0] for p in w[2]]
                    words.append((w[0], (min(xs), max(xs))))
            out.append((t, (b[:, 0].min(), b[:, 1].min(), b[:, 0].max(), b[:, 1].max()), words))
        return out


def span_box(line, a, b):
    text, (x0, y0, x1, y1), words = line
    pos, lo, hi = 0, None, None
    for w, (wa, wb) in words:
        i = text.find(w, pos)
        if i < 0:
            continue
        pos = i + len(w)
        if i < b and pos > a:
            lo, hi = min(lo, wa) if lo is not None else wa, max(hi, wb) if hi is not None else wb
    ch = (x1 - x0) / max(len(text), 1)
    ea, eb = x0 + a * ch, x0 + b * ch
    if lo is None:
        lo, hi = ea - 2 * ch, eb + 2 * ch
    return lo - 8, y0 - 3, hi + 8, y1 + 3


class Redactor:
    def __init__(self, reader=None):
        self.read = reader or Reader.read
        self.enabled, self.strict, self.style = False, True, "solid"
        self.kinds, self.custom, self.manual = ["token", "ip", "email", "card", "key"], "", []
        self.boxes = []
        self.seen = self.prev = None
        self.latest = None
        self.error, self.scan_ms, self.hits = "", 0, 0
        self._wake, self._lock = threading.Event(), threading.Lock()
        self._thread = None
        self._cfg = None

    def configure(self, D):
        cfg = (tuple(D["kinds"]), D["custom"])
        self.enabled, self.strict, self.style = D["redact"], D["strict"], D["style"]
        self.kinds, self.custom, self.manual = D["kinds"], D["custom"], D["boxes"]
        if cfg != self._cfg:
            self._cfg, self.seen = cfg, None

    def cover(self, im, b):
        h, w = im.shape[:2]
        x0, y0, x1, y1 = (int(max(0, b[0])), int(max(0, b[1])), int(min(w, b[2])), int(min(h, b[3])))
        if x1 <= x0 or y1 <= y0:
            return
        r = im[y0:y1, x0:x1]
        if self.style == "pixelate":   # one tone per 24 px cell
            t = cv2.resize(r, (max(1, (x1 - x0) // 24), max(1, (y1 - y0) // 24)), interpolation=cv2.INTER_AREA)
            r[:] = cv2.resize(t, (x1 - x0, y1 - y0), interpolation=cv2.INTER_NEAREST)
        else:
            r[:] = (46, 38, 34)

    def process(self, im):
        h, w = im.shape[:2]
        for b in self.manual:   # fractions of the frame
            self.cover(im, (b[0] * w, b[1] * h, b[2] * w, b[3] * h))
        if not self.enabled:
            self.seen = None
            return im
        if self._thread is None:
            self._thread = threading.Thread(target=self._work, daemon=True, name="redact")
            self._thread.start()
        g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        with self._lock:
            dirty = self._dirty(g)
            boxes = list(self.boxes)
            # Only read areas that have stopped moving: video never settles, and
            # in strict mode it simply stays covered.
            moving = self._changed(g, self.prev) if self.prev is not None and self.prev.shape == g.shape else dirty
            self.prev = g
            still = dirty & ~moving
            if still.any():
                self.latest = (im.copy(), g, still)
                self._wake.set()
        for b in boxes:
            self.cover(im, b)
        if self.strict and dirty.any():
            for y in range(dirty.shape[0]):
                xs = np.flatnonzero(dirty[y])
                if len(xs):
                    for run in np.split(xs, np.flatnonzero(np.diff(xs) > 1) + 1):
                        self.cover(im, (run[0] * TILE, y * TILE, (run[-1] + 1) * TILE, (y + 1) * TILE))
        return im

    def _dirty(self, g):
        th, tw = -(-g.shape[0] // TILE), -(-g.shape[1] // TILE)
        if self.seen is None or self.seen.shape != g.shape:
            self.seen = np.zeros_like(g)
            self.fresh = np.ones((th, tw), bool)
            self.boxes = []
        return self._changed(g, self.seen) | self.fresh

    @staticmethod
    def _changed(a, b):
        h, w = a.shape
        th, tw = -(-h // TILE), -(-w // TILE)
        d = cv2.compare(cv2.absdiff(a, b), 14, cv2.CMP_GT)
        d = cv2.copyMakeBorder(d, 0, th * TILE - h, 0, tw * TILE - w, cv2.BORDER_CONSTANT, value=0)
        return cv2.resize(d.astype(np.float32), (tw, th), interpolation=cv2.INTER_AREA) > 0

    def _work(self):
        while True:
            self._wake.wait()
            with self._lock:
                job, self.latest = self.latest, None
                self._wake.clear()
            if job is None:
                continue
            im, g, dirty = job
            t0 = time.time()
            # scan whole-width bands so a secret is always read with its context
            rows = np.flatnonzero(dirty.any(1))
            for band in np.split(rows, np.flatnonzero(np.diff(rows) > 2) + 1):
                y0, y1 = max(0, int(band[0]) * TILE - 16), min(im.shape[0], (int(band[-1]) + 1) * TILE + 16)
                try:
                    found = self.analyse(self.read(im[y0:y1]))
                    self.error = ""
                except Exception as e:   # stay covered if reading fails
                    self.error = "Text recognition unavailable: %s" % e
                    time.sleep(1)
                    break
                with self._lock:
                    if self.seen is None or self.seen.shape != g.shape:
                        break
                    a, b = int(band[0]) * TILE, min(im.shape[0], (int(band[-1]) + 1) * TILE)
                    new = [(x, t + y0, X, B + y0) for x, t, X, B in found]
                    self.boxes = [q for q in self.boxes if q[3] <= y0 or q[1] >= y1] + new
                    ok = dirty[band[0]:band[-1] + 1]
                    m = np.repeat(np.repeat(ok, TILE, 0), TILE, 1)[:b - a, :g.shape[1]]
                    np.copyto(self.seen[a:b], g[a:b], where=m)
                    self.fresh[band[0]:band[-1] + 1] &= ~ok
                    self.hits = len(self.boxes)
            self.scan_ms = (time.time() - t0) * 1000

    def analyse(self, lines):
        if "all" in self.kinds:
            return [(b[0] - 6, b[1] - 4, b[2] + 6, b[3] + 4) for _, b, _ in lines]
        out, in_key, carry = [], False, None
        for ln in sorted(lines, key=lambda l: (l[1][1], l[1][0])):
            text, box, _ = ln
            spans = find_secrets(text, self.kinds, self.custom)
            if "key" in self.kinds:
                if re.search(r"BEGIN[^-]*KEY", text):
                    in_key = True
                if in_key:
                    spans.append((0, len(text)))
                if re.search(r"END[^-]*KEY", text):
                    in_key = False
            # a secret that ran to the end of a line may wrap onto the next one
            if carry and 0 < box[1] - carry[1] < 1.6 * (carry[3] - carry[1]) and abs(box[0] - carry[0]) < 30:
                m = re.match(r"[\w+/=.~-]{6,}", text)
                if m:
                    spans.append(m.span())
            carry = box if len(text) >= 60 and any(b >= len(text) - 1 and b - a >= 12 for a, b in spans) else None
            out += [span_box(ln, a, b) for a, b in spans]
        return out


class CameraRedactor(Redactor):
    """For the camera feed: hides all readable text (screens, badges, papers).

    A moving picture never settles, so boxes are refreshed continuously and
    held for a while. Best effort only; it is not fail-closed.
    """

    def process(self, im):
        if self._thread is None:
            self._thread = threading.Thread(target=self._scan, daemon=True, name="redact-cam")
            self._thread.start()
        if self.latest is None:
            self.latest = im.copy()
            self._wake.set()
        now = time.time()
        self.boxes = [b for b in self.boxes if b[4] > now]
        if self.boxes:
            im = im.copy()
            for b in self.boxes:
                self.cover(im, b)
        return im

    def _scan(self):
        while True:
            self._wake.wait()
            self._wake.clear()
            im, s = self.latest, 1.0
            try:
                if im.shape[1] > 1280:
                    s = im.shape[1] / 1280
                    im = cv2.resize(im, None, fx=1 / s, fy=1 / s, interpolation=cv2.INTER_AREA)
                t = time.time()
                r = self.read(im)
                hold = time.time() + max(1.5, 3 * (time.time() - t))
                self.boxes = [b for b in self.boxes if b[4] > time.time()] + [
                    ((b[0] - 14) * s, (b[1] - 10) * s, (b[2] + 14) * s, (b[3] + 10) * s, hold) for _, b, _ in r]
                self.error = ""
            except Exception as e:
                self.error = "Text recognition unavailable: %s" % e
                time.sleep(1)
            self.latest = None
