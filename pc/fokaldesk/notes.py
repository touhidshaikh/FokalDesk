"""A small file saved next to each recording: which scene was on when, and what was said. The editor uses it."""
import json, time
from pathlib import Path


def path_for(video):
    return Path(video).with_suffix(".fokal.json")


class Notes:
    def __init__(self, t0):
        self.t0 = t0
        self.scenes, self.said, self.marks = [], [], []
        self.camera = ""

    def now(self):
        return round(max(0.0, time.monotonic() - self.t0), 2)

    def scene(self, name, rects):
        """rects: where the screen and the camera are in the picture, as fractions."""
        e = dict(t=self.now(), scene=name, **rects)
        if self.scenes and {k: v for k, v in self.scenes[-1].items() if k != "t"} == {k: v for k, v in e.items() if k != "t"}:
            return
        self.scenes.append(e)

    def mark(self, text=""):
        self.marks.append(dict(t=self.now(), text=str(text)[:80]))

    def heard(self, words):
        self.said += [dict(t=round(max(0.0, a - self.t0), 2), e=round(max(0.0, b - self.t0), 2), w=w) for w, a, b in words]

    def save(self, video):
        path_for(video).write_text(json.dumps(dict(v=1, scenes=self.scenes, words=self.said, marks=self.marks,
                                                   camera=self.camera)), encoding="utf-8")


def load(video):
    try:
        d = json.loads(path_for(video).read_text(encoding="utf-8"))
        ok = [s for s in d["scenes"] if isinstance(s["t"], (int, float)) and isinstance(s["scene"], str)]
        return dict(scenes=ok, words=list(d.get("words", [])), marks=list(d.get("marks", [])),
                    camera=Path(str(d.get("camera", ""))).name)     # never a path outside the folder
    except (OSError, ValueError, KeyError, TypeError):
        return dict(scenes=[], words=[], marks=[], camera="")
