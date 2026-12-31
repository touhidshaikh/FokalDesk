"""Screen capture (X11 and Windows here, Wayland through portal.py) with cursor zoom, click rings and a keystroke display."""
import os, threading, time

import cv2
import numpy as np

from . import plat
from .hidewin import HiddenWindows
from .terminal import TermDemo


class Keys:
    """Keystroke display through the X RECORD extension.

    "shortcuts" shows only combinations with Ctrl, Alt or Super, so ordinary
    typing (including passwords) never appears on screen or in a recording.
    """
    MODS = {"Control_L": "Ctrl", "Control_R": "Ctrl", "Alt_L": "Alt", "Alt_R": "Alt", "Super_L": "Super",
            "Super_R": "Super", "Shift_L": "Shift", "Shift_R": "Shift", "Meta_L": "Alt", "ISO_Level3_Shift": "AltGr"}
    NAMES = {"Return": "Enter", "space": "Space", "BackSpace": "Backspace", "Escape": "Esc", "Prior": "PgUp",
             "Next": "PgDn", "Left": "\u2190", "Right": "\u2192", "Up": "\u2191", "Down": "\u2193"}

    def __init__(self):
        self.mode, self.held = "off", set()
        self.text, self.until = "", 0.0
        self.error, self.thread = "", None

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, daemon=True, name="keys")
            self.thread.start()

    def current(self):
        return self.text if time.time() < self.until and self.mode != "off" else ""

    def event(self, down, name):
        if name in self.MODS:
            (self.held.add if down else self.held.discard)(self.MODS[name])
            return
        if not down or self.mode == "off":
            return
        mods = [m for m in ("Super", "Ctrl", "Alt", "AltGr", "Shift") if m in self.held]
        real = [m for m in mods if m not in ("Shift", "AltGr")]
        if self.mode == "shortcuts" and not real:
            return
        label = self.NAMES.get(name, name.upper() if len(name) == 1 and real else name)
        if real:
            self.text = " + ".join(mods + [label])
        elif len(label) == 1 and time.time() < self.until and "+" not in self.text:
            self.text = (self.text + label)[-24:]
        else:
            self.text = label
        self.until = time.time() + 1.8

    def _run(self):
        try:
            if plat.WINDOWS:
                from .win_input import watch_keys
                watch_keys(self.event, lambda: self.mode != "off")
                return
            from Xlib import X, XK, display
            from Xlib.ext import record
            from Xlib.protocol import rq
            ctl, rec = display.Display(), display.Display()
            for g in ("latin1", "miscellany", "xkb"):
                XK.load_keysym_group(g)
            names = {getattr(XK, n): n[3:] for n in dir(XK) if n.startswith("XK_")}
            ctx = rec.record_create_context(0, [record.AllClients], [{
                "core_requests": (0, 0), "core_replies": (0, 0), "ext_requests": (0, 0, 0, 0),
                "ext_replies": (0, 0, 0, 0), "delivered_events": (0, 0), "device_events": (X.KeyPress, X.KeyRelease),
                "errors": (0, 0), "client_started": False, "client_died": False}])

            def handle(reply):
                if reply.category != record.FromServer or reply.client_swapped:
                    return
                data = reply.data
                while len(data):
                    ev, data = rq.EventField(None).parse_binary_value(data, rec.display, None, None)
                    sym = ctl.keycode_to_keysym(ev.detail, 1 if "Shift" in self.held and "Ctrl" not in self.held else 0)
                    self.event(ev.type == X.KeyPress, names.get(sym) and (chr(sym) if 33 <= sym < 256 else names[sym]) or "?")
            rec.record_enable_context(ctx, handle)
        except Exception as e:
            self.error = "Keystroke display unavailable: %s" % e


class ScreenError(Exception):
    """A problem worded for the person."""


def on_wayland():
    if plat.WINDOWS:
        return False
    kind = os.environ.get("XDG_SESSION_TYPE", "")
    return kind == "wayland" or kind not in ("x11", "wayland") and bool(os.environ.get("WAYLAND_DISPLAY"))


def pointer_reader():
    """Returns a function giving x, y and whether a button is down."""
    if plat.WINDOWS:
        from .win_input import pointer
        return pointer
    from Xlib import display
    d = display.Display()

    def read():
        q = d.screen().root.query_pointer()
        return q.root_x, q.root_y, bool(q.mask & 0x700)
    return read


class Screen:
    def __init__(self):
        self.frame = None
        self.no = 0
        self.monitor, self.fps = 1, 30
        self.zoom_on, self.level, self.clicks = False, 2.0, True
        self.redactor = None
        self.hidden, self.term = HiddenWindows(), TermDemo()
        self.error = ""
        self._z = np.array([0.5, 0.5, 1.0])
        self._ring = 0.0
        self._run, self._thread, self.blocked = False, None, False
        self.token, self.on_token, self.method = "", lambda t: None, ""
        self.log = lambda m: None
        self.guard = lambda kind, area: True   # may the picture be shown? (Wayland, see gui/prompter.py)
        self.masks = lambda: []                # areas to cover, in desktop pixels (X11)

    def start(self):
        """Safe to call repeatedly. After a refusal or failure it waits for retry()."""
        if self.blocked:
            return
        self._run = True
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._loop, daemon=True, name="screen")
            self._thread.start()

    def stop(self):
        self._run, self.frame = False, None

    def retry(self):
        if self.blocked:
            self.blocked, self.error = False, ""

    def choose(self):
        """Wayland: show the desktop's picker again."""
        self.token = ""
        self.stop()
        self.retry()

    @staticmethod
    def monitors():
        try:
            import mss
            with mss.mss() as s:
                return [(i, "Screen %d  (%d×%d)" % (i, m["width"], m["height"])) for i, m in enumerate(s.monitors) if i]
        except Exception:
            return [(1, "Screen 1")]

    def _loop(self):
        try:
            self._wayland() if on_wayland() else self._direct()
        except Exception as e:
            self.blocked, self.frame = True, None
            self.error = str(e) if isinstance(e, ScreenError) else "Screen capture failed: %s" % e

    def _wayland(self):
        from . import portal
        need = portal.missing()
        if need:
            raise ScreenError("To share the screen on Wayland, %s" % need)
        self.error = "Choose what to share in the window your desktop opened"
        token = self.token
        try:
            cast = portal.ScreenCast(token, self.method, self.log)
        except portal.Denied:
            raise ScreenError("Screen sharing was not allowed. Choose it again under Scenes")
        except Exception:
            self.token = ""   # a remembered choice may no longer exist
            raise
        try:
            self.error = "Starting the screen picture"
            if cast.token and cast.token != token:
                self.token = token = cast.token
                self.on_token(token)
            while self._run and self.token == token:
                t = time.time()
                try:
                    cast.watch()
                except ValueError as e:
                    self.token = ""
                    self.on_token("")
                    raise ScreenError(str(e))
                if cast.frame is not None:
                    self.method = cast.method
                    if not self.guard(cast.kind, cast.area):   # the prompter would be in the picture
                        self.frame, self.error = None, "Moving the prompter out of the picture"
                    else:
                        im = cast.frame.copy()
                        if self.redactor:
                            im = self.redactor.process(im)
                        self.term.feed(im)
                        self.frame = self._zoom(im, 0.5, 0.5, False)
                        self.no += 1
                        self.error = "Zoom to the cursor needs an X11 session" if self.zoom_on else self.term.error
                time.sleep(max(0.001, 1 / self.fps - (time.time() - t)))
        finally:
            cast.close()

    def _direct(self):
        """X11 and Windows: read the screen straight away, without asking."""
        import mss
        pointer = pointer_reader()
        with mss.mss() as s:
            while self._run:
                t = time.time()
                m = s.monitors[min(self.monitor, len(s.monitors) - 1)]
                try:
                    cover = list(self.hidden.areas())
                except OSError as e:
                    self.frame, self.error = None, str(e)
                    time.sleep(0.5)
                    continue
                im = cv2.cvtColor(np.frombuffer(s.grab(m).raw, np.uint8).reshape(m["height"], m["width"], 4),
                                  cv2.COLOR_BGRA2BGR)
                try:           # again after the picture was taken, in case one opened or moved meanwhile
                    cover += self.hidden.areas()
                except OSError as e:
                    self.frame, self.error = None, str(e)
                    continue
                self.error = self.term.error
                for x0, y0, x1, y1 in list(self.masks()) + cover:
                    im[max(0, y0 - m["top"]):max(0, y1 - m["top"]), max(0, x0 - m["left"]):max(0, x1 - m["left"])] = (46, 38, 34)
                x, y, down = pointer()
                behind = any(x0 <= x < x1 and y0 <= y < y1 for x0, y0, x1, y1 in cover)
                x, y = x - m["left"], y - m["top"]
                if self.redactor:
                    im = self.redactor.process(im)
                self.term.feed(im)
                if 0 <= x < m["width"] and 0 <= y < m["height"] and not behind:
                    self._cursor(im, x, y, down)
                self.frame = self._zoom(im, x / m["width"], y / m["height"], self.zoom_on)
                self.no += 1
                time.sleep(max(0.001, 1 / self.fps - (time.time() - t)))

    def _cursor(self, im, x, y, down):
        self._ring = 1.0 if down else max(0, self._ring - 0.12)
        if self.clicks and self._ring > 0:
            cv2.circle(im, (x, y), int(16 + 16 * (1 - self._ring)), (71, 58, 230), 3, cv2.LINE_AA)
        p = np.int32([[0, 0], [0, 19], [4, 15], [8, 23], [11, 22], [7, 14], [13, 14]]) + [x, y]
        cv2.fillPoly(im, [p], (255, 255, 255), cv2.LINE_AA)
        cv2.polylines(im, [p], True, (20, 20, 20), 1, cv2.LINE_AA)

    def _zoom(self, im, cx, cy, on):
        """The command being typed wins over the cursor."""
        at = self.term.focus()
        if at:
            (cx, cy), on = at, True
        s = 1 / self.level if on else 1.0
        if not on and not self.zoom_on:       # zoom out from where it was, not from the cursor
            cx, cy = self._z[:2]
        self._z += 0.16 * (np.array([cx, cy, s]) - self._z)
        s = float(np.clip(self._z[2], 0.1, 1))
        if s > 0.995:
            return im
        h, w = im.shape[:2]
        x, y = (float(np.clip(v, s / 2, 1 - s / 2)) for v in self._z[:2])
        M = np.float32([[s, 0, (x - s / 2) * w], [0, s, (y - s / 2) * h]])
        return cv2.warpAffine(im, M, (w, h), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
