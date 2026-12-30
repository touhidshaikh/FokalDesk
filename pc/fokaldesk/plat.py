"""Small differences between operating systems, in one place."""
import os, shutil, sys
from pathlib import Path

WINDOWS = os.name == "nt"
FROZEN = bool(getattr(sys, "frozen", False))
NOWIN = {"creationflags": 0x08000000} if WINDOWS else {}   # no console window flashing up for helpers


def setup():
    """Call once at start, before anything else is launched."""
    if FROZEN and not WINDOWS:
        # The packaged app points the loader at its own libraries; programs it starts must not inherit that.
        old = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
        os.environ.pop("LD_LIBRARY_PATH", None)
        if old:
            os.environ["LD_LIBRARY_PATH"] = old
    if WINDOWS:
        for name in ("stdout", "stderr"):   # both are missing in a windowed program
            if getattr(sys, name) is None:
                setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
            else:   # older consoles cannot print every character
                getattr(sys, name).reconfigure(encoding="utf-8", errors="replace")
        import ctypes
        try:   # own taskbar button and icon
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("FokalDesk.FokalDesk")
        except (AttributeError, OSError):
            pass


def config_dir():
    if WINDOWS:
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "FokalDesk"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "fokaldesk"


def _command():
    """How to start this program again."""
    if FROZEN:
        return '"%s"' % sys.executable
    own = Path.home() / ".local/bin/fokaldesk"
    return '"%s"' % own if own.exists() else 'env PYTHONPATH="%s" "%s" -m fokaldesk' % (Path(__file__).parent.parent, sys.executable)


def autostart(on=None):
    """Whether FokalDesk starts when you log in; pass True or False to change it."""
    if WINDOWS:
        import winreg
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                                winreg.KEY_READ | winreg.KEY_WRITE) as k:
            if on:
                winreg.SetValueEx(k, "FokalDesk", 0, winreg.REG_SZ, _command() + " --background")
            elif on is False:
                try:
                    winreg.DeleteValue(k, "FokalDesk")
                except OSError:
                    pass
            try:
                return bool(winreg.QueryValueEx(k, "FokalDesk")[0])
            except OSError:
                return False
    f = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "autostart" / "fokaldesk.desktop"
    if on:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("[Desktop Entry]\nType=Application\nName=FokalDesk\nIcon=fokaldesk\nExec=%s --background\n" % _command())
    elif on is False:
        f.unlink(missing_ok=True)
    return f.exists()


def adb():
    """Path of adb, or None. On Windows it is often installed without being on the path."""
    found = shutil.which("adb")
    if found or not WINDOWS:
        return found
    for base in (os.environ.get("ANDROID_HOME"), os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk")):
        p = os.path.join(base or "", "platform-tools", "adb.exe")
        if base and os.path.exists(p):
            return p
    return None
