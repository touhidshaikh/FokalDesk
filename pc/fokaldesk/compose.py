"""Scenes and overlays. Text is drawn once with Pillow and cached."""
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .look import ASSETS, cover, fit_box as fit, hex_bgr

SCENES = ["Camera", "Screen", "Picture in picture", "Side by side", "Break", "Two cameras"]
_fonts = {}


def font(px, w="Regular"):
    k = (int(px), w)
    if k not in _fonts:
        _fonts[k] = ImageFont.truetype(str(ASSETS / ("Inter-%s.ttf" % w)), k[0])
    return _fonts[k]


def font_for(text, px, w="Regular"):
    """Inter has no Devanagari letters, so text with them uses another typeface."""
    if any("\u0900" <= c <= "\u097f" for c in text):
        k = (int(px), "hi" + w)
        if k not in _fonts:
            _fonts[k] = ImageFont.truetype(str(ASSETS / ("NotoHindi-%s.ttf" % ("Bold" if w != "Regular" else "Regular"))), k[0])
        return _fonts[k]
    return font(px, w)


def premul(im):
    a = np.asarray(im.convert("RGBA"))
    al = a[:, :, 3:4].astype(np.float32) / 255
    return (a[:, :, 2::-1] * al).astype(np.uint8), cv2.merge([(255 - a[:, :, 3])] * 3)


def stamp(dst, spr, x, y):
    col, inv = spr
    h, w = dst.shape[:2]
    x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + col.shape[1], w), min(y + col.shape[0], h)
    if x1 <= x0 or y1 <= y0:
        return
    s = np.s_[y0 - y:y1 - y, x0 - x:x1 - x]
    r = dst[y0:y1, x0:x1]
    cv2.add(cv2.multiply(r, inv[s], scale=1 / 255), col[s], dst=r)


class Composer:
    def __init__(self):
        self.cache = {}
        self.last, self.scene, self.t0 = None, None, 0
        self.timer_start = None
        self.caption, self.caption_until = "", 0
        self.screen_note = ""
        self.rects = {}            # where the screen and camera are, as fractions, for the editor
        self.plugin = lambda *a: None

    def sprite(self, name, key, make):
        c = self.cache.get(name)
        if c is None or c[0] != key:
            c = self.cache[name] = (key, make())
        return c[1]

    # -- scenes ---------------------------------------------------------------
    def compose(self, cam, screen, S, W, H, cams=None):
        """cams: both phones for the Two cameras scene, in order."""
        bg = hex_bgr(S["bg"])
        name = S["current"]
        self.rects = {}
        raw, rawscreen = cam, screen
        cam = cam if cam is not None else self.card("Waiting for the camera", W, H)
        if name in ("Screen", "Picture in picture", "Side by side") and screen is None:
            screen = self.card(self.screen_note or "Waiting for the screen", W, H)
        if name not in SCENES:
            out = self.plugin(name, raw, rawscreen, W, H)
            if out is None:
                out = self.card("This scene is not available", W, H).copy()
        elif name == "Screen":
            out = fit(screen, W, H, bg)
            self.rects["screen"] = [0, 0, 1, 1]
        elif name == "Picture in picture":
            out = fit(screen, W, H, bg)
            self.rects["screen"] = [0, 0, 1, 1]
            self.pip(out, cam, S)
        elif name == "Side by side":
            out = np.full((H, W, 3), bg, np.uint8)
            g = W // 64
            cw = int((W - 3 * g) * (1 - S["split"] / 100) * 0.7 + W * 0.08)
            sw = W - 3 * g - cw
            sh = min(H - 2 * g, sw * screen.shape[0] // screen.shape[1])
            y = (H - sh) // 2
            out[y:y + sh, g:g + sw] = cv2.resize(screen, (sw, sh), interpolation=cv2.INTER_AREA)
            out[y:y + sh, 2 * g + sw:2 * g + sw + cw] = cover(cam, cw, sh)
            at = lambda *r: [round(v / n, 4) for v, n in zip(r, (W, H, W, H))]
            self.rects = dict(screen=at(g, y, g + sw, y + sh), camera=at(2 * g + sw, y, 2 * g + sw + cw, y + sh))
        elif name == "Two cameras":
            a, b = [c if c is not None else self.card("Connect a second phone" if i else "Waiting for the camera", W, H)
                    for i, c in enumerate(cams or (raw, None))]
            if S["two"] == "corner":
                out = self.camera(a, S, W, H)
                self.pip(out, b, S)
                self.rects = {}
            else:
                out = np.full((H, W, 3), bg, np.uint8)
                g = W // 240
                out[:, :W // 2 - g] = cover(a, W // 2 - g, H)
                out[:, W // 2 + g:] = cover(b, W - W // 2 - g, H)
        elif name == "Break":
            out = self.card("Back in a moment", W, H).copy()
        else:
            out = self.camera(cam, S, W, H)
        now = time.time()
        if name != self.scene:
            self.scene, self.t0, self.prev = name, now, self.last
        k = (now - self.t0) * 1000 / S["transition"] if S["transition"] else 1
        if k < 1 and self.prev is not None and self.prev.shape == out.shape:
            out = cv2.addWeighted(out, k, self.prev, 1 - k, 0)
        self.last = out
        return out

    @staticmethod
    def camera(cam, S, W, H):
        """One camera over the whole picture."""
        if cam.shape[:2] == (H, W):
            return cam.copy()
        if S["cam_fit"] == "fit" or cam.shape[0] > cam.shape[1]:
            return fit(cam, W, H, hex_bgr(S["bg"]))
        return cover(cam, W, H).copy()

    def pip(self, out, cam, S):
        H, W = out.shape[:2]
        w = int(W * S["pip_size"] / 100)
        shape = S["pip_shape"]
        h = w if shape == "circle" else w * 9 // 16
        if shape == "circle":
            w = h = int(w * 0.8)
        elif S["pip_crop"]:
            w = int(h * 1.12)
        m = W // 48
        x = m if "left" in S["pip_pos"] else W - w - m
        y = m if "top" in S["pip_pos"] else H - h - m

        def mask():
            k = 4
            im = Image.new("L", (w * k, h * k))
            r = {"circle": w * k // 2, "rounded": w * k // 14}.get(shape, 0)
            ImageDraw.Draw(im).rounded_rectangle((0, 0, w * k - 1, h * k - 1), r, fill=255)
            a = np.asarray(im.resize((w, h), Image.LANCZOS)).astype(np.float32) / 255
            return a, 1 - a
        a, ia = self.sprite("pip", (w, h, shape), mask)
        self.rects["camera"] = [round(v / n, 4) for v, n in zip((x, y, x + w, y + h), (W, H, W, H))]
        r = out[y:y + h, x:x + w]
        r[:] = cv2.blendLinear(cover(cam, w, h), r.copy(), a, ia)

    def vertical(self, cam, screen, S, subject_x, W=1080, H=1920, cams=None):
        """A real 9:16 layout, not a crop of the wide one."""
        cam = cam if cam is not None else self.card("Waiting for the camera", 1920, 1080)
        if S["current"] == "Break":
            return self.card("Back in a moment", W, H).copy()
        if S["current"] == "Two cameras" and cams and cams[1] is not None:
            out = np.full((H, W, 3), hex_bgr(S["bg"]), np.uint8)
            out[:H // 2 - 4] = cover(cams[0] if cams[0] is not None else cam, W, H // 2 - 4)
            out[H // 2 + 4:] = cover(cams[1], W, H // 2 - 4)
            return out
        if S["current"] in ("Camera", "Two cameras") or screen is None:
            h, w = cam.shape[:2]
            cw = min(w, h * W // H)
            x = int(np.clip(subject_x * w - cw / 2, 0, w - cw))
            return cv2.resize(cam[:, x:x + cw], (W, H), interpolation=cv2.INTER_AREA if h > H else cv2.INTER_LINEAR)
        out = np.full((H, W, 3), hex_bgr(S["bg"]), np.uint8)
        sh = min(W * screen.shape[0] // screen.shape[1], H * 6 // 10)
        out[:sh] = fit(screen, W, sh, hex_bgr(S["bg"]))
        if S["current"] == "Screen":
            return np.roll(out, (H - sh) // 2, 0)
        out[sh:] = cover(cam, W, H - sh)
        return out

    def card(self, text, W, H):
        def make():
            im = Image.new("RGB", (W, H), (22, 24, 29))
            m = min(W, H) // 5
            mark = Image.open(ASSETS / "mark-light.png").resize((m, m), Image.LANCZOS)
            im.paste(mark, ((W - m) // 2, H // 2 - m), mark)
            f = font(min(W, H) // 26, "SemiBold")
            ImageDraw.Draw(im).text((W // 2, H // 2 + m // 3), text, font=f, fill=(200, 205, 212), anchor="mt")
            return np.asarray(im)[:, :, ::-1].copy()
        return self.sprite("card" + text, (W, H), make)

    # -- overlays -------------------------------------------------------------
    def overlays(self, out, O, keys=""):
        H, W = out.shape[:2]
        u = min(W, H * 16 // 9) / 1920
        if W < H:
            u = W / 1300
        m = int(64 * u)
        tag = "v" if W < H else "h"
        if O["logo_on"] and O["logo"]:
            def make():
                try:
                    im = Image.open(O["logo"]).convert("RGBA")
                except OSError:
                    return None
                im.thumbnail((int(300 * u), int(130 * u)), Image.LANCZOS)
                return premul(im)
            sp = self.sprite("logo" + tag, (O["logo"], W, H), make)
            if sp:
                h, w = sp[0].shape[:2]
                stamp(out, sp, m if "left" in O["logo_pos"] else W - w - m, m if "top" in O["logo_pos"] else H - h - m)
        if O["name_on"] and O["name"]:
            def make():
                f1, f2 = font_for(O["name"], 44 * u, "Bold"), font_for(O["title"], 28 * u)
                tw = max(f1.getlength(O["name"]), f2.getlength(O["title"]) if O["title"] else 0)
                h = int((122 if O["title"] else 82) * u)
                im = Image.new("RGBA", (int(tw + 74 * u), h))
                d = ImageDraw.Draw(im)
                d.rectangle((0, 0, im.width, h), fill=(22, 24, 29, 226))
                d.rectangle((0, 0, int(8 * u), h), fill=O["accent"])
                d.text((36 * u, 18 * u), O["name"], font=f1, fill="white")
                if O["title"]:
                    d.text((36 * u, 74 * u), O["title"], font=f2, fill=(190, 196, 204))
                return premul(im)
            sp = self.sprite("name" + tag, (O["name"], O["title"], O["accent"], W, H), make)
            stamp(out, sp, m, H - sp[0].shape[0] - m)
        if O["timer_on"]:
            if self.timer_start is None:
                self.timer_start = time.time()
            t = time.time() - self.timer_start
            late = False
            if O["timer_mode"] == "down":
                t = O["timer_min"] * 60 - t
                late, t = t < 0, abs(t)
            s = ("-" if late else "") + "%02d:%02d" % (t // 60, t % 60)
            sp = self.sprite("timer" + tag, (s, late, W, H), lambda: self.pill(s, 34 * u, (230, 58, 71) if late else (22, 24, 29), "SemiBold"))
            stamp(out, sp, W - sp[0].shape[1] - m, m)
        else:
            self.timer_start = None
        if keys:
            sp = self.sprite("keys" + tag, (keys, W, H), lambda: self.pill(keys, 40 * u, (22, 24, 29), "SemiBold"))
            stamp(out, sp, (W - sp[0].shape[1]) // 2, H - sp[0].shape[0] - int(m * (2.6 if O["captions"] else 1)))
        if O["captions"] and self.caption and time.time() < self.caption_until:
            def make():
                f = font_for(self.caption, 40 * u, "SemiBold")
                words, lines = self.caption.split(), [""]
                for w in words:
                    if f.getlength(lines[-1] + " " + w) > W * 0.7:
                        lines.append("")
                    lines[-1] = (lines[-1] + " " + w).strip()
                return self.pill("\n".join(lines[-2:]), 40 * u, (12, 13, 16), "SemiBold", 200)
            sp = self.sprite("cap" + tag, (self.caption, W, H), make)
            stamp(out, sp, (W - sp[0].shape[1]) // 2, H - sp[0].shape[0] - m // 2)
        return out

    @staticmethod
    def pill(text, px, bg, weight, alpha=226):
        f = font_for(text, px, weight)
        d = ImageDraw.Draw(Image.new("L", (1, 1)))
        x0, y0, x1, y1 = d.multiline_textbbox((0, 0), text, font=f, align="center", spacing=px * .3)
        px = int(px)
        im = Image.new("RGBA", (int(x1 - x0 + px * 1.3), int(y1 - y0 + px * 0.9)))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle((0, 0, im.width - 1, im.height - 1), px * .3, fill=tuple(bg) + (alpha,))
        d.multiline_text((px * .65 - x0, px * .45 - y0), text, font=f, fill="white", align="center", spacing=px * .3)
        return premul(im)
