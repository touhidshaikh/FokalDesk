"""Plugins: small Python files that add scenes and effects.

A plugin runs with all of your rights, exactly like any other program. FokalDesk therefore never loads one until you turn
it on, and turns it off again if the file changes.
"""
import hashlib, re, threading, traceback, types

from .settings import CONF

EXAMPLE = '''"""Adds a warm vignette and a scene with a clock."""
NAME = "Example"

import time
import cv2
import numpy as np


def camera(img, info):
    """Called for every camera picture (BGR). Return the changed picture."""
    h, w = img.shape[:2]
    x, y = cv2.getGaussianKernel(w, w * 0.6), cv2.getGaussianKernel(h, h * 0.6)
    m = (y @ x.T)
    m = (0.45 + 0.55 * m / m.max()).astype(np.float32)
    return cv2.multiply(img, cv2.merge([m * 0.94, m, m]), dtype=cv2.CV_8U)


def scene(camera, screen, w, h, info):
    """Adds a scene named after the plugin. camera and screen can be None."""
    out = np.full((h, w, 3), 24, np.uint8)
    cv2.putText(out, time.strftime("%H:%M:%S"), (w // 8, h // 2), cv2.FONT_HERSHEY_DUPLEX, h / 200, (240, 240, 240), 4, cv2.LINE_AA)
    return out
'''


def folder():
    return CONF / "plugins"


class Plugin:
    def __init__(self, path):
        self.id, self.path = path.stem, path
        self.code = path.read_bytes()
        self.sha = hashlib.sha256(self.code).hexdigest()
        m = re.search(rb'^NAME\s*=\s*["\'](.{1,40}?)["\']', self.code, re.M)
        self.name = m.group(1).decode("utf-8", "replace") if m else self.id
        self.mod, self.error = None, ""

    def load(self):
        self.mod, self.error = types.ModuleType("fokaldesk_plugin_" + self.id), ""
        self.mod.__file__ = str(self.path)
        try:
            exec(compile(self.code, str(self.path), "exec"), self.mod.__dict__)     # the bytes that were approved
        except BaseException as e:
            self.fail(e)

    def fail(self, e):
        at = traceback.extract_tb(e.__traceback__)
        line = next((f.lineno for f in reversed(at) if f.filename == str(self.path)), None)
        self.mod, self.error = None, "%s: %s%s" % (type(e).__name__, e, " (line %d)" % line if line else "")

    def has(self, what):
        return self.mod is not None and callable(getattr(self.mod, what, None))


class Plugins:
    def __init__(self, on_error=lambda p: None):
        self.all, self.on, self.on_error, self.lock = [], [], on_error, threading.Lock()

    def scan(self, approved):
        """approved: [[id, sha256], ...] from the settings. Loads those, and only if unchanged."""
        want = {a[0]: a[1] for a in approved if isinstance(a, (list, tuple)) and len(a) == 2}
        found = []
        try:
            files = sorted(p for p in folder().glob("*.py") if re.fullmatch(r"[\w-]{1,40}", p.stem))
        except OSError:
            files = []
        for f in files:
            try:
                p = Plugin(f)
            except OSError:
                continue
            old = next((o for o in self.all if o.id == p.id and o.sha == p.sha), None)
            if want.get(p.id) == p.sha:
                p = old if old and old.mod else p
                if p.mod is None:
                    p.load()
            elif p.id in want:
                p.error = "This file changed, so it was turned off. Check it, then turn it on again"
            found.append(p)
        with self.lock:
            self.all = found
            self.on = [p for p in found if want.get(p.id) == p.sha and p.mod is not None]

    def scenes(self):
        return [p.name for p in self.on if p.has("scene")]

    def _call(self, p, what, *a):
        try:
            r = getattr(p.mod, what)(*a)
            if getattr(r, "ndim", 0) != 3 or r.shape[2] != 3 or r.dtype.name != "uint8":
                raise TypeError("%s() must return a BGR picture (uint8)" % what)
            return r
        except BaseException as e:
            p.fail(e)
            with self.lock:
                self.on = [q for q in self.on if q is not p]
            self.on_error(p)
            return None

    def camera(self, img, info):
        for p in list(self.on):
            if p.has("camera"):
                r = self._call(p, "camera", img.copy(), info)
                if r is not None and r.shape == img.shape:
                    img = r
        return img

    def draw(self, name, cam, screen, w, h, info):
        for p in list(self.on):
            if p.name == name and p.has("scene"):
                r = self._call(p, "scene", None if cam is None else cam.copy(), None if screen is None else screen.copy(), w, h, info)
                if r is not None and r.shape[:2] == (h, w):
                    return r
        return None
