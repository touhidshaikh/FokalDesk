"""Windows versions of everything in outputs.py that touches the system.

Camera: our own DirectShow camera (windows/camera), registered by the installer.
Microphone: Windows accepts virtual microphones only from signed kernel drivers, so sound goes to an installed virtual
cable (VB-CABLE or VoiceMeeter), whose other end apps can choose as a microphone.
"""
import ctypes, queue, threading, time
from collections import deque
from pathlib import Path

import numpy as np

LABEL, CLEAN_LABEL = "FokalDesk Camera", "FokalDesk Clean"
PHONE_LABELS = ("FokalDesk Phone 1", "FokalDesk Phone 2")
DLLS = {LABEL: "fokaldesk_camera", CLEAN_LABEL: "fokaldesk_clean", PHONE_LABELS[0]: "fokaldesk_phone1", PHONE_LABELS[1]: "fokaldesk_phone2"}
CLSID = {l: "{4C6E1D7A-9B52-4F0E-8A35-F0CA1DE5C00%d}" % (i + 1) for i, l in enumerate(DLLS)}
CABLES = (("CABLE Input", "CABLE Output"), ("VoiceMeeter Input", "VoiceMeeter Output"), ("Voicemeeter Input", "Voicemeeter Out B1"))
_open = {}


def registered(label=LABEL):
    """Path of the registered 64-bit camera DLL, or None."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Classes\CLSID\%s\InprocServer32" % CLSID[label]) as k:
            p = winreg.QueryValueEx(k, None)[0]
            return p if Path(p).exists() else None
    except OSError:
        return None


def find_device(label=LABEL):
    return registered(label)


class V4L2Out:
    """Named like its Linux counterpart, so the engine treats both alike."""

    def __init__(self, path, w, h):
        self.path, self.size = path, (w, h)
        if w % 4 or h % 4:
            raise OSError("the picture size must be a multiple of 4")
        d = self.dll = ctypes.CDLL(path)
        d.scCreateCamera.restype = ctypes.c_void_p
        d.scCreateCamera.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_float]
        d.scSendFrame.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        d.scDeleteCamera.argtypes = d.scIsConnected.argtypes = [ctypes.c_void_p]
        d.scSendFrame.restype = d.scDeleteCamera.restype = None
        d.scIsConnected.restype = ctypes.c_bool
        self.h = d.scCreateCamera(w, h, 60.0)   # only a ceiling: frames go out as they are made
        if not self.h:
            raise OSError("another FokalDesk is already using the camera")
        self.lock = threading.Lock()
        _open[path] = self

    def write(self, img):
        a = np.ascontiguousarray(img)            # BGR, top row first
        with self.lock:
            if self.h:
                self.dll.scSendFrame(self.h, a.ctypes.data)

    def in_use(self):
        with self.lock:
            return bool(self.h and self.dll.scIsConnected(self.h))

    def close(self):
        with self.lock:
            if self.h:
                self.dll.scDeleteCamera(self.h)
                self.h = None
        _open.pop(self.path, None)


class PipeWireOut:
    def __init__(self, *_):
        raise OSError("PipeWire is only for Linux")


# -- sound ----------------------------------------------------------------------
def _devices(kind):
    """[(index, name)] on WASAPI, the current Windows sound system."""
    import sounddevice as sd
    api = next((i for i, a in enumerate(sd.query_hostapis()) if "WASAPI" in a["name"]), None)
    return [(i, d["name"]) for i, d in enumerate(sd.query_devices())
            if d["hostapi"] == api and d["max_%s_channels" % kind] > 0]


def cable(devices=None):
    """(output index, name of the microphone apps should choose), or None."""
    for i, name in devices if devices is not None else _devices("output"):
        for feed, mic in CABLES:
            if name.startswith(feed):
                return i, mic + name[len(feed):]
    return None


class MicOut:
    SOURCE = ""

    def __init__(self):
        import sounddevice as sd
        c = cable()
        if not c:
            raise OSError("install VB-CABLE to use FokalDesk as a microphone (see Settings, Setup check). Recording works without it")
        self.label = c[1]
        self.buf, self.have, self.lock = deque(), 0, threading.Lock()
        self.s = sd.OutputStream(device=c[0], samplerate=48000, channels=1, dtype="float32", blocksize=480, latency="low",
                                 callback=self._fill, extra_settings=sd.WasapiSettings(auto_convert=True))
        self.s.start()

    def write(self, x):
        with self.lock:
            self.buf.append(np.asarray(x, np.float32))
            self.have += len(x)
            while self.have > 9600:   # never fall more than 200 ms behind
                self.have -= len(self.buf.popleft())

    def _fill(self, out, frames, _time, _status):
        with self.lock:
            at = 0
            while at < frames and self.buf:
                b = self.buf[0]
                n = min(len(b), frames - at)
                out[at:at + n, 0] = b[:n]
                at, self.have = at + n, self.have - n
                if n == len(b):
                    self.buf.popleft()
                else:
                    self.buf[0] = b[n:]
        out[at:] = 0

    def close(self):
        self.s.close()


def pc_mics():
    try:
        skip = tuple(m for _, m in CABLES)
        return [(n, n) for _, n in _devices("input") if not n.startswith(skip)]
    except Exception:
        return []


class PcMic:
    def __init__(self, name, on_audio):
        import sounddevice as sd
        self.name, self.on_audio = name, on_audio
        i = next((i for i, n in _devices("input") if n == name), None)
        if i is None:
            raise OSError("microphone not found")
        self.q = queue.Queue(50)
        self.s = sd.InputStream(device=i, samplerate=48000, channels=1, dtype="float32", blocksize=960, latency="low",
                                callback=self._got, extra_settings=sd.WasapiSettings(auto_convert=True))
        self.s.start()
        threading.Thread(target=self._run, daemon=True, name="pc-mic").start()

    @property
    def alive(self):
        return self.s.active

    def _got(self, data, *_):
        try:
            self.q.put_nowait(data[:, 0].copy())
        except queue.Full:
            pass

    def _run(self):
        while True:
            x = self.q.get()
            if x is None:
                return
            self.on_audio(x)

    def close(self):
        self.s.close()
        self.q.put(None)


# -- who is using them ------------------------------------------------------------
def video_users(paths):
    return {"an app" for p in paths if p in _open and _open[p].in_use()}


def mic_users():
    """Apps recording right now, from the same records as Windows' own microphone indicator."""
    import sys, winreg
    base = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
    out, me = set(), sys.executable.lower().replace("\\", "#")

    def scan(path, depth=0):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
                try:
                    started = winreg.QueryValueEx(k, "LastUsedTimeStart")[0]
                    if started and winreg.QueryValueEx(k, "LastUsedTimeStop")[0] == 0:
                        n = path.rsplit("\\", 1)[-1]
                        if n.lower() != me:
                            out.add(n.rsplit("#", 1)[-1].split("_")[0].removesuffix(".exe"))
                except OSError:
                    pass
                if depth < 2:
                    for i in range(winreg.QueryInfoKey(k)[0]):
                        scan(path + "\\" + winreg.EnumKey(k, i), depth + 1)
        except OSError:
            pass
    scan(base)
    return out
