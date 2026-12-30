"""Picture processing: colour, background, chroma key, auto-framing, desk mode."""
import re
from pathlib import Path

import cv2
import numpy as np

from . import native

ASSETS = Path(__file__).parent / "assets"
N = 33
PRESETS = {
    "Natural": dict(exposure=0, contrast=0, saturation=0, temperature=0, tint=0),
    "Clean bright": dict(exposure=14, contrast=6, saturation=6, temperature=-4, tint=0),
    "Warm studio": dict(exposure=6, contrast=10, saturation=8, temperature=18, tint=2),
    "Cinematic": dict(exposure=-4, contrast=24, saturation=-12, temperature=8, tint=-3),
    "Cool tech": dict(exposure=2, contrast=16, saturation=-4, temperature=-20, tint=0),
    "Mono": dict(exposure=4, contrast=18, saturation=-100, temperature=0, tint=0),
}


def hex_bgr(h):
    h = h.lstrip("#")
    return int(h[4:6], 16), int(h[2:4], 16), int(h[0:2], 16)


def load_cube(path):
    """Read a .cube 3D LUT as [r][g][b] -> RGB floats."""
    size, rows, lo, hi = None, [], np.zeros(3), np.ones(3)
    with open(path, errors="replace") as f:
        for line in f:
            line = line.strip()
            if line.startswith("LUT_3D_SIZE"):
                size = int(line.split()[1])
                if not 2 <= size <= 129:
                    raise ValueError("unsupported LUT size")
            elif line.startswith("LUT_1D_SIZE"):
                raise ValueError("this is a 1D LUT; FokalDesk needs a 3D .cube file")
            elif line.startswith("DOMAIN_MIN"):
                lo = np.array(line.split()[1:4], float)
            elif line.startswith("DOMAIN_MAX"):
                hi = np.array(line.split()[1:4], float)
            elif re.match(r"^[-+0-9.]", line):
                rows.append([float(x) for x in line.split()[:3]])
    if not size or len(rows) != size ** 3:
        raise ValueError("not a valid 3D .cube file")
    # .cube files vary red fastest
    return np.array(rows, np.float32).reshape(size, size, size, 3).transpose(2, 1, 0, 3), lo, hi


def sample_cube(cube, rgb):
    t, lo, hi = cube
    n = t.shape[0]
    p = np.clip((rgb - lo) / (hi - lo), 0, 1) * (n - 1)
    i = np.minimum(p.astype(int), n - 2)
    f = p - i
    out = 0
    for r in (0, 1):
        for g in (0, 1):
            for b in (0, 1):
                w = (np.where(r, f[..., 0], 1 - f[..., 0]) * np.where(g, f[..., 1], 1 - f[..., 1])
                     * np.where(b, f[..., 2], 1 - f[..., 2]))
                out = out + w[..., None] * t[i[..., 0] + r, i[..., 1] + g, i[..., 2] + b]
    return out


class Grade:
    """Bakes every colour control into one LUT, so cost never grows with effects."""

    def __init__(self):
        self.key = self.table = self.cube = self.cube_path = None
        self.identity = True
        self.lift = 0.0
        self.error = ""
        g = np.linspace(0, 1, N, dtype=np.float32)
        self.grid = np.stack(np.meshgrid(g, g, g, indexing="ij"), -1)

    def bake(self, L):
        if L["lut"] != self.cube_path:
            self.cube_path, self.cube, self.error = L["lut"], None, ""
            if L["lut"]:
                try:
                    self.cube = load_cube(L["lut"])
                except (OSError, ValueError) as e:
                    self.error = str(e)
        lift = round(self.lift, 1)
        key = (L["exposure"], L["contrast"], L["saturation"], L["temperature"], L["tint"], L["lut"], L["lut_mix"], lift)
        if key == self.key:
            return
        self.key = key
        x = self.grid.copy()
        self.identity = not any(key[:5]) and self.cube is None and lift == 0
        if self.identity:
            return
        if lift:
            x = x ** (1 / (1 + lift))
        x *= 2 ** (L["exposure"] / 50)
        t, m = L["temperature"] / 100 * 0.25, L["tint"] / 100 * 0.2
        x *= np.array([1 + t, 1 - m, 1 - t], np.float32)
        c = L["contrast"] / 100
        if c:
            y = np.clip(x, 0, 1)
            x = x + c * (y * y * (3 - 2 * y) - y) * (1.6 if c > 0 else 1.0)
        s = L["saturation"] / 100
        if s:
            lum = (x @ np.array([0.2126, 0.7152, 0.0722], np.float32))[..., None]
            if s > 0:   # leave skin hues mostly alone when boosting
                r, g, b = x[..., 0], x[..., 1], x[..., 2]
                mx, mn = x.max(-1), x.min(-1)
                hue = np.where((mx > mn) & (r >= mx), (g - b) / np.maximum(mx - mn, 1e-4) * 60, 180)
                s = s * (1 - 0.7 * np.exp(-((hue - 22) / 16) ** 2))[..., None]
            x = lum + (x - lum) * (1 + s)
        x = np.clip(x, 0, 1)
        if self.cube is not None:
            k = L["lut_mix"] / 100
            x = np.clip(x * (1 - k) + sample_cube(self.cube, x) * k, 0, 1)
        self.table = np.ascontiguousarray(np.round(x[..., ::-1] * 255 * 128).astype(np.uint16))
        self.small = None

    def measure(self, img, on):
        if not on:
            self.lift = 0.0
            return
        m = cv2.mean(cv2.cvtColor(img[::16, ::16], cv2.COLOR_BGR2GRAY))[0] / 255
        self.lift += 0.06 * (float(np.clip((0.42 - m) * 3.2, 0, 1.2)) - self.lift)

    def apply(self, img):
        if self.identity:
            return img
        if native.lib:
            img = np.ascontiguousarray(img)
            out = np.empty_like(img)
            native.lib.fk_lut3d(img.ctypes.data, out.ctypes.data, img.shape[0] * img.shape[1], self.table.ctypes.data, N)
            return out
        if self.small is None:   # 64^3 nearest table for the numpy path
            q = np.clip((np.arange(64) * 4 + 2) * (N - 1) / 255, 0, N - 1)
            t = self.table.astype(np.float32) / 128
            for ax in range(3):
                i = np.minimum(q.astype(int), N - 2)
                f = (q - i).reshape([-1 if a == ax else 1 for a in range(4)])
                t = np.take(t, i, ax) * (1 - f) + np.take(t, i + 1, ax) * f
            self.small = np.round(t).astype(np.uint8).reshape(-1, 3)
        i = (img[..., 2] >> 2).astype(np.int32) << 12 | (img[..., 1] >> 2).astype(np.int32) << 6 | img[..., 0] >> 2
        low = cv2.subtract(img & 3, 2, dtype=cv2.CV_16S)
        return cv2.add(self.small[i], low, dtype=cv2.CV_8U)


class Segmenter:
    """MediaPipe selfie segmentation (Apache 2.0), run locally on the CPU."""

    def __init__(self):
        self.net = self.prev = None

    def mask(self, img):
        if self.net is None:
            self.net = cv2.dnn.readNetFromTFLite(str(ASSETS / "selfie_segmentation_landscape.tflite"))
        h, w = img.shape[:2]
        small = cv2.resize(img, (256, 144), interpolation=cv2.INTER_AREA)
        self.net.setInput(cv2.dnn.blobFromImage(small, 1 / 255.0, swapRB=True))
        m = self.net.forward()[0, 0]
        if self.prev is not None and self.prev.shape == m.shape:
            # hold steady areas, follow fast changes
            k = np.clip(np.abs(m - self.prev) * 2.5, 0.35, 1)
            m = self.prev + k * (m - self.prev)
        self.prev = m
        gw, gh = 480, 270
        guide = cv2.cvtColor(cv2.resize(img, (gw, gh), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        return guided(guide.astype(np.float32) / 255, cv2.resize(m, (gw, gh)), 6, 1e-3)


def guided(I, p, r, eps):
    k = (2 * r + 1, 2 * r + 1)
    b = lambda x: cv2.blur(x, k)
    mi, mp = b(I), b(p)
    a = (b(I * p) - mi * mp) / (b(I * I) - mi * mi + eps)
    return np.clip(b(a) * I + b(mp - a * mi), 0, 1)


def cover(img, w, h):
    s = max(w / img.shape[1], h / img.shape[0])
    im = cv2.resize(img, (max(w, round(img.shape[1] * s)), max(h, round(img.shape[0] * s))),
                    interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
    y, x = (im.shape[0] - h) // 2, (im.shape[1] - w) // 2
    return im[y:y + h, x:x + w]


def fit_box(img, w, h, bg):
    """The whole picture inside w x h, with bars where the shape differs."""
    s = min(w / img.shape[1], h / img.shape[0])
    nw, nh = max(1, min(w, round(img.shape[1] * s))), max(1, min(h, round(img.shape[0] * s)))
    out = np.full((h, w, 3), bg, np.uint8)
    y, x = (h - nh) // 2, (w - nw) // 2
    out[y:y + nh, x:x + nw] = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
    return out


class Look:
    def __init__(self):
        self.grade, self.seg = Grade(), Segmenter()
        self.box = None
        self.bg_key = self.bg = None
        self.quad = None
        self.subject_x = 0.5

    def background(self, L, img):
        h, w = img.shape[:2]
        if L["background"] == "blur":
            q = cv2.resize(img, (w // 6, h // 6), interpolation=cv2.INTER_AREA)
            return cv2.resize(cv2.GaussianBlur(q, (0, 0), 0.6 + L["blur"] / 100 * w / 130), (w, h))
        key = (L["background"], L["bg_image"], L["bg_color"], w, h)
        if key != self.bg_key:
            self.bg_key = key
            pic = cv2.imread(L["bg_image"]) if L["background"] == "image" and L["bg_image"] else None
            self.bg = cover(pic, w, h) if pic is not None else np.full((h, w, 3), hex_bgr(L["bg_color"]), np.uint8)
        return self.bg

    def chroma_mask(self, img, L):
        small = cv2.resize(img, (img.shape[1] // 2, img.shape[0] // 2), interpolation=cv2.INTER_AREA)
        ycc = cv2.cvtColor(small, cv2.COLOR_BGR2YCrCb)
        k = cv2.cvtColor(np.uint8([[hex_bgr(L["chroma_color"])]]), cv2.COLOR_BGR2YCrCb)[0, 0].astype(int)
        d = cv2.absdiff(ycc, (0, int(k[1]), int(k[2]), 0))
        dist = cv2.addWeighted(d[:, :, 1], 1, d[:, :, 2], 1, 0)
        t = L["chroma_tol"]
        return cv2.GaussianBlur(np.clip((dist.astype(np.float32) - t) / max(8, t * 0.5), 0, 1), (0, 0), 0.8)

    def process(self, img, L, desk):
        if desk["enabled"]:
            return self.desk(img, desk)
        h, w = img.shape[:2]
        need_ai = L["autoframe"] or L["background"] != "none" and not L["chroma"]
        ai = self.seg.mask(img) if need_ai else None
        if L["background"] != "none":
            m = self.chroma_mask(img, L) if L["chroma"] else ai
            if not L["chroma"]:
                e = 0.5 - L["edge"] / 100 * 0.42
                m = np.clip((m - 0.5) / (2 * e + 1e-3) + 0.5, 0, 1)
            m = cv2.resize(m, (w, h))
            fg = img
            if L["chroma"]:   # remove green spill from the subject's edges
                g = cv2.max(img[:, :, 0], img[:, :, 2])
                fg = img.copy()
                fg[:, :, 1] = cv2.min(img[:, :, 1], g)
            img = cv2.blendLinear(fg, self.background(L, img), m, 1 - m)
        if L["autoframe"]:
            img = self.autoframe(img, ai, L["framing"])
        else:
            self.box = None
        self.grade.measure(img, L["lowlight"])
        self.grade.bake(L)
        img = self.grade.apply(img)
        return cv2.flip(img, 1) if L["mirror"] else img

    def autoframe(self, img, m, tight):
        h, w = img.shape[:2]
        b = m > 0.6
        rows = np.flatnonzero(b.mean(1) > 0.015)
        full = np.array([0.5, 0.5, 1.0])
        if self.box is None:
            self.box = full
        target = full
        if len(rows) > 8:
            top = rows[0] / m.shape[0]
            # the head is the upper part of the silhouette: centre on it
            band = b[rows[0]:rows[0] + max(6, int(0.28 * (rows[-1] - rows[0])))]
            cols = np.flatnonzero(band.any(0))
            cx = (cols[0] + cols[-1]) / 2 / m.shape[1]
            head = max(0.12, (cols[-1] - cols[0]) / m.shape[1] * w / h * 1.25)
            size = float(np.clip(head * (3.6 - 2.0 * tight / 100), 0.4, 1))
            target = np.array([cx, top + size * 0.42, size])
            self.subject_x = cx
        d = target - self.box
        if np.abs(d).max() > 0.03 or getattr(self, "moving", False):   # dead zone avoids drifting
            self.moving = np.abs(d).max() > 0.004
            self.box = self.box + 0.07 * d
        s = float(np.clip(self.box[2], 0.35, 1))
        cx, cy = (float(np.clip(v, s / 2, 1 - s / 2)) for v in self.box[:2])
        M = np.float32([[s, 0, (cx - s / 2) * w], [0, s, (cy - s / 2) * h]])
        return cv2.warpAffine(img, M, (w, h), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)

    # -- desk mode ------------------------------------------------------------
    @staticmethod
    def find_page(img):
        s = 640 / img.shape[1]
        g = cv2.GaussianBlur(cv2.cvtColor(cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA),
                                          cv2.COLOR_BGR2GRAY), (5, 5), 0)
        edges = cv2.dilate(cv2.Canny(g, 40, 120), np.ones((3, 3), np.uint8))
        best, area = None, 0.08 * g.size
        for c in cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]:
            a = cv2.contourArea(c)
            if a > area:
                q = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True)
                if len(q) == 4 and cv2.isContourConvex(q):
                    best, area = q.reshape(4, 2) / s, a
        return None if best is None else order_quad(best.astype(np.float32))

    def desk(self, img, D):
        h, w = img.shape[:2]
        if D["auto"]:
            q = self.find_page(img)
            if q is not None:
                far = self.quad is None or np.abs(q - self.quad).max() > 0.06 * w
                self.quad = q if far else self.quad + 0.15 * (q - self.quad)
        elif len(D["corners"]) == 4:
            self.quad = order_quad(np.float32(D["corners"]) * [w, h])
        if self.quad is None:
            out = img
        else:
            q = self.quad.astype(np.float32)
            pw = max(np.linalg.norm(q[1] - q[0]), np.linalg.norm(q[2] - q[3]), 1)
            ph = max(np.linalg.norm(q[3] - q[0]), np.linalg.norm(q[2] - q[1]), 1)
            s = min(w / pw, h / ph) * 0.97
            pw, ph = pw * s, ph * s
            x, y = (w - pw) / 2, (h - ph) / 2
            dst = np.float32([[x, y], [x + pw, y], [x + pw, y + ph], [x, y + ph]])
            out = cv2.warpPerspective(img, cv2.getPerspectiveTransform(q, dst), (w, h), flags=cv2.INTER_LINEAR)
            keep = np.zeros((h, w), np.uint8)
            cv2.rectangle(keep, (int(x), int(y)), (int(x + pw), int(y + ph)), 255, -1)
            out[keep == 0] = (30, 26, 24)
        if D["glare"]:
            ycc = cv2.cvtColor(out, cv2.COLOR_BGR2YCrCb)
            y = ycc[:, :, 0]
            sm = cv2.dilate(cv2.resize(y, (w // 8, h // 8), interpolation=cv2.INTER_AREA), np.ones((9, 9), np.uint8))
            light = cv2.max(cv2.resize(cv2.GaussianBlur(sm, (0, 0), 12), (w, h)), 60)
            ycc[:, :, 0] = cv2.divide(y, light, scale=238)
            out = cv2.cvtColor(ycc, cv2.COLOR_YCrCb2BGR)
        return out


def order_quad(q):
    """Return corners as top-left, top-right, bottom-right, bottom-left."""
    s, d = q.sum(1), q[:, 0] - q[:, 1]
    return np.float32([q[s.argmin()], q[d.argmax()], q[s.argmax()], q[d.argmin()]])


# -- monitoring aids (drawn on the preview only) ------------------------------
def monitor_assist(img, M):
    if not (M["peaking"] or M["zebra"] or M["histogram"] or M["safe"]):
        return img
    out = img.copy()
    h, w = out.shape[:2]
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    if M["peaking"]:
        out[cv2.convertScaleAbs(cv2.Laplacian(g, cv2.CV_16S, ksize=3)) > 34] = (71, 58, 230)
    if M["zebra"]:
        yy, xx = np.ogrid[:h, :w]
        out[(g > 243) & ((xx + yy) % 16 < 8)] = (20, 20, 20)
    if M["safe"]:
        for k in (0.05, 0.1):
            cv2.rectangle(out, (int(w * k), int(h * k)), (int(w * (1 - k)), int(h * (1 - k))), (200, 200, 200), 1)
        vw = h * 9 // 16
        for x in ((w - vw) // 2, (w + vw) // 2):
            cv2.line(out, (x, 0), (x, h), (71, 58, 230), 2)
    if M["histogram"]:
        W, H = w // 5, h // 7
        x0, y0 = 16, h - H - 16
        out[y0:y0 + H, x0:x0 + W] //= 3
        for c, col in enumerate(((240, 140, 90), (120, 210, 120), (90, 90, 240))):
            hist = cv2.calcHist([img[::4, ::4]], [c], None, [64], [0, 256]).ravel()
            hist = np.minimum(hist / max(np.sort(hist)[-3], 1), 1)
            pts = np.stack([x0 + np.arange(64) * W / 63, y0 + H - 2 - hist * (H - 6)], 1).astype(np.int32)
            cv2.polylines(out, [pts], False, col, 2, cv2.LINE_AA)
    return out
