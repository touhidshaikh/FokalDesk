"""Terminal mode: zooms to the command being typed and shows it large.

It reads the command from the picture, after secrets were covered, and never looks at the keyboard. So a password that
the terminal does not show cannot appear here either.
"""
import re, threading, time

import cv2
import numpy as np

from .redact import Reader

SIGN = re.compile(r"(PS [A-Za-z]:[^>]*>|[A-Za-z]:\\[^>]*>|[$#%\u276f\u279c\u00bb])\s*")


ARROW = re.compile(r"^\W{0,2}?[>\u203a\u276f\u25a1]\s+(\S.*)$")


def command(line):
    """What stands after the prompt, or None if this is not a prompt line."""
    m = ARROW.match(line)
    if m:
        return m.group(1).strip()
    for m in SIGN.finditer(line[:90]):
        before, sign, rest = line[:m.start()], m.group(1), line[m.end():].strip()
        if sign in "$#%" and before:       # "costs 5% more" is not a prompt; "user@host:~$" is
            if not (re.search(r"[\]\)~/:\u2500\u2514L-]\s*$", before) or re.search(r"\w@\w", before) or
                    len(before.strip()) < 3 and line[m.start() + 1:m.start() + 2].isspace()):       # a misread box line
                continue
        elif sign in "$#%" and not line[m.start() + 1:m.start() + 2].isspace():
            continue
        return rest or None
    return None


class TermDemo:
    def __init__(self, reader=None):
        self.read, self.on = reader or Reader.read_line, False
        self.text, self.at, self.until = "", None, 0.0
        self.last, self.job, self.error = None, None, ""
        self.when = 0.0
        self.wake, self.thread = threading.Event(), None

    def feed(self, im):
        """im: the screen, with secrets already covered."""
        now = time.monotonic()
        if not self.on:
            self.last = None
            return
        if now - self.when < 0.15 or self.job is not None:
            return
        self.when = now
        g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        old, self.last = self.last, g
        if old is None or old.shape != g.shape:
            return
        d = cv2.absdiff(g, old) > 24
        rows = np.flatnonzero(d.any(1))
        if not len(rows):
            return
        # The lowest changed line: output above it may have scrolled at the same time
        run = np.split(rows, np.flatnonzero(np.diff(rows) > 6) + 1)[-1]
        y0, y1 = int(run[0]), int(run[-1])
        if y1 - y0 > 90:
            return
        row = self.row(g, y0, y1, int(np.flatnonzero(d[y0:y1 + 1].any(0))[-1]))
        if row is None:
            return
        x0, a, x1, b = row
        self.job = (im[a:b, x0:x1].copy(), ((x1 - 8) / g.shape[1], (a + b) / 2 / g.shape[0]))
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, daemon=True, name="terminal")
            self.thread.start()
        self.wake.set()

    @staticmethod
    def row(g, y0, y1, right):
        """The whole line of text around the change -> x0, y0, x1, y1"""
        h, w = g.shape
        top, end = max(0, y0 - 40), min(h, y1 + 41)
        part = g[top:end, :min(w, right + 12)].astype(np.int16)
        back = int(np.median(part))
        ink = np.abs(part - back) > 60
        busy = ink.any(1)
        a, b = y0 - top, y1 - top
        while a > 0 and busy[a - 1] and y0 - top - a < 30:
            a -= 1
        while b < len(busy) - 1 and busy[b + 1] and b - (y1 - top) < 30:
            b += 1
        if b - a < 6 or b - a > 80:
            return None
        xs = np.flatnonzero(ink[a:b + 1].sum(0))
        if not len(xs):
            return None
        return max(0, int(xs[0]) - 8), max(0, top + a - 4), min(w, int(xs[-1]) + 10), min(h, top + b + 5)

    def _run(self):
        while True:
            self.wake.wait()
            self.wake.clear()
            job = self.job
            if job:
                try:
                    self.look(*job)
                    self.error = ""
                except Exception as e:
                    self.error = "Terminal mode needs text recognition: %s" % e
                    time.sleep(1)
                self.job = None

    def look(self, line, at):
        c = re.sub(r"\s*[_|\u258f\u2588]$", "", command(self.read(line)) or "")       # without the caret
        if c and c != self.text:        # a blinking caret changes the picture, but not the command
            self.text, self.at, self.until = c, at, time.monotonic() + 4

    def focus(self):
        """Where to zoom, as fractions, or None."""
        return self.at if self.on and time.monotonic() < self.until else None

    def caption(self):
        if not self.on or time.monotonic() > self.until:
            return ""
        return "$ " + (self.text if len(self.text) <= 64 else self.text[:63] + "\u2026")
