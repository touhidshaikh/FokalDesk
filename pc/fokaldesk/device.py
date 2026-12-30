"""One connected phone: connection, decoding, clock sync and commands."""
import json, queue, struct, threading, time

import av
import numpy as np

from . import transport
from .proto import (AUDIO, FLAG_KEY, JSON, VCONFIG, VIDEO, NotPaired, ProtocolError, pc_handshake)


def now_us():
    return time.monotonic_ns() // 1000


class PhoneLink:
    """addr is ("tcp", host, port), ("adb", serial) or ("aoa", bus, address)."""

    def __init__(self, addr, pairs, host_name, on_event, confirm):
        self.addr, self.pairs, self.host_name = addr, pairs, host_name
        self.on_event, self._confirm = on_event, confirm
        self.id = self.name = None
        self.state = "connecting"
        self.caps, self.status = {}, {}
        self.frame, self.frame_pts, self.frame_no = None, 0, 0
        self.on_audio = None
        self.offset_us = None      # phone clock minus PC clock
        self.latency_ms = self.rtt_ms = 0.0
        self.fps = self.mbps = 0.0
        self.streaming = False
        self.asked = 0.0
        self.ch = None
        self._stop = threading.Event()
        self._vq = queue.Queue(maxsize=120)
        self._codec = "h264"
        self._best_rtt = 1e9
        self.new_frame = threading.Condition()
        self.want = None           # last start command, replayed on reconnect
        self.sticky = {}           # last camera/mic/prompter command, replayed too
        threading.Thread(target=self._run, daemon=True, name="link").start()
        threading.Thread(target=self._decode, daemon=True, name="decode").start()

    # -- public ---------------------------------------------------------------
    def send(self, t, **kw):
        if t in ("camera", "mic", "prompter"):
            self.sticky.setdefault(t, {}).update(kw)
        ch = self.ch
        if ch:
            try:
                ch.send_json(t=t, **kw)
            except (OSError, ConnectionError):
                pass

    def start(self, video):
        if self.want != video or not self.streaming:
            self.want = dict(video)
            self.asked = time.time()
            self.streaming = True
            self.send("start", video=self.want)

    def nudge(self):
        """Ask again if no picture arrived, e.g. another app held the camera."""
        if self.want and self.frame is None and time.time() - self.asked > 6:
            self.asked = time.time()
            self.send("start", video=self.want)

    def stop_stream(self):
        self.want, self.streaming = None, False
        self.frame = None
        self.send("stop")

    def close(self):
        self._stop.set()
        self.send("bye")
        if self.ch:
            self.ch.close()
        self._set("closed")

    def pts_to_local(self, pts):
        return pts - self.offset_us if self.offset_us is not None else now_us()

    # -- internals ------------------------------------------------------------
    def _set(self, s, detail=""):
        self.state = s
        self.on_event(self, s, detail)

    def _open(self):
        k = self.addr[0]
        if k == "tcp":
            return transport.tcp_connect(self.addr[1], self.addr[2])
        if k == "adb":
            return transport.adb_connect(self.addr[1])
        return transport.aoa_connect(self.addr[1], self.addr[2])

    def _run(self):
        delay, first = 0.5, True
        while not self._stop.is_set():
            io = None
            try:
                self._set("connecting")
                io = self._open()
                if self.addr[0] != "aoa":
                    io.set_timeout(90 if first else 8)   # leave time to compare codes
                ch, pid, name, psk = pc_handshake(io, self.pairs.id, self.host_name, self.pairs.psk,
                                                  self._confirm if first else None)
                if psk:
                    self.pairs.add(pid, name, psk, list(self.addr))
                elif self.pairs.phones.get(pid, {}).get("addr") != list(self.addr):
                    self.pairs.phones[pid]["addr"] = list(self.addr)
                    self.pairs.save()
                io.set_timeout(8)
                self.id, self.name, self.ch = pid, name, ch
                self._best_rtt, first, delay = 1e9, False, 0.5
                self._set("connected")
                for t, kw in list(self.sticky.items()):
                    self.send(t, **kw)
                if self.want:
                    self.send("start", video=self.want)
                threading.Thread(target=self._pinger, args=(ch,), daemon=True).start()
                while not self._stop.is_set():
                    self._handle(*ch.recv())
            except (NotPaired, ProtocolError) as e:
                self._set("failed", str(e))
                self._stop.set()
            except (OSError, ConnectionError, struct.error) as e:
                if first and self.state != "connected" and self.addr[0] != "aoa" and not self.id:
                    self._set("failed", "Could not reach the phone: %s" % e)
                    self._stop.set()
                elif not self._stop.is_set():
                    self._set("reconnecting", str(e))
            except Exception as e:
                self._set("failed", "%s: %s" % (type(e).__name__, e))
                self._stop.set()
            finally:
                self.ch, self.frame = None, None
                if io:
                    try:
                        io.close()
                    except Exception:
                        pass
            self._stop.wait(delay)
            delay = min(delay * 1.6, 5)

    def _pinger(self, ch):
        n = last = 0
        while self.ch is ch and not self._stop.is_set():
            self.send("ping", ts=now_us(), lat=round(self.latency_ms), fps=round(self.fps))
            self.mbps = (ch.bytes_in - last) * 8 / 1e6
            last = ch.bytes_in
            f = self.frame_no
            self.fps, n = f - n, f
            time.sleep(1)

    def _handle(self, kind, body):
        if kind == VIDEO:
            pts, flags = struct.unpack_from(">QB", body)
            try:
                self._vq.put_nowait((pts, flags, bytes(body[9:])))
            except queue.Full:
                with self._vq.mutex:
                    self._vq.queue.clear()
                self.send("keyframe")
        elif kind == AUDIO:
            if self.on_audio:
                pts, = struct.unpack_from(">Q", body)
                self.on_audio(self, pts, np.frombuffer(body[8:], "<i2").astype(np.float32) / 32768)
        elif kind == VCONFIG:
            self._codec = json.loads(bytes(body))["codec"]
            self._vq.put((0, -1, b""))
        elif kind == JSON:
            m = json.loads(bytes(body))
            t = m.get("t")
            if t == "pong":
                rtt = now_us() - m["ts"]
                self.rtt_ms = rtt / 1000
                self._best_rtt *= 1.02   # let old samples age out (clock drift)
                if rtt <= self._best_rtt or self.offset_us is None:
                    self._best_rtt = rtt
                    self.offset_us = m["now"] - (m["ts"] + rtt // 2)
            elif t == "caps":
                self.caps = m
                self.on_event(self, "caps", m)
            elif t == "status":
                self.status = m
                self.on_event(self, "status", m)
            else:
                self.on_event(self, "msg", m)

    def _decode(self):
        dec, wait_key = None, True
        while not self._stop.is_set():
            try:
                pts, flags, data = self._vq.get(timeout=0.5)
            except queue.Empty:
                continue
            if flags == -1:
                dec, wait_key = None, True
                continue
            if wait_key and not flags & FLAG_KEY:
                continue
            if dec is None:
                dec = av.CodecContext.create("hevc" if self._codec == "hevc" else "h264", "r")
                dec.options = {"flags": "low_delay"}
                dec.thread_type = "SLICE"
            wait_key = False
            try:
                pk = av.Packet(data)
                pk.pts = pts
                frames = dec.decode(pk)
            except av.FFmpegError:
                dec, wait_key = None, True
                self.send("keyframe")
                continue
            for f in frames:
                self.frame_no += 1
                if self._vq.qsize() > 2:   # behind: keep decoding, skip conversion
                    continue
                img = f.to_ndarray(format="bgr24")
                if not self.streaming:
                    continue
                with self.new_frame:
                    self.frame, self.frame_pts = img, f.pts
                    self.new_frame.notify_all()
                lat = (now_us() - self.pts_to_local(f.pts)) / 1000
                self.latency_ms += 0.1 * (lat - self.latency_ms)
