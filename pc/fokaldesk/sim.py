"""A simulated phone, so FokalDesk can be tried and tested without hardware."""
from fractions import Fraction
import json, math, secrets, socket, struct, threading, time

import av
import cv2
import numpy as np

from .proto import (AUDIO, FLAG_KEY, JSON, PORT, VCONFIG, VIDEO, ProtocolError, phone_handshake)
from .transport import TcpIO

CAPS = {"t": "caps", "model": "Simulated phone", "codecs": ["h264", "hevc"],
        "modes": [[h, f, c] for c in ("h264", "hevc") for h in (720, 1080, 1440, 2160) for f in (24, 30, 60)
                  if (h, f) != (2160, 60)], "cameras": [
    {"id": "0", "label": "Back main", "facing": "back", "iso": [50, 3200], "shutter": [100, 100000], "ev": [-12, 12],
     "ev_step": 0.166, "focus": 10.0, "zoom": [1.0, 8.0], "torch": True, "stabilize": True, "manual": True,
     "wb": True, "max": [3840, 2160]},
    {"id": "1", "label": "Front", "facing": "front", "iso": [50, 1600], "shutter": [100, 66000], "ev": [-12, 12],
     "ev_step": 0.166, "focus": 0.0, "zoom": [1.0, 4.0], "torch": False, "stabilize": False, "manual": True,
     "wb": True, "max": [1920, 1080]}],
    "mics": [{"id": "", "name": "Phone microphone"}, {"id": "7", "name": "USB lavalier"}]}


def backdrop(w, h):
    s = w / 1920
    im = np.zeros((h, w, 3), np.uint8)
    im[:] = np.linspace((92, 104, 120), (58, 66, 80), h)[:, None]
    def R(a, b, c, d, col): cv2.rectangle(im, (int(a*s), int(b*s)), (int(c*s), int(d*s)), col, -1, cv2.LINE_AA)
    R(0, 900, 1920, 1080, (48, 58, 78))
    for y in (190, 400):                                   # shelves with books
        R(1290, y + 150, 1830, y + 166, (40, 52, 74))
        x = 1310
        for i in range(13):
            bw, bh = 24 + (i * 7 + y) % 17, 90 + (i * 31 + y) % 50
            R(x, y + 150 - bh, x + bw, y + 150, [(120, 92, 60), (70, 70, 190), (150, 160, 168), (60, 110, 90), (52, 48, 46)][(i + y) % 5])
            x += bw + 6
    R(130, 150, 520, 640, (150, 150, 146)); R(146, 166, 504, 624, (214, 196, 170))   # window
    R(320, 150, 332, 640, (150, 150, 146))
    cv2.circle(im, (int(700*s), int(240*s)), int(52*s), (150, 214, 245), -1, cv2.LINE_AA)   # lamp
    return cv2.GaussianBlur(im, (0, 0), 1.6 * s)


def person(im, t):
    """An illustrated presenter, swaying slightly."""
    h, w = im.shape[:2]
    s = w / 1920
    cx, by = 960 + 46 * math.sin(t * 0.6), 6 * math.sin(t * 1.7)
    def P(x, y): return int((cx + x) * s), int((y + by) * s)
    def E(x, y, a, b, col, ang=0): cv2.ellipse(im, P(x, y), (int(a*s), int(b*s)), ang, 0, 360, col, -1, cv2.LINE_AA)
    skin, shade, hair, top = (138, 168, 214), (118, 146, 196), (34, 40, 52), (108, 74, 48)
    E(0, 1120, 390, 360, top)
    cv2.rectangle(im, P(-66, 640), P(66, 800), shade, -1)
    E(0, 800, 92, 52, skin)
    E(0, 400, 172, 190, hair)
    E(0, 470, 138, 186, skin)
    E(-140, 480, 20, 40, skin); E(140, 480, 20, 40, skin)
    E(0, 318, 152, 72, hair)
    blink = 3 if (t % 4) < 0.12 else 11
    for x in (-54, 54):
        E(x, 456, 23, blink, (240, 242, 244)); E(x, 456, 9, min(blink, 10), (40, 44, 50)); E(x, 418, 32, 6, hair)
    E(0, 520, 14, 26, shade)
    E(0, 580, 42, 6 + 9 * abs(math.sin(t * 7)) * (math.sin(t * 0.9) > -0.3), (70, 74, 150))
    return im


class SimPhone:
    def __init__(self, port=0, name="Pixel (simulated)", auto_confirm=True, on_code=None):
        self.id, self.name = "sim-" + secrets.token_hex(4), name
        self.auto_confirm, self.on_code = auto_confirm, on_code
        self.keys, self.log = {}, []
        self.cam = {}
        self.srv = socket.create_server(("127.0.0.1", port))
        self.port = self.srv.getsockname()[1]
        self.ch = None
        self.stream = None
        self.source = None           # optional callable(t, w, h) -> BGR frame
        threading.Thread(target=self._serve, daemon=True).start()

    def _confirm(self, code, name):
        self.code = code
        if self.on_code:
            self.on_code(code)
        return self.auto_confirm

    def _serve(self):
        while True:
            try:
                s, _ = self.srv.accept()
            except OSError:
                return
            try:
                io = TcpIO(s)
                ch, pid, _, psk = phone_handshake(io, self.id, self.name, self.keys.get, self._confirm)
                if psk:
                    self.keys[pid] = psk
                self.ch = ch
                ch.send(JSON, json.dumps(CAPS).encode())
                self._session(ch)
            except (ProtocolError, OSError, ConnectionError, KeyError, ValueError):
                pass
            self.stream = self.ch = None
            s.close()
            io.close()

    def drop(self):
        if self.ch:
            self.ch.close()

    def close(self):
        self.srv.close()
        self.drop()

    def _session(self, ch):
        threading.Thread(target=self._status, args=(ch,), daemon=True).start()
        while True:
            kind, body = ch.recv()
            m = json.loads(bytes(body))
            self.log.append(m)
            t = m["t"]
            if t == "ping":
                ch.send_json(t="pong", ts=m["ts"], now=time.monotonic_ns() // 1000 + 5_000_000)
            elif t == "start":
                self.stream = object()
                threading.Thread(target=self._video, args=(ch, m["video"], self.stream), daemon=True).start()
                threading.Thread(target=self._audio, args=(ch, self.stream), daemon=True).start()
            elif t == "stop":
                self.stream = None
            elif t == "camera":
                self.cam.update(m)
            elif t == "record":
                ch.send_json(t="recording", on=m["on"])
            elif t == "bye":
                return

    def _status(self, ch):
        try:
            while self.ch is ch:
                ch.send_json(t="status", battery=82, charging=True, temp=33.5, thermal=0, bitrate=12)
                time.sleep(2)
        except (OSError, ConnectionError):
            pass

    def _video(self, ch, v, token):
        w, h, fps = v["width"], v["height"], v["fps"]
        enc = av.CodecContext.create("libx265" if v["codec"] == "hevc" else "libx264", "w")
        enc.width, enc.height, enc.pix_fmt = w, h, "yuv420p"
        enc.time_base, enc.framerate = Fraction(1, 1_000_000), fps
        enc.bit_rate, enc.gop_size = int(v["bitrate"] * 1e6), fps * 2
        enc.options = {"preset": "ultrafast", "tune": "zerolatency"}
        ch.send(VCONFIG, json.dumps(dict(codec=v["codec"], width=w, height=h)).encode())
        bg, t0, n = backdrop(w, h), time.monotonic(), 0
        try:
            while self.stream is token:
                t = time.monotonic() - t0
                im = self.source(t, w, h) if self.source else person(bg.copy(), t)
                z = float(self.cam.get("zoom", 1) or 1)
                if z > 1.01:
                    cw, chh = int(w / z), int(h / z)
                    im = cv2.resize(im[(h-chh)//2:(h+chh)//2, (w-cw)//2:(w+cw)//2], (w, h))
                a = float(self.cam.get("turn", 0) or 0) + float(self.cam.get("tilt", 0) or 0)
                if a:
                    im = cv2.warpAffine(im, cv2.getRotationMatrix2D((w / 2, h / 2), -a, 1), (w, h))
                ev = float(self.cam.get("ev", 0) or 0)
                if ev:
                    im = cv2.convertScaleAbs(im, alpha=2 ** (ev / 6))
                f = av.VideoFrame.from_ndarray(im, "bgr24").reformat(format="yuv420p")
                f.pts = time.monotonic_ns() // 1000
                f.time_base = enc.time_base
                for p in enc.encode(f):
                    ch.send(VIDEO, struct.pack(">QB", p.pts + 5_000_000, FLAG_KEY if p.is_keyframe else 0) + bytes(p))
                n += 1
                time.sleep(max(0, t0 + n / fps - time.monotonic()))
        except (OSError, ConnectionError):
            pass

    def _audio(self, ch, token):
        rng, n, sr, t0 = np.random.default_rng(1), 0, 48000, time.monotonic()
        try:
            while self.stream is token:
                t = (np.arange(960) + n) / sr
                v = sum(np.sin(2 * np.pi * 140 * k * t) / k for k in range(1, 12))
                x = 0.12 * v * np.clip(np.sin(2 * np.pi * 1.3 * t), 0, 1) + rng.normal(0, 0.008, 960)
                pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
                ch.send(AUDIO, struct.pack(">Q", time.monotonic_ns() // 1000 + 5_000_000) + pcm)
                n += 960
                time.sleep(max(0, t0 + n / sr - time.monotonic()))
        except (OSError, ConnectionError):
            pass


def main(port=PORT):
    p = SimPhone(port, on_code=lambda c: print("Pairing code on the phone:", c))
    print("Simulated phone listening on 127.0.0.1:%d (Ctrl+C to stop)" % p.port)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        p.close()
