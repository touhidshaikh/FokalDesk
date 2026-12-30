"""Screen capture on Wayland, through the desktop's own "share screen" dialog.

Wayland does not let programs read the screen directly. The xdg-desktop-portal ScreenCast service asks the person what
to share and hands back a PipeWire stream, which GStreamer turns into plain frames.
"""
import os, secrets, shutil, subprocess, threading, time

import numpy as np

NAME, PATH = "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop"
CAST = "org.freedesktop.portal.ScreenCast"
# Desktops and graphics drivers differ in which of these works, so they are tried in turn.
METHODS = ["standard", "copy", "graphics", "simple"]


class Denied(Exception):
    """The person closed the dialog or said no."""


def missing():
    """What stops Wayland capture from working, or an empty string."""
    if not shutil.which("gst-launch-1.0"):
        return "install gstreamer1.0-tools"
    for element, package in (("pipewiresrc", "gstreamer1.0-pipewire"), ("videoscale", "gstreamer1.0-plugins-base")):
        if subprocess.run(["gst-inspect-1.0", "--exists", element]).returncode:
            return "install " + package
    try:
        from jeepney.io.blocking import open_dbus_connection
        c = open_dbus_connection()
        try:
            _prop(c, "version")
        finally:
            c.close()
    except Exception as e:
        return "the desktop portal is not available (%s)" % e
    return ""


def _prop(conn, name):
    from jeepney import DBusAddress, Properties
    r = conn.send_and_get_reply(Properties(DBusAddress(PATH, NAME, CAST)).get(name), timeout=10)
    if r.header.message_type.name == "error":
        raise OSError(r.body[0] if r.body else "no ScreenCast portal")
    return r.body[0][1]


class ScreenCast:
    def __init__(self, token="", method="", log=lambda m: None):
        from jeepney import DBusAddress, MatchRule, message_bus, new_method_call
        from jeepney.io.blocking import Proxy, open_dbus_connection
        self.p, self.frame, self.no = None, None, 0
        self.conn = conn = open_dbus_connection(enable_fds=True)   # closing this ends the share
        addr = DBusAddress(PATH, NAME, CAST)
        me = conn.unique_name[1:].replace(".", "_")

        def call(method, sig, *body, wait=30):
            """Portal calls answer later, with a signal on a request object."""
            tok = "fd" + secrets.token_hex(6)
            body[-1]["handle_token"] = ("s", tok)
            rule = MatchRule(type="signal", interface="org.freedesktop.portal.Request", member="Response",
                             path="%s/request/%s/%s" % (PATH, me, tok))
            Proxy(message_bus, conn).AddMatch(rule)
            with conn.filter(rule) as q:
                r = conn.send_and_get_reply(new_method_call(addr, method, sig, body), timeout=wait)
                if r.header.message_type.name == "error":
                    raise OSError(r.body[0] if r.body else method + " failed")
                code, res = conn.recv_until_filtered(q, timeout=wait).body
            if code == 1:
                raise Denied()
            if code:
                raise OSError("the desktop could not start screen sharing")
            return res
        try:
            version, cursors = _prop(conn, "version"), _prop(conn, "AvailableCursorModes")
            session = call("CreateSession", "a{sv}", {"session_handle_token": ("s", "fd" + secrets.token_hex(6))})["session_handle"][1]
            opt = {"types": ("u", _prop(conn, "AvailableSourceTypes") & 3), "multiple": ("b", False)}   # screens and windows
            if cursors & 2:
                opt["cursor_mode"] = ("u", 2)   # drawn into the picture
            if version >= 4:
                opt["persist_mode"] = ("u", 2)  # ask once, then remember
                if token:
                    opt["restore_token"] = ("s", token)
            call("SelectSources", "oa{sv}", session, opt)
            res = call("Start", "osa{sv}", session, "", {}, wait=300)      # the person is choosing
            self.token = res.get("restore_token", ("s", ""))[1]
            node, info = res["streams"][1][0]
            r = conn.send_and_get_reply(new_method_call(addr, "OpenPipeWireRemote", "oa{sv}", (session, {})), timeout=10)
            if r.header.message_type.name == "error":
                raise OSError(r.body[0] if r.body else "no PipeWire access")
            fd = r.body[0].to_raw_fd()
        except TimeoutError:
            conn.close()
            raise OSError("the desktop did not answer the screen sharing request")
        except BaseException:
            conn.close()
            raise
        self.w, self.h = picture_size(*info.get("size", ("(ii)", (1920, 1080)))[1])
        self.kind = {1: "monitor", 2: "window", 4: "virtual"}.get(info.get("source_type", ("u", 0))[1], "unknown")
        x, y = info.get("position", ("(ii)", (None, None)))[1]
        self.area = None if x is None else (x, y, *info["size"][1])
        self.fd, self.node, self.log = fd, node, log
        self.tried, self.method = [], method if method in METHODS else METHODS[0]
        self._closed, self._black = False, 0
        log("Sharing a %s, %dx%d" % (self.kind, self.w, self.h))
        self._begin()

    def _begin(self):
        """Starts one way of receiving the stream. watch() moves on to the next if it brings nothing."""
        self.tried.append(self.method)
        self.no, self.began, self._black, self._good = 0, time.time(), 0, False
        convert = "videoconvert ! videoscale add-borders=true"
        src = "pipewiresrc fd=%d path=%d do-timestamp=true" % (self.fd, self.node)
        head = {"standard": src + " keepalive-time=500 ! queue max-size-buffers=2 leaky=downstream ! " + convert,
                "copy": src + " always-copy=true ! video/x-raw ! " + convert,
                "graphics": src + " ! glupload ! glcolorconvert ! gldownload ! " + convert,
                "simple": "pipewiresrc fd=%d path=%d ! %s" % (self.fd, self.node, convert)}[self.method]
        os.set_inheritable(self.fd, True)
        self.p = subprocess.Popen(
            ["gst-launch-1.0", "-q"] + head.split() + ["!", "video/x-raw,format=BGR,width=%d,height=%d,pixel-aspect-ratio=1/1"
                                                       % (self.w, self.h), "!", "fdsink", "fd=1", "sync=false"],
            pass_fds=(self.fd,), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        threading.Thread(target=self._read, args=(self.p,), daemon=True, name="wayland-screen").start()

    def _read(self, p):
        n = self.w * self.h * 3
        while True:
            b = p.stdout.read(n)
            if len(b) < n or p is not self.p:
                break
            f = np.frombuffer(b, np.uint8).reshape(self.h, self.w, 3)
            if not self._good:
                if f[::7, ::7].max() < 6:   # nothing but black
                    self._black += 1
                    continue
                self._good = True
                self.log("Screen picture is arriving (%s method)" % self.method)
            self.frame = f
            self.no += 1

    def watch(self):
        """Call regularly. Raises ValueError with advice once every method has failed."""
        if self._good:
            if self.p.poll() is not None and not self._closed:
                raise ValueError("Screen sharing ended")
            return
        dead = self.p.poll() is not None
        if not dead and time.time() - self.began < 5:
            return
        why = "it stopped: " + self._reason() if dead else "only black frames" if self._black else "no frames"
        self.log("Screen capture, %s method: %s" % (self.method, why))
        self._end()
        left = [m for m in METHODS if m not in self.tried]
        if left:
            self.method = left[0]
            self._begin()
            return
        raise ValueError(
            "The shared window is empty or minimised" if self.kind == "window" else
            "Your desktop sent only black. Choose again and pick your monitor by name, not New Virtual Output, or pick a "
            "window on the Windows tab" if self._black else
            "Your desktop sent no picture for this screen. Choose again and pick a window on the Windows tab")

    def _reason(self):
        e = self.p.stderr.read().decode(errors="replace").strip().splitlines()
        return (next((l for l in e if "ERROR" in l or "WARNING" in l or "error" in l), e[0]) if e else "unknown")[:200]

    def _end(self):
        p, self.p = self.p, None
        p.terminate()
        try:
            p.wait(2)
        except subprocess.TimeoutExpired:
            p.kill()
        self.p = p

    def close(self):
        self._closed = True
        self._end()
        os.close(self.fd)
        self.conn.close()


def picture_size(w, h):
    """Sharp enough to read text, small enough to handle; row length must be a multiple of 4."""
    w, h = max(w, 16), max(h, 16)
    s = min(2560 / w, 1600 / h, max(1.0, 1920 / w))
    return max(16, round(w * s / 4) * 4), max(16, round(h * s / 2) * 2)


def test():
    """`fokaldesk doctor --screen`: shows each step, for bug reports."""
    need = missing()
    if need:
        print("Cannot start: " + need)
        return 1
    print("Your desktop should now ask what to share. Pick your monitor by name, not New Virtual Output.")
    try:
        c = ScreenCast(log=lambda m: print("  " + m))
    except Denied:
        print("  Sharing was refused or the window was closed")
        return 1
    except OSError as e:
        print("  %s" % e)
        return 1
    try:
        while c.no < 10:
            c.watch()
            time.sleep(0.2)
        print("Screen sharing works.")
        return 0
    except ValueError as e:
        print(e)
        return 1
    finally:
        c.close()
