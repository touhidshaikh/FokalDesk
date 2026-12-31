"""The picture of one phone with its look applied. Two phones have one of these each, because background blur,
framing and eye contact all follow a person over time."""
from .gaze import EyeContact
from .look import Look
from .redact import CameraRedactor


class Shot:
    def __init__(self):
        self.look, self.eyes, self.redactor = Look(), EyeContact(), CameraRedactor()
        self.raw = self.img = None

    def update(self, raw, S):
        """-> True if there is a new picture"""
        if raw is None:
            self.raw = self.img = None
            return False
        if raw is self.raw and self.img is not None:
            return False
        self.raw = raw
        if S["eyes"]["on"] and not S["desk"]["enabled"]:
            raw = self.eyes.process(raw, S["eyes"]["strength"])
        img = self.look.process(raw, S["look"], S["desk"])
        if S["demo"]["on_camera"]:
            self.redactor.style = S["demo"]["style"]
            img = self.redactor.process(img)
        self.img = img
        return True
