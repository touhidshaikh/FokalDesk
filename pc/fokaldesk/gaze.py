"""Eye contact: moves the irises a little so that reading beside the lens looks like looking into it.

Uses MediaPipe's face, landmark and iris models (Apache 2.0) on this computer. The move is deliberately small: a large
one looks wrong. It fades out when the person blinks, turns away, or really looks somewhere else.
"""
import cv2
import numpy as np

from .look import ASSETS

# corner, corner, upper lids, lower lids in the 468-point face mesh; image left first
EYES = ((33, 133, (160, 159, 158), (144, 145, 153)), (362, 263, (385, 386, 387), (380, 374, 373)))


def _anchors():
    r = []
    for n, k in ((16, 2), (8, 6)):
        c = (np.arange(n) + 0.5) / n
        y, x = np.meshgrid(c, c, indexing="ij")
        r.append(np.repeat(np.stack([x.ravel(), y.ravel()], 1), k, 0))
    return np.concatenate(r)


def _blob(img, m, n, lo):
    """The square patch that matrix m maps to, as the network wants it."""
    p = cv2.warpAffine(img, m, (n, n), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
    x = p[None, :, :, ::-1].astype(np.float32).transpose(0, 3, 1, 2)
    return x / 127.5 - 1 if lo else x / 255


def _square(cx, cy, size, angle, n):
    """Affine from the image to an n x n patch around a turned square."""
    c, s = np.cos(angle), np.sin(angle)
    k = n / size
    return np.float32([[c * k, s * k, n / 2 - k * (c * cx + s * cy)], [-s * k, c * k, n / 2 - k * (-s * cx + c * cy)]])


def _back(m, p):
    return cv2.transform(np.float32(p)[None], cv2.invertAffineTransform(m))[0]


class EyeContact:
    def __init__(self):
        self.det = self.mesh = self.iris = None
        self.roi = None            # where the face is: centre x, centre y, size, angle
        self.shift = np.zeros(2)
        self.level = 0.0
        self.anchors = _anchors()
        self.error = ""

    def _load(self):
        if self.det is None:
            self.det, self.mesh, self.iris = (cv2.dnn.readNetFromTFLite(str(ASSETS / (n + ".tflite"))) for n in
                                              ("face_detection_short_range", "face_landmark", "iris_landmark"))

    def find(self, img):
        h, w = img.shape[:2]
        size = max(h, w)
        m = _square(w / 2, h / 2, size, 0, 128)
        self.det.setInput(_blob(img, m, 128, True))
        reg, cls = self.det.forward(["regressors", "classificators"])
        reg, cls = reg.reshape(-1, 16), cls.ravel()
        i = int(cls.argmax())
        if cls[i] < 0.4:      # a logit; 0.4 is about 60 percent sure
            return None
        a = self.anchors[i]
        p = reg[i].reshape(-1, 2) / 128
        c, wh = a + p[0], p[1]
        eyes = a + p[2:4]
        q = _back(m, np.concatenate([c[None], eyes]) * 128)
        d = q[2] - q[1]
        return float(q[0][0]), float(q[0][1]), float(wh.max() * size * 1.5), float(np.arctan2(d[1], d[0]))

    def landmarks(self, img):
        """468 points in the picture, or None. Follows the face between frames and searches again when it is lost."""
        for fresh in (False, True):
            if fresh or self.roi is None:
                self.roi = self.find(img)
                if self.roi is None:
                    return None
            m = _square(*self.roi, 192)
            self.mesh.setInput(_blob(img, m, 192, False))
            out = {o.size: o for o in self.mesh.forward(["conv2d_21", "conv2d_31"])}
            score = float(out[1].ravel()[0])
            if 1 / (1 + np.exp(-np.clip(score, -20, 20))) < 0.5:
                self.roi = None
                if fresh:
                    return None
                continue
            pts = _back(m, out[1404].reshape(-1, 3)[:, :2])
            lo, hi = pts.min(0), pts.max(0)
            d = pts[263] - pts[33]
            self.roi = (*((lo + hi) / 2).tolist(), float((hi - lo).max() * 1.5), float(np.arctan2(d[1], d[0])))
            return pts
        return None

    def iris_at(self, img, a, b, right):
        """Centre and radius of the iris between eye corners a and b."""
        d = b - a
        width = float(np.hypot(*d))
        m = _square(*((a + b) / 2), width * 2.3, float(np.arctan2(d[1], d[0])), 64)
        if right:      # the model knows one side only, so the other is mirrored
            m = np.float32([[-1, 0, 64], [0, 1, 0]]) @ np.vstack([m, [0, 0, 1]]).astype(np.float32)
        self.iris.setInput(_blob(img, m, 64, False))
        p = self.iris.forward("output_iris").reshape(-1, 3)[:, :2]
        q = _back(m, p)
        return q[0], float(np.mean(np.hypot(*(q[1:] - q[0]).T)))

    def process(self, img, strength):
        """strength 0 to 100. Returns a changed copy, or the same picture when there is nothing to do."""
        try:
            self._load()
            s = min(1.0, 960 / max(img.shape[:2]))
            small = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else img
            pts = self.landmarks(small)
        except cv2.error as e:
            self.error = "Eye contact is unavailable: %s" % str(e).splitlines()[0][:120]
            return img
        if pts is None:
            self.level = 0.0
            return img
        jobs, want = [], 1.0
        for n, (ia, ib, up, down) in enumerate(EYES):
            a, b = pts[ia], pts[ib]
            width = float(np.hypot(*(b - a)))
            top, low = pts[list(up)].mean(0), pts[list(down)].mean(0)
            opening = float(np.hypot(*(low - top)))
            want = min(want, np.clip((opening / width - 0.13) / 0.08, 0, 1))     # closing eyes
            c, r = self.iris_at(small, a, b, n == 1)
            mid = (a + b) / 2 * 0.5 + (top + low) / 2 * 0.5
            off = mid - c
            want = min(want, np.clip((0.42 - float(np.hypot(*off)) / width) / 0.12, 0, 1))   # really looking away
            jobs.append((c, r, off, width, opening))
        a, b = pts[33], pts[263]
        nose = (pts[1] - a) @ (b - a) / max(float((b - a) @ (b - a)), 1e-6)     # 0.5 when facing the lens
        want = min(want, np.clip((0.24 - abs(nose - 0.5)) / 0.08, 0, 1))
        self.level += 0.25 * (want - self.level)
        k = self.level * strength / 100
        if k < 0.02:
            return img
        out = img.copy()
        # both eyes move alike, or they would seem to cross
        move = np.mean([off / width for _, _, off, width, _ in jobs], 0)
        move = move * min(1.0, 0.22 / max(float(np.hypot(*move)), 1e-6))
        if np.hypot(*(move - self.shift)) > 0.012:     # ignore jitter in the landmarks
            self.shift = self.shift + 0.35 * (move - self.shift)
        for c, r, _, width, opening in jobs:
            self._warp(img, out, c / s, max(r, 0.18 * width) / s, self.shift * width * k / s, width / s, opening / s)
        return out

    @staticmethod
    def _warp(src, dst, c, r, move, width, opening):
        h, w = src.shape[:2]
        rx, ry = width * 0.62, max(opening * 0.95, r * 1.25)
        x0, x1 = int(max(0, c[0] - rx)), int(min(w, c[0] + rx + 1))
        y0, y1 = int(max(0, c[1] - ry)), int(min(h, c[1] + ry + 1))
        if x1 - x0 < 8 or y1 - y0 < 8:
            return
        yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
        d = np.sqrt(((xx - c[0] - move[0] * .5) / rx) ** 2 + ((yy - c[1] - move[1] * .5) / ry) ** 2)
        core = 0.38      # the iris moves as one piece; the white around it stretches
        t = np.clip((1 - d) / (1 - core), 0, 1)
        t = (t * t * (3 - 2 * t)).astype(np.float32)
        dst[y0:y1, x0:x1] = cv2.remap(src, xx - np.float32(move[0]) * t, yy - np.float32(move[1]) * t, cv2.INTER_LINEAR,
                                      borderMode=cv2.BORDER_REPLICATE)
