"""Global hotkeys on X11 and Windows. On Wayland, bind `fokaldesk ctl ...` in your desktop."""
import threading

from . import plat


class Hotkeys:
    def __init__(self, on_key):
        self.on_key, self.error, self.failed = on_key, "", []
        self._stop = False

    def start(self, table):
        threading.Thread(target=self._run, args=(dict(table),), daemon=True, name="hotkeys").start()

    def stop(self):
        self._stop = True

    def _run(self, table):
        try:
            if plat.WINDOWS:
                from .win_input import hotkeys
                hotkeys(table, self.on_key, self.failed, lambda: self._stop)
                return
            from Xlib import X, XK, display, error
            d = display.Display()
            root, keys = d.screen().root, {}
            for act, combo in table.items():
                parts = combo.lower().split("+")
                mod = 0
                for p in parts[:-1]:
                    mod |= {"ctrl": X.ControlMask, "alt": X.Mod1Mask, "shift": X.ShiftMask, "super": X.Mod4Mask}.get(p, 0)
                code = d.keysym_to_keycode(XK.string_to_keysym(parts[-1]))
                if not code:
                    continue
                bad = error.CatchError(error.BadAccess)
                for lock in (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask):
                    root.grab_key(code, mod | lock, True, X.GrabModeAsync, X.GrabModeAsync, onerror=bad)
                d.sync()
                if bad.get_error():
                    self.failed.append(combo)
                keys[code, mod] = act
            while not self._stop:
                e = d.next_event()
                if e.type == X.KeyPress:
                    a = keys.get((e.detail, e.state & (X.ControlMask | X.Mod1Mask | X.ShiftMask | X.Mod4Mask)))
                    if a:
                        self.on_key(a)
        except Exception as e:
            self.error = "Global hotkeys unavailable: %s" % e
