"""Virtual camera (v4l2loopback and native PipeWire) and virtual microphone."""
import glob, json, os, queue, shutil, struct, subprocess, threading, time

import cv2

from . import plat

if not plat.WINDOWS:
    import fcntl

VIDIOC_S_FMT = 0xC0D05605
YUYV = 0x56595559
LABEL, CLEAN_LABEL = "FokalDesk Camera", "FokalDesk Clean"
PHONE_LABELS = ("FokalDesk Phone 1", "FokalDesk Phone 2")


def find_device(label=LABEL):
    for p in sorted(glob.glob("/sys/class/video4linux/video*/name")):
        try:
            with open(p) as f:
                if f.read().strip().strip('"') == label:
                    return "/dev/" + p.split("/")[-2]
        except OSError:
            pass
    return None


def v4l2_format(w, h):
    pix = struct.pack("=8I", w, h, YUYV, 1, w * 2, w * h * 2, 8, 0)   # field none, sRGB
    return (struct.pack("=II", 2, 0) + pix).ljust(208, b"\0")        # type 2: video output


class V4L2Out:
    def __init__(self, path, w, h):
        self.path, self.size = path, (w, h)
        self.fd = os.open(path, os.O_RDWR)
        try:
            fcntl.ioctl(self.fd, VIDIOC_S_FMT, bytearray(v4l2_format(w, h)), True)
        except OSError:
            os.close(self.fd)
            raise

    def write(self, img):
        os.write(self.fd, cv2.cvtColor(img, cv2.COLOR_BGR2YUV_YUY2).tobytes())

    def close(self):
        os.close(self.fd)


class PipeWireOut:
    """A Video/Source node, visible to apps that use the camera portal."""

    def __init__(self, w, h, fps):
        if not shutil.which("gst-launch-1.0"):
            raise OSError("install gstreamer1.0-tools, gstreamer1.0-pipewire and gstreamer1.0-plugins-base")
        if subprocess.run(["gst-inspect-1.0", "--exists", "rawvideoparse"]).returncode or \
                subprocess.run(["gst-inspect-1.0", "--exists", "pipewiresink"]).returncode:
            raise OSError("install gstreamer1.0-pipewire and gstreamer1.0-plugins-base")
        self.q = queue.Queue(1)
        self.p = subprocess.Popen(
            ["gst-launch-1.0", "-q", "fdsrc", "fd=0", "blocksize=%d" % (w * h * 2), "!", "rawvideoparse", "format=yuy2",
             "width=%d" % w, "height=%d" % h, "framerate=%d/1" % fps, "!", "pipewiresink", "mode=provide",
             "stream-properties=p,media.class=Video/Source,media.role=Camera,node.name=fokaldesk_camera,"
             "node.description=FokalDesk-Camera"],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        threading.Thread(target=self._run, daemon=True, name="pipewire").start()

    def write(self, img):
        if self.p.poll() is not None:
            raise OSError("the PipeWire camera stopped")
        try:
            self.q.put_nowait(img)
        except queue.Full:
            pass

    def _run(self):
        try:
            while True:
                im = self.q.get()
                if im is None:
                    break
                self.p.stdin.write(cv2.cvtColor(im, cv2.COLOR_BGR2YUV_YUY2).tobytes())
        except (OSError, ValueError):
            pass

    def close(self):
        self.p.terminate()
        try:
            self.p.wait(2)
        except subprocess.TimeoutExpired:
            self.p.kill()


def pactl(*a):
    return subprocess.run(["pactl", *a], capture_output=True, text=True, timeout=5)


class MicOut:
    """A null sink plus a remapped source, on PipeWire or PulseAudio alike."""
    SINK, SOURCE = "fokaldesk_feed", "fokaldesk_mic"

    def __init__(self):
        self.mods, self.p = [], None
        self.cleanup_stale()
        for a in (["module-null-sink", "sink_name=" + self.SINK, "rate=48000", "channels=1", "channel_map=mono",
                   "sink_properties=device.description=FokalDesk-Feed"],
                  ["module-remap-source", "source_name=" + self.SOURCE, "master=%s.monitor" % self.SINK,
                   "channels=1", "channel_map=mono", "master_channel_map=mono",
                   "source_properties=device.description=FokalDesk-Microphone"]):
            r = pactl("load-module", *a)
            if r.returncode:
                self.close()
                raise OSError("could not create the microphone: " + r.stderr.strip())
            self.mods.append(r.stdout.strip())
        self.p = subprocess.Popen(["pacat", "--playback", "--device=" + self.SINK, "--rate=48000", "--channels=1",
                                   "--format=s16le", "--latency-msec=20", "--client-name=FokalDesk"],
                                  stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.q = queue.Queue(12)
        threading.Thread(target=self._run, daemon=True, name="mic").start()

    @classmethod
    def cleanup_stale(cls):
        for line in pactl("list", "short", "modules").stdout.splitlines():
            if cls.SINK in line:
                pactl("unload-module", line.split()[0])

    def write(self, x):
        try:
            self.q.put_nowait((x * 32767).astype("<i2").tobytes())
        except queue.Full:
            pass

    def _run(self):
        try:
            while True:
                b = self.q.get()
                if b is None:
                    return
                self.p.stdin.write(b)
                self.p.stdin.flush()
        except (OSError, ValueError):
            pass

    def close(self):
        if self.p:
            self.p.terminate()
            self.p.wait()
        for m in reversed(self.mods):
            pactl("unload-module", m)
        self.mods = []


# -- who is using the camera or microphone right now --------------------------
def video_users(devs):
    """Names of other processes holding a device open (same user only)."""
    want, me, out = set(filter(None, devs)), os.getpid(), set()
    if not want:
        return out
    for d in os.listdir("/proc"):
        if not d.isdigit() or int(d) == me:
            continue
        try:
            for fd in os.scandir("/proc/%s/fd" % d):
                if os.readlink(fd.path) in want:
                    with open("/proc/%s/comm" % d) as f:
                        n = f.read().strip()
                    if n not in ("wireplumber", "pipewire-media-"):   # these only probe devices
                        out.add(n)
                    break
        except OSError:
            continue
    return out


def mic_users():
    try:
        srcs = {s["index"] for s in json.loads(pactl("-f", "json", "list", "sources").stdout)
                if s["name"] == MicOut.SOURCE}
        return {o["properties"].get("application.name", "an app")
                for o in json.loads(pactl("-f", "json", "list", "source-outputs").stdout)
                if o.get("source") in srcs and not o.get("corked")}
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        return set()


def pc_mics():
    """Microphones on this computer as [(id, name)], without monitors or our own."""
    try:
        r = []
        for s in json.loads(pactl("-f", "json", "list", "sources").stdout):
            p = s.get("properties", {})
            if p.get("device.class") == "monitor" or s["name"].endswith(".monitor") or s["name"].startswith("fokaldesk"):
                continue
            r.append((s["name"], s.get("description") or s["name"]))
        return r
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        return []


class PcMic:
    """Reads one PC microphone in 20 ms blocks."""

    def __init__(self, name, on_audio):
        self.name, self.on_audio = name, on_audio
        self.p = subprocess.Popen(["parec", "--device=" + name, "--rate=48000", "--channels=1", "--format=s16le",
                                   "--latency-msec=20", "--client-name=FokalDesk"],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        threading.Thread(target=self._run, daemon=True, name="pc-mic").start()

    @property
    def alive(self):
        return self.p.poll() is None

    def _run(self):
        import numpy as np
        while True:
            b = self.p.stdout.read(1920)
            if len(b) < 1920:
                return
            self.on_audio(np.frombuffer(b, "<i2").astype(np.float32) / 32768)

    def close(self):
        self.p.terminate()
        self.p.wait()


if plat.WINDOWS:   # same names, Windows insides
    from .win_outputs import (CLEAN_LABEL, LABEL, MicOut, PcMic, PipeWireOut, V4L2Out, find_device,  # noqa: F401,F811
                              mic_users, pc_mics, video_users)
