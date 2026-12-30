"""Changes scene by itself: the screen while you work on it, your face while you talk.

It watches the captured picture for movement, not the keyboard, so nothing you type is read.
"""
import cv2
import numpy as np

SCREEN = ("Screen", "Picture in picture", "Side by side")


class AutoScene:
    def __init__(self):
        self.reset()

    def reset(self):
        self.prev, self.when = None, np.full((90, 160), -1e9)
        self.looked = self.changed = self.worked = self.spoke = -1e9
        self.hits = 0
        self.wait = -1e9

    def manual(self, now):
        """The person chose a scene, so leave it alone for a while."""
        self.wait = now + 20

    def watch(self, now, frame):
        if frame is None or now - self.looked < 0.25:
            return
        self.looked = now
        g = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (160, 90), interpolation=cv2.INTER_AREA)
        if self.prev is not None and self.prev.shape == g.shape:
            moved = cv2.absdiff(g, self.prev) > 6
            # Typing and scrolling reach new places. A caret, a clock or a spinner keeps changing the same one.
            fresh = np.count_nonzero(moved & (now - self.when > 3)) >= 1
            self.when[moved] = now
            self.hits = min(self.hits + 1, 4) if fresh else max(self.hits - 1, 0)
            if self.hits >= 2:
                self.worked = now
        self.prev = g

    def next(self, now, A, current, frame, voice_db):
        """-> a scene to change to, or None."""
        self.watch(now, frame)
        if voice_db > -42:
            self.spoke = now
        if now < self.wait or now - self.changed < A["hold"] or current == "Break":
            return None
        if now - self.worked < 1.0:
            want = A["screen"]
        elif now - self.spoke < 1.0 and now - self.worked > A["hold"]:
            want = A["talk"]
        else:
            return None
        if want == current:
            return None
        self.changed = now
        return want
