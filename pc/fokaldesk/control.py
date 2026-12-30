"""Local control channel for `fokaldesk ctl`, usable from any shortcut tool.

Linux uses a socket file only this user can open. Windows uses a port on this computer plus a random token kept in the
user's profile.
"""
import hmac, json, os, secrets, socket, threading

from . import plat


def path():
    if plat.WINDOWS:
        return str(plat.config_dir() / "control.json")
    base = os.environ.get("XDG_RUNTIME_DIR")
    if not base:
        base = str(plat.config_dir())
        os.makedirs(base, 0o700, exist_ok=True)
    return os.path.join(base, "fokaldesk.sock")


class Server:
    def __init__(self, engine):
        self.e, self.p, self.token = engine, path(), ""
        if send("status") is None and os.path.exists(self.p):
            os.unlink(self.p)
        if plat.WINDOWS:
            self.s, self.token = socket.create_server(("127.0.0.1", 0)), secrets.token_hex(24)
            from .settings import _write
            _write(plat.config_dir() / "control.json", dict(port=self.s.getsockname()[1], token=self.token))
        else:
            old = os.umask(0o177)
            try:
                self.s = socket.socket(socket.AF_UNIX)
                self.s.bind(self.p)
            finally:
                os.umask(old)
            self.s.listen(4)
        threading.Thread(target=self._run, daemon=True, name="control").start()

    def _run(self):
        while True:
            try:
                c, _ = self.s.accept()
            except OSError:
                return
            try:
                with c:
                    c.settimeout(2)
                    m = json.loads(c.makefile("r").readline(4096))
                    if self.token and not hmac.compare_digest(str(m.get("token", "")).encode(), self.token.encode()):
                        continue
                    c.sendall((json.dumps(self.e.do(str(m["cmd"]), m.get("arg"))) + "\n").encode())
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                pass

    def close(self):
        self.s.close()
        try:
            os.unlink(self.p)
        except OSError:
            pass


def send(cmd, arg=None):
    """The reply, or None if FokalDesk is not running."""
    try:
        msg = dict(cmd=cmd, arg=arg)
        if plat.WINDOWS:
            with open(path()) as f:
                info = json.load(f)
            s = socket.create_connection(("127.0.0.1", int(info["port"])), 3)
            msg["token"] = info["token"]
        else:
            s = socket.socket(socket.AF_UNIX)
        with s:
            s.settimeout(3)
            if not plat.WINDOWS:
                s.connect(path())
            s.sendall((json.dumps(msg) + "\n").encode())
            return json.loads(s.makefile("r").readline())
    except (OSError, ValueError, KeyError):
        return None
