"""Streams straight to YouTube, Twitch or any RTMP server."""
import json, re, socket, threading, time
from urllib.parse import urlsplit

from .recorder import Recorder

SERVERS = {"youtube": "rtmps://a.rtmps.youtube.com:443/live2", "twitch": "rtmps://ingest.global-contribute.live-video.net:443/app"}
NAMES = {"youtube": "YouTube", "twitch": "Twitch", "custom": "your server"}


class Keys:
    """Stream keys, kept apart from the settings in a file only this user can read. They are never logged or exported."""

    def __init__(self, path=None):
        from .settings import CONF
        self.path = path or CONF / "stream-keys.json"

    def _all(self):
        try:
            d = json.loads(self.path.read_text())
            return {k: v for k, v in d.items() if isinstance(v, str)}
        except (OSError, ValueError, AttributeError):
            return {}

    def get(self, service):
        return self._all().get(service, "")

    def set(self, service, key):
        from .settings import _write
        d = self._all()
        d.pop(service, None)
        if key.strip():
            d[service] = key.strip()
        _write(self.path, d)


def address(L, key):
    base = (L["server"].strip() if L["service"] == "custom" else SERVERS[L["service"]]).rstrip("/")
    if not re.match(r"^(rtmps?|srt)://[^\s/]+", base):
        raise ValueError("type a server address that starts with rtmp://, rtmps:// or srt://")
    if L["service"] != "custom" and not key:
        raise ValueError("add your stream key first")
    if re.search(r"\s", key):
        raise ValueError("the stream key contains a space")
    return base + "/" + key if key else base


def reachable(url):
    """Raises OSError quickly when nobody answers. FFmpeg can take its whole time limit to notice that on Windows."""
    u = urlsplit(url)
    if u.scheme in ("rtmp", "rtmps"):
        socket.create_connection((u.hostname, u.port or (443 if u.scheme == "rtmps" else 1935)), 5).close()


class Live:
    """Never blocks the picture. Reconnects by itself, a little later each time."""

    def __init__(self, url, key, w, h, fps, kbps, on_state):
        self.url, self.key, self.args, self.on_state = url, key, (w, h, fps, kbps), on_state
        self.rec, self.state, self.since = None, "connecting", None
        self.lost = 0
        self._stop = threading.Event()
        threading.Thread(target=self._run, daemon=True, name="live").start()

    @property
    def size(self):
        return self.args[:2]

    @property
    def dropped(self):
        return self.lost + (self.rec.dropped if self.rec else 0)

    def scrub(self, text):
        text = str(text).replace(self.url, "the server")
        return text.replace(self.key, "****") if self.key else text

    def _say(self, state, detail=""):
        self.state = state
        self.on_state(state, self.scrub(detail))

    def _run(self):
        w, h, fps, kbps = self.args
        wait = 1
        while not self._stop.is_set():
            why = ""
            try:
                reachable(self.url)
                r = Recorder(self.url, w, h, fps, fmt="mpegts" if self.url.startswith("srt") else "flv", kbps=kbps)
                self.rec = r
                self.since = self.since or time.time()
                self._say("live")
                began = time.time()
                while not self._stop.is_set() and not r.error:
                    self._stop.wait(0.25)
                self.rec, why = None, r.error
                self.lost += r.dropped
                r.stop()
                if time.time() - began > 20:
                    wait = 1
            except Exception as e:      # av raises many kinds
                why = str(e) or type(e).__name__
            if self._stop.is_set():
                break
            self._say("reconnecting", why)
            self._stop.wait(wait)
            wait = min(wait * 2, 15)
        self._say("off")

    def push_video(self, img):
        r = self.rec
        if r:
            r.push_video(img)

    def push_audio(self, x):
        r = self.rec
        if r:
            r.push_audio(x)

    def stop(self):
        self._stop.set()
