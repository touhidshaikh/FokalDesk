"""Windows pointer, keystroke display, global hotkeys and hiding a window from recorders."""
import ctypes, threading
from ctypes import wintypes as w

u, k = ctypes.windll.user32, ctypes.windll.kernel32
LRESULT = ctypes.c_ssize_t
u.CallNextHookEx.argtypes = [w.HHOOK, ctypes.c_int, w.WPARAM, w.LPARAM]
u.CallNextHookEx.restype = LRESULT
u.SetWindowsHookExW.argtypes = [ctypes.c_int, ctypes.c_void_p, w.HINSTANCE, w.DWORD]
u.SetWindowsHookExW.restype = w.HHOOK
k.GetModuleHandleW.argtypes, k.GetModuleHandleW.restype = [w.LPCWSTR], w.HMODULE
u.SetWindowDisplayAffinity.argtypes = [w.HWND, w.DWORD]
u.GetWindowDisplayAffinity.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]

# Virtual key codes, named like X11 keysyms so screen.Keys treats both alike
NAMES = {0x08: "BackSpace", 0x09: "Tab", 0x0D: "Return", 0x1B: "Escape", 0x20: "space", 0x21: "Prior", 0x22: "Next",
         0x23: "End", 0x24: "Home", 0x25: "Left", 0x26: "Up", 0x27: "Right", 0x28: "Down", 0x2C: "PrtSc", 0x2D: "Insert",
         0x2E: "Delete", 0x5B: "Super_L", 0x5C: "Super_R", 0xA0: "Shift_L", 0xA1: "Shift_R", 0xA2: "Control_L",
         0xA3: "Control_R", 0xA4: "Alt_L", 0xA5: "Alt_R", 0xBA: ";", 0xBB: "=", 0xBC: ",", 0xBD: "-", 0xBE: ".", 0xBF: "/",
         0xC0: "`", 0xDB: "[", 0xDC: "\\", 0xDD: "]", 0xDE: "'", **{0x70 + i: "F%d" % (i + 1) for i in range(12)}}


def key_name(vk, shift=False):
    if 0x30 <= vk <= 0x39:
        return chr(vk)
    if 0x41 <= vk <= 0x5A:
        return chr(vk) if shift else chr(vk).lower()
    if 0x60 <= vk <= 0x69:
        return chr(vk - 0x30)
    return NAMES.get(vk, "?")


def pointer():
    """x, y and whether a mouse button is down."""
    p = w.POINT()
    u.GetCursorPos(ctypes.byref(p))
    return p.x, p.y, any(u.GetAsyncKeyState(b) & 0x8000 for b in (1, 2, 4))


class KBD(ctypes.Structure):
    _fields_ = [("vk", w.DWORD), ("scan", w.DWORD), ("flags", w.DWORD), ("time", w.DWORD), ("extra", ctypes.c_size_t)]


def watch_keys(event, wanted):
    """Calls event(down, name) for every key while wanted() is true. Blocks."""
    @ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, w.WPARAM, w.LPARAM)
    def hook(code, wp, lp):
        if code == 0 and wanted():
            s = ctypes.cast(lp, ctypes.POINTER(KBD)).contents
            event(wp in (0x100, 0x104), key_name(s.vk, bool(u.GetAsyncKeyState(0x10) & 0x8000)))
        return u.CallNextHookEx(None, code, wp, lp)
    if not u.SetWindowsHookExW(13, ctypes.cast(hook, ctypes.c_void_p), k.GetModuleHandleW(None), 0):
        raise OSError("Windows refused the keystroke display")
    m = w.MSG()
    while u.GetMessageW(ctypes.byref(m), None, 0, 0) > 0:
        pass


def parse(combo):
    """'ctrl+alt+m' -> (modifiers, virtual key), or None."""
    parts = combo.lower().split("+")
    mod = 0x4000   # do not repeat while held
    for p in parts[:-1]:
        mod |= {"alt": 1, "ctrl": 2, "shift": 4, "super": 8, "win": 8}.get(p, 0)
    key = parts[-1]
    if len(key) == 1 and key.isalnum():
        return mod, ord(key.upper())
    if key[:1] == "f" and key[1:].isdigit() and 1 <= int(key[1:]) <= 12:
        return mod, 0x6F + int(key[1:])
    return None


def hotkeys(table, on_key, failed, stopped):
    acts = {}
    for i, (act, combo) in enumerate(table.items(), 1):
        p = parse(combo)
        if p and u.RegisterHotKey(None, i, *p):
            acts[i] = act
        else:
            failed.append(combo)
    m = w.MSG()
    while not stopped() and u.GetMessageW(ctypes.byref(m), None, 0, 0) > 0:
        if m.message == 0x0312 and m.wParam in acts:
            on_key(acts[m.wParam])


def hide_from_capture(hwnd):
    """Needs Windows 10 version 2004. True only if Windows confirms it."""
    now = w.DWORD()
    return bool(u.SetWindowDisplayAffinity(hwnd, 0x11) and u.GetWindowDisplayAffinity(hwnd, ctypes.byref(now)) and now.value == 0x11)
