"""Windows of chosen programs are covered in the picture, wherever they are moved. X11 and Windows only: Wayland does not
tell other programs where windows are.

If their position cannot be read, the picture is held back instead of shown uncovered.
"""
import os

from . import plat


class HiddenWindows:
    def __init__(self):
        self.apps, self.reader = [], None

    def areas(self):
        """[(x0, y0, x1, y1)] in desktop pixels. Raises OSError if it cannot be known."""
        if not self.apps:
            return []
        try:
            if self.reader is None:
                self.reader = WinWindows() if plat.WINDOWS else X11Windows()
            return self.reader.areas({a.lower() for a in self.apps})
        except Exception as e:
            self.reader = None
            raise OSError("Cannot tell where the hidden windows are: %s" % e)


def open_apps():
    """Names of programs with a window, for choosing."""
    try:
        r = (WinWindows() if plat.WINDOWS else X11Windows()).names()
    except Exception:
        return []
    return sorted({n for n in r if n and "fokaldesk" not in n.lower()}, key=str.lower)


class X11Windows:
    def __init__(self):
        from Xlib import X, display, error
        self.X, self.err = X, error.XError
        self.d = display.Display()
        self.root = self.d.screen().root
        self.list = self.d.intern_atom("_NET_CLIENT_LIST")
        self.extents = self.d.intern_atom("_NET_FRAME_EXTENTS")
        self.known = {}           # id -> (window, class, times asked)

    def _ids(self):
        p = self.root.get_full_property(self.list, self.X.AnyPropertyType)
        # menus and pop-ups are not in the window manager's list, only among the root's children
        return set(p.value if p else ()) | {w.id for w in self.root.query_tree().children}

    def _windows(self):
        ids = self._ids()
        for i in [i for i in self.known if i not in ids]:
            del self.known[i]
        for i in ids:
            w, name, asked = self.known.get(i, (None, "", 0))
            if not name and asked < 30:        # a new window may not have its name yet
                w = w or self.d.create_resource_object("window", i)
                try:
                    c = w.get_wm_class()
                    name = c[1] or c[0] if c else ""
                except (self.err, UnicodeDecodeError):
                    pass
                self.known[i] = (w, name, asked + 1)
            if name:
                yield w, name

    def names(self):
        return [n for _, n in self._windows()]

    def areas(self, apps):
        out = []
        for w, name in list(self._windows()):
            if name.lower() not in apps:
                continue
            try:
                if w.get_attributes().map_state != self.X.IsViewable:
                    continue
                g, at = w.get_geometry(), w.translate_coords(self.root, 0, 0)
                x, y = -at.x, -at.y
                e = w.get_full_property(self.extents, self.X.AnyPropertyType)
                l, r, t, b = e.value[:4] if e and len(e.value) >= 4 else (0, 0, 0, 0)
                out.append((x - l - 2, y - t - 2, x + g.width + r + 2, y + g.height + b + 2))
            except self.err:       # it closed meanwhile
                continue
        return out


class WinWindows:
    def __init__(self):
        import ctypes
        from ctypes import wintypes as W
        self.c, self.W = ctypes, W
        self.u, self.k = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
        self.dwm = ctypes.WinDLL("dwmapi")
        self.proc = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        self.u.EnumWindows.argtypes = [self.proc, W.LPARAM]
        self.u.IsWindowVisible.argtypes = self.u.IsIconic.argtypes = [W.HWND]
        self.u.GetWindowRect.argtypes = [W.HWND, ctypes.POINTER(W.RECT)]
        self.u.GetWindowThreadProcessId.argtypes = [W.HWND, ctypes.POINTER(W.DWORD)]
        self.k.OpenProcess.argtypes, self.k.OpenProcess.restype = [W.DWORD, W.BOOL, W.DWORD], W.HANDLE
        self.k.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, ctypes.POINTER(W.DWORD)]
        self.k.CloseHandle.argtypes = [W.HANDLE]
        self.dwm.DwmGetWindowAttribute.argtypes = [W.HWND, W.DWORD, ctypes.c_void_p, W.DWORD]
        self.known = {}

    def _program(self, h):
        pid = self.W.DWORD()
        self.u.GetWindowThreadProcessId(h, self.c.byref(pid))
        key = (h, pid.value)
        if key not in self.known:
            name = ""
            p = self.k.OpenProcess(0x1000, False, pid.value)       # only its name
            if p:
                buf, n = self.c.create_unicode_buffer(1024), self.W.DWORD(1024)
                if self.k.QueryFullProcessImageNameW(p, 0, buf, self.c.byref(n)):
                    name = os.path.splitext(os.path.basename(buf.value))[0]
                self.k.CloseHandle(p)
            if len(self.known) > 4000:
                self.known.clear()
            self.known[key] = name
        return self.known[key]

    def _windows(self):
        found = []

        def each(h, _):
            if self.u.IsWindowVisible(h) and not self.u.IsIconic(h):
                cloaked = self.W.DWORD()
                self.dwm.DwmGetWindowAttribute(h, 14, self.c.byref(cloaked), 4)       # on another desktop, or suspended
                if not cloaked.value:
                    found.append(h)
            return True
        if not self.u.EnumWindows(self.proc(each), 0):
            raise OSError("Windows did not list the windows")
        return [(h, self._program(h)) for h in found]

    def names(self):
        return [n for _, n in self._windows()]

    def areas(self, apps):
        out = []
        for h, name in self._windows():
            if name.lower() in apps:
                r = self.W.RECT()
                if self.u.GetWindowRect(h, self.c.byref(r)):
                    out.append((r.left, r.top, r.right, r.bottom))
        return out
