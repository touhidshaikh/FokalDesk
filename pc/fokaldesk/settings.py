"""Settings and pairing storage."""
import copy, json, os, secrets, tempfile, threading
from pathlib import Path

from .plat import config_dir

CONF = config_dir()


folder = [""]    # chosen on the Settings page


def media_dir():
    p = Path(os.environ.get("FOKALDESK_MEDIA") or folder[0] or Path.home() / "Videos" / "FokalDesk")
    p.mkdir(parents=True, exist_ok=True)
    return p


DEFAULTS = {
    "stream": {"height": 1080, "aspect": "16:9", "fps": 30, "codec": "h264", "bitrate": 12},
    "output": {"width": 1920, "height": 1080, "fps": 30, "ondemand": True, "pipewire": False, "clean": False, "obs": False, "phones": False},
    "camera": {"auto_exposure": True, "iso": 200, "shutter_us": 16666, "ev": 0, "ae_lock": False,
               "auto_focus": True, "focus": 0.0, "awb": "auto", "kelvin": 5200, "zoom": 1.0,
               "torch": False, "stabilize": False, "lens": "", "pull_ms": 800, "turn": 0, "tilt": 0.0},
    "look": {"background": "none", "blur": 45, "bg_image": "", "bg_color": "#2A2E37", "edge": 40,
             "chroma": False, "chroma_color": "#00B140", "chroma_tol": 38,
             "autoframe": False, "framing": 50, "mirror": False,
             "exposure": 0, "contrast": 0, "saturation": 0, "temperature": 0, "tint": 0,
             "lowlight": False, "lut": "", "lut_mix": 100, "preset": "Natural"},
    "eyes": {"on": False, "strength": 70},
    "auto": {"on": False, "talk": "Camera", "screen": "Picture in picture", "hold": 4},
    "desk": {"enabled": False, "auto": True, "corners": [], "glare": True},
    "monitor": {"peaking": False, "zebra": False, "histogram": False, "safe": False},
    "sound": {"mute": False, "denoise": True, "gate": 60, "gain": 0, "highpass": True, "low": 0, "presence": 2,
              "air": 0, "compressor": True, "threshold": -20, "ratio": 3, "limiter": True,
              "delay_auto": True, "delay_ms": 0, "preset": "Clean voice", "mic": "", "pc_mic": "",
              "mode": "one", "phone": "", "mix": [], "backup": "phone"},
    "scene": {"current": "Camera", "transition": 250, "pip_pos": "bottom-right", "pip_size": 26,
              "pip_shape": "rounded", "pip_crop": True, "monitor": 1, "split": 50, "bg": "#16181D", "cam_fit": "fill", "screen_token": "",
              "two": "split", "two_swap": False},
    "overlay": {"name_on": False, "name": "", "title": "", "logo_on": False, "logo": "", "logo_pos": "top-left",
                "timer_on": False, "timer_mode": "up", "timer_min": 10, "captions": False, "caption_lang": "en-us",
                "accent": "#E63A47"},
    "demo": {"zoom": False, "zoom_level": 200, "keys": "off", "click": True, "redact": False, "strict": True,
             "style": "solid", "on_camera": False, "kinds": ["token", "ip", "email", "card", "key"],
             "custom": "", "boxes": [], "windows": [], "terminal": False},
    "record": {"program": True, "vertical": False, "phone": False, "phone_res": "2160p",
               "replay": False, "replay_s": 30, "quality": 20, "camera": False, "notes": True, "tracks": False},
    "live": {"service": "youtube", "server": "", "kbps": 6000},
    "guard": {"banner": True, "muted": True, "corner": "top"},
    "controls": {"midi_on": False, "midi": [], "deck_on": False,
                 "deck": ["scene 1", "scene 2", "scene 3", "scene 4", "scene 5", "mute", "record", "replay", "cut", "mark",
                          "prompter start", "prompter pause", "snapshot", "zoom", "angle"]},
    "plugins": {"on": []},
    "general": {"folder": "", "reconnect": True, "minimized": False, "confirm": True, "updates": False,
                "checked": 0, "welcomed": False},
    "apps": {"on": False, "rules": []},
    "prompter": {"text": "", "show": "phone", "speed": 35, "size": 34, "mirror": False},
    "hotkeys": {"scene1": "ctrl+alt+1", "scene2": "ctrl+alt+2", "scene3": "ctrl+alt+3", "scene4": "ctrl+alt+4",
                "mute": "ctrl+alt+m", "record": "ctrl+alt+r", "replay": "ctrl+alt+s", "cut": "ctrl+alt+x",
                "zoom": "ctrl+alt+z", "mark": "ctrl+alt+c", "terminal": ""},
}


# What a paired phone may change, and the values it may use. Everything else is refused.
REMOTE = {
    "stream.height": (720, 1080, 1440, 2160), "stream.fps": (24, 30, 60), "stream.codec": ("h264", "hevc"),
    "stream.bitrate": range(1, 81), "stream.aspect": ("16:9", "9:16", "1:1", "4:3"),
    "camera.iso": (10, 200000), "camera.shutter_us": (1, 1000000), "camera.ev": (-50, 50), "camera.focus": (0, 100),
    "camera.zoom": (0.1, 200), "camera.kelvin": (2000, 10000), "camera.pull_ms": (0, 5000),
    "camera.turn": (0, 90, 180, 270), "camera.tilt": (-45, 45), "prompter.show": ("phone", "pc", "both"),
    "camera.awb": ("auto", "daylight", "cloudy", "shade", "incandescent", "fluorescent", "manual"),
    "camera.auto_exposure": bool, "camera.auto_focus": bool, "camera.ae_lock": bool, "camera.torch": bool,
    "camera.stabilize": bool, "camera.lens": str, "sound.mic": str, "sound.gain": (-12, 24),
    "record.phone_res": ("1080p", "2160p"), "record.vertical": bool, "scene.cam_fit": ("fill", "fit"),
}
CHOICES = ("stream.height", "stream.fps", "camera.turn")


def remote_value(key, v):
    """Returns a safe value for a change requested by a phone, or None."""
    rule = REMOTE.get(key)
    if rule is None:
        return None
    if rule is bool:
        return v if isinstance(v, bool) else None
    if rule is str:
        return v if isinstance(v, str) and len(v) <= 64 and v.isprintable() else None
    if isinstance(v, bool):
        return None
    if isinstance(rule, range) or key in CHOICES or isinstance(rule[0], str):
        if isinstance(v, float) and v.is_integer():
            v = int(v)
        return v if v in rule else None
    if not isinstance(v, (int, float)) or not rule[0] <= v <= rule[1]:   # NaN fails too
        return None
    return v


def stream_size(short, aspect):
    return {"9:16": (short, short * 16 // 9), "1:1": (short, short), "4:3": (short * 4 // 3, short)}.get(
        aspect, (short * 16 // 9, short))


def _merge(base, over):
    for k, v in over.items():
        if k in base:
            if isinstance(base[k], dict) and isinstance(v, dict):
                _merge(base[k], v)
            elif isinstance(base[k], bool) == isinstance(v, bool) and (
                    isinstance(v, type(base[k])) or isinstance(v, (int, float)) and isinstance(base[k], (int, float))):
                base[k] = v


def _write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent)  # created 0600
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)


class Settings:
    def __init__(self, path=None):
        self.path = path or CONF / "settings.json"
        self.d = copy.deepcopy(DEFAULTS)
        try:
            _merge(self.d, json.loads(self.path.read_text()))
        except (OSError, ValueError):
            pass
        self.d["overlay"]["captions"] = False
        self.d["demo"]["zoom"] = False
        self.listeners = []
        self._lock = threading.Lock()

    def __getitem__(self, k):
        return self.d[k]

    def get(self, key):
        a, b = key.split(".", 1)
        return self.d[a][b]

    def set(self, key, value):
        a, b = key.split(".", 1)
        if self.d[a].get(b) == value:
            return
        self.d[a][b] = value
        for f in list(self.listeners):
            f(key, value)

    def reset(self, keys):
        """Puts keys back to their defaults and returns what they were, for undo."""
        old = [(k, copy.deepcopy(self.get(k))) for k in keys]
        self.restore([(k, copy.deepcopy(DEFAULTS[k.split(".")[0]][k.split(".", 1)[1]])) for k in keys])
        return old

    def restore(self, values):
        for k, v in values:
            self.set(k, v)

    def save(self):
        with self._lock:
            _write(self.path, self.d)


# Not part of a backup: they belong to this computer or are about safety
LOCAL = ("plugins.on", "scene.screen_token", "general.folder", "sound.pc_mic", "sound.phone", "sound.mix", "sound.backup",
         "general.checked", "general.welcomed")


def export(S, path):
    """Settings only. Pairing keys and stream keys are stored elsewhere and never included."""
    d = copy.deepcopy(S.d)
    for k in LOCAL:
        a, b = k.split(".")
        d[a].pop(b, None)
    Path(path).write_text(json.dumps(dict(fokaldesk=1, settings=d), indent=1), encoding="utf-8")


def restore_from(S, path):
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(d, dict) or d.get("fokaldesk") != 1 or not isinstance(d.get("settings"), dict):
        raise ValueError("this is not a FokalDesk settings file")
    new = copy.deepcopy(S.d)
    _merge(new, {a: {b: v for b, v in s.items() if "%s.%s" % (a, b) not in LOCAL}
                 for a, s in d["settings"].items() if isinstance(s, dict)})
    old = [("%s.%s" % (a, b), copy.deepcopy(v)) for a, s in S.d.items() for b, v in s.items()]
    S.restore([("%s.%s" % (a, b), v) for a, s in new.items() for b, v in s.items()])
    return old


class Pairs:
    """Long-term pairing keys, stored with owner-only permissions."""

    def __init__(self, path=None):
        self.path = path or CONF / "pairs.json"
        try:
            self.d = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.d = {}
        if "id" not in self.d:
            self.d = {"id": secrets.token_hex(8), "phones": {}}
            self.save()

    def save(self):
        _write(self.path, self.d)

    @property
    def id(self):
        return self.d["id"]

    @property
    def phones(self):
        return self.d["phones"]

    def psk(self, pid):
        p = self.phones.get(pid)
        return bytes.fromhex(p["key"]) if p else None

    def add(self, pid, name, key, addr):
        self.phones[pid] = {"name": name, "key": key.hex(), "addr": addr}
        self.save()

    def forget(self, pid):
        self.phones.pop(pid, None)
        self.save()
