"""Recording with hardware encoding when available, and instant replay."""
import queue, shutil, tempfile, threading, time
from fractions import Fraction
from pathlib import Path

import av
import numpy as np

SR = 48000
_enc = None


def best_encoder():
    global _enc
    if _enc is None:
        for name in ("h264_nvenc", "h264_qsv", "libx264"):
            try:
                c = av.CodecContext.create(name, "w")
                c.width, c.height, c.pix_fmt = 640, 360, "nv12" if name == "h264_qsv" else "yuv420p"
                c.time_base = Fraction(1, 30)
                f = av.VideoFrame(640, 360, c.pix_fmt)
                f.pts = 0
                c.encode(f), c.encode(None)
                _enc = name
                break
            except Exception:
                continue
    return _enc


class Recorder:
    """One output file. push_* never block; the encoder has its own thread."""

    def __init__(self, path, w, h, fps, quality=20, audio="aac", t0=None, fmt=None, kbps=0):
        self.path, self.dropped = Path(path), 0
        self.size = (w, h)
        # kbps set means a live stream: steady bitrate, and network writes that give up instead of hanging
        self.c = av.open(str(path), "w", format=fmt, timeout=(10, 10) if kbps else None,
                         options={"flvflags": "no_duration_filesize"} if fmt == "flv" else {})
        self.t0 = t0 or time.monotonic()
        name = best_encoder()
        self.v = self.c.add_stream(name, rate=fps)
        cc = self.v.codec_context
        cc.width, cc.height, cc.pix_fmt = w, h, "nv12" if name == "h264_qsv" else "yuv420p"
        cc.time_base = Fraction(1, 90000)
        cc.gop_size = fps * 2
        cc.max_b_frames = 0   # decode order = display order, which keeps replay joins simple
        cc.options = {"libx264": {"preset": "veryfast", "crf": str(quality)},
                          "h264_nvenc": {"preset": "p4", "rc": "vbr", "cq": str(quality), "b": "0"},
                          "h264_qsv": {"global_quality": str(quality)}}[name]
        if kbps:
            cc.bit_rate = kbps * 1000
            cc.options = {"libx264": {"preset": "veryfast", "tune": "zerolatency", "maxrate": "%dk" % kbps, "bufsize": "%dk" % (kbps * 2)},
                          "h264_nvenc": {"preset": "p4", "rc": "cbr", "b": "0"}, "h264_qsv": {}}[name]
        self.a = self.c.add_stream(audio, rate=SR, layout="mono")
        if audio == "aac":
            self.a.codec_context.bit_rate = 160_000
        self.q, self.samples, self.lastv = queue.Queue(90), 0, -1
        self.error = ""
        self.th = threading.Thread(target=self._run, daemon=True, name="recorder")
        self.th.start()

    @property
    def seconds(self):
        return time.monotonic() - self.t0

    def push_video(self, img):
        try:
            self.q.put_nowait(("v", time.monotonic() - self.t0, img))
        except queue.Full:
            self.dropped += 1

    def push_audio(self, x):
        try:
            self.q.put_nowait(("a", time.monotonic() - self.t0, x))
        except queue.Full:
            self.dropped += 1

    def _audio(self, x):
        f = av.AudioFrame.from_ndarray((x * 32767).astype(np.int16)[None], "s16", "mono")
        f.sample_rate, f.pts, f.time_base = SR, self.samples, Fraction(1, SR)
        self.samples += len(x)
        for p in self.a.encode(f):
            self.c.mux(p)

    def _run(self):
        try:
            while True:
                k, t, d = self.q.get()
                if k == "end":
                    break
                if k == "v":
                    pts = int(t * 90000)
                    if pts <= self.lastv:
                        continue
                    self.lastv = pts
                    f = av.VideoFrame.from_ndarray(d, "bgr24")
                    f.pts, f.time_base = pts, Fraction(1, 90000)
                    for p in self.v.encode(f):
                        self.c.mux(p)
                else:   # fill gaps so sound stays in step with the picture
                    gap = int(t * SR) - len(d) - self.samples
                    if gap > SR // 10:
                        self._audio(np.zeros(gap, np.float32))
                    self._audio(d)
            for s in (self.v, self.a):
                for p in s.encode(None):
                    self.c.mux(p)
        except Exception as e:
            self.error = str(e)
        finally:
            try:
                self.c.close()
            except Exception as e:
                self.error = self.error or str(e)

    def stop(self):
        self.q.put(("end", 0, None))
        self.th.join(30)
        return self.path


class Replay:
    """Keeps the last N seconds as short segments in private temporary files."""
    SEG = 4.0

    def __init__(self, w, h, fps, seconds):
        self.args, self.seconds = (w, h, fps), seconds
        self.dir = Path(tempfile.mkdtemp(prefix="fokaldesk-replay-"))
        self.done, self.cur, self.n = [], None, 0
        self.lock = threading.Lock()
        self._next()

    def _next(self):
        old = self.cur
        self.n += 1
        self.cur = Recorder(self.dir / ("%05d.mkv" % self.n), *self.args, quality=23, audio="pcm_s16le")
        if old:
            self.done.append((old.stop(), old.seconds))
            while sum(d for _, d in self.done[1:]) > self.seconds:
                self.done.pop(0)[0].unlink(missing_ok=True)

    def push_video(self, img):
        if self.cur.seconds >= self.SEG and self.lock.acquire(blocking=False):
            def roll():
                try:
                    self._next()
                finally:
                    self.lock.release()
            threading.Thread(target=roll, daemon=True).start()
        self.cur.push_video(img)

    def push_audio(self, x):
        self.cur.push_audio(x)

    def save(self, path):
        with self.lock:
            self._next()
            files = [p for p, _ in self.done]
            join(files, path)
        return path

    def close(self):
        with self.lock:
            self.cur.stop()
        shutil.rmtree(self.dir, ignore_errors=True)


def join(files, path):
    """Copy the video and encode the sound once, so joins are inaudible."""
    out = av.open(str(path), "w")
    v = a = None
    at, samples = 0.0, 0

    def sound(x):
        nonlocal samples
        fr = av.AudioFrame.from_ndarray(np.ascontiguousarray(x, np.int16).reshape(1, -1), "s16", "mono")
        fr.sample_rate, fr.pts, fr.time_base = SR, samples, Fraction(1, SR)
        samples += fr.samples
        for q in a.encode(fr):
            out.mux(q)
    for f in files:
        with av.open(str(f)) as i:
            if v is None:
                v = out.add_stream_from_template(i.streams.video[0])
                a = out.add_stream("aac", rate=SR, layout="mono")
            end = 0.0
            for p in i.demux():
                if p.pts is None:
                    continue
                if p.stream.type == "video":
                    t = float(p.pts * p.time_base)
                    end = max(end, t)
                    p.pts = p.dts = int((t + at) * 90000)
                    p.time_base, p.stream = Fraction(1, 90000), v
                    out.mux(p)
                else:
                    for fr in p.decode():
                        sound(fr.to_ndarray())
            at += end + 1 / 30
            short = int(at * SR) - samples
            if short > 0:
                sound(np.zeros(short, np.int16))
    if a:
        for q in a.encode(None):
            out.mux(q)
    out.close()
