"""Plays an Edit with its cuts, covers and captions already applied."""
import subprocess, threading, time

import numpy as np
from PySide6.QtCore import QObject, Signal

from .. import editor, plat
from ..recorder import SR


class Speaker:
    def __init__(self):
        if plat.WINDOWS:
            import sounddevice as sd
            self.s = sd.RawOutputStream(samplerate=SR, channels=2, dtype="int16", latency="low")
            self.s.start()
            self.write, self.p = self.s.write, None
        else:
            self.p = subprocess.Popen(["pacat", "--playback", "--rate=%d" % SR, "--channels=2", "--format=s16le", "--latency-msec=60",
                                       "--client-name=FokalDesk Editor"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.write = self.p.stdin.write

    def close(self):
        if self.p:
            self.p.terminate()
            self.p.wait()
        else:
            self.s.abort()
            self.s.close()


class Player(QObject):
    frame = Signal(object, float)
    stopped = Signal()

    def __init__(self, edit):
        super().__init__()
        self.edit, self.want, self.playing, self.began = edit, 0.0, False, 0.0
        self.go, self.over = threading.Event(), False
        self.run_no, self.began_at = 0, 0.0
        self.go.set()
        threading.Thread(target=self._run, daemon=True, name="player").start()

    @property
    def now(self):
        """Place in the recording. While playing, removed parts are jumped over."""
        return self.edit.to_source(self.began_at + time.monotonic() - self.began) if self.playing else self.want

    def show(self, t=None):
        """Draws the picture at t again, for example after a change."""
        if self.playing:
            return
        if t is not None:
            self.want = min(max(0.0, t), max(0.0, self.edit.length - 0.03))
        self.go.set()

    def play(self, on):
        if on and not self.playing:
            if self.want >= self.edit.end - 0.1 or self.want < self.edit.start:
                self.want = self.edit.start
            self.began_at = self.edit.to_result(self.want)
            if self.edit.kept() - self.began_at < 0.1:       # only removed parts are left
                self.began_at = 0.0
            self.want = self.edit.to_source(self.began_at)
            self.run_no += 1
            self.began, self.playing = time.monotonic(), True
            if self.edit.sound:
                threading.Thread(target=self._sound, args=(self.run_no, self.want), daemon=True, name="player-sound").start()
        elif not on and self.playing:
            self.want, self.playing = self.now, False
        self.go.set()

    def close(self):
        self.over, self.playing = True, False
        self.go.set()

    def _sound(self, no, t):
        try:
            s = Speaker()
        except Exception:
            return
        try:
            for f in self.edit.joined(t):
                if not self.playing or self.run_no != no:
                    break
                s.write(np.ascontiguousarray(f.to_ndarray()).tobytes())
        except Exception:
            pass
        finally:
            s.close()

    def _run(self):
        src, cam = editor.Source(self.edit.path), None
        while not self.over:
            if not self.playing:
                self.go.wait()
                self.go.clear()
            if self.over:
                break
            t, tick = self.now, time.monotonic()
            if self.playing and self.began_at + time.monotonic() - self.began >= self.edit.kept():
                self.playing, self.want = False, self.edit.end
                self._emit(self.stopped)
                continue
            try:
                if cam is None and self.edit.camera and self.edit.layout == "reel":
                    cam = editor.Source(self.edit.camera)
                img = src.frame(t)
                if img is not None:
                    self._emit(self.frame, self.edit.render(img, cam.frame(t) if cam and self.edit.layout == "reel" else None, t), t)
            except Exception as e:
                print("player:", e)
                time.sleep(0.2)
            if self.playing:
                time.sleep(max(0.001, 1 / min(self.edit.fps, 30) - (time.monotonic() - tick)))
        src.close()
        if cam:
            cam.close()

    def _emit(self, sig, *a):
        try:
            sig.emit(*a)
        except RuntimeError:
            self.over = True
