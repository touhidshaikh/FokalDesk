"""Voice chain: denoise, EQ, compressor, limiter, metering and lip-sync delay."""
import numpy as np
from scipy.signal import sosfilt

SR, HOP = 48000, 480
PRESETS = {
    "Raw": dict(denoise=False, highpass=False, low=0, presence=0, air=0, compressor=False, gain=0),
    "Clean voice": dict(denoise=True, gate=60, highpass=True, low=0, presence=2, air=0, compressor=True,
                        threshold=-20, ratio=3, gain=0),
    "Podcast voice": dict(denoise=True, gate=70, highpass=True, low=3, presence=3, air=2, compressor=True,
                          threshold=-26, ratio=4, gain=3),
    "Noisy room": dict(denoise=True, gate=90, highpass=True, low=-3, presence=4, air=0, compressor=True,
                       threshold=-22, ratio=3, gain=2),
}


def biquad(kind, f, gain_db=0, q=0.707):
    a, w = 10 ** (gain_db / 40), 2 * np.pi * f / SR
    c, s = np.cos(w), np.sin(w)
    al = s / (2 * q)
    if kind == "hp":
        b, d = [(1 + c) / 2, -(1 + c), (1 + c) / 2], [1 + al, -2 * c, 1 - al]
    elif kind == "peak":
        b, d = [1 + al * a, -2 * c, 1 - al * a], [1 + al / a, -2 * c, 1 - al / a]
    else:
        r, k = 2 * np.sqrt(a) * al, 1 if kind == "low" else -1
        b = [a * ((a + 1) - k * (a - 1) * c + r), k * 2 * a * ((a - 1) - k * (a + 1) * c),
             a * ((a + 1) - k * (a - 1) * c - r)]
        d = [(a + 1) + k * (a - 1) * c + r, -k * 2 * ((a - 1) + k * (a + 1) * c), (a + 1) + k * (a - 1) * c - r]
    return np.array(b + d) / d[0]


class Denoiser:
    """Decision-directed Wiener filter with a tracked noise floor. Adds 10 ms."""

    def __init__(self):
        n = 2 * HOP
        self.win = np.sqrt(np.hanning(n + 1)[:-1]).astype(np.float32)
        self.prev, self.tail = np.zeros(HOP, np.float32), np.zeros(HOP, np.float32)
        self.noise = self.snr = None
        self.smooth = None
        self.hist, self.count = [], 0

    def process(self, x, amount):
        spec = np.fft.rfft(np.concatenate([self.prev, x]) * self.win)
        self.prev = x
        p = np.abs(spec) ** 2 + 1e-12
        self.smooth = p if self.smooth is None else 0.8 * self.smooth + 0.2 * p
        # minimum statistics over about 1.2 s, in 8 sub-windows
        if self.count % 15 == 0:
            self.hist = self.hist[-7:] + [self.smooth.copy()]
        else:
            self.hist[-1] = np.minimum(self.hist[-1], self.smooth)
        self.count += 1
        self.noise = np.min(self.hist, 0) * 1.7
        post = p / self.noise
        prior = np.maximum(post - 1, 0) if self.snr is None else 0.96 * self.snr + 0.04 * np.maximum(post - 1, 0)
        g = np.maximum(prior / (1 + prior), 10 ** (-(6 + amount * 0.24) / 20))
        self.snr = g * g * post
        g[1:-1] = (g[:-2] + 2 * g[1:-1] + g[2:]) / 4
        y = np.fft.irfft(spec * g) * self.win
        out = y[:HOP] + self.tail
        self.tail = y[HOP:].astype(np.float32)
        return out.astype(np.float32)


class VoiceChain:
    def __init__(self):
        self.dn = Denoiser()
        self.buf = np.zeros(0, np.float32)
        self.eq_key = self.sos = self.zi = None
        self.env, self.gain = -60.0, 1.0
        self.held, self.lim = np.zeros(HOP, np.float32), 1.0
        self.line = np.zeros(0, np.float32)
        self.peak_db = self.rms_db = self.reduction_db = -60.0
        self.clipped = 0

    def process(self, x, S, delay_ms=0.0):
        """Accepts any block size; returns whatever whole 10 ms blocks are ready."""
        if len(x) and np.abs(x).max() > 0.985:
            self.clipped = 50
        self.buf = np.concatenate([self.buf, x])
        out = []
        while len(self.buf) >= HOP:
            b, self.buf = self.buf[:HOP], self.buf[HOP:]
            out.append(self._block(b, S))
        y = np.concatenate(out) if out else np.zeros(0, np.float32)
        want = int(np.clip(delay_ms, 0, 1000) * SR / 1000)
        self.line = np.concatenate([self.line, y])
        have = len(self.line) - len(y)
        if abs(have - want) > SR // 100:   # re-time only for changes over 10 ms
            self.line = (np.concatenate([np.zeros(want - have, np.float32), self.line]) if want > have
                         else self.line[have - want:])
            have = want
        y, self.line = self.line[:len(y)], self.line[len(y):]
        return y

    def _block(self, x, S):
        if S["denoise"]:
            x = self.dn.process(x, S["gate"])
        key = (S["highpass"], S["low"], S["presence"], S["air"])
        if key != self.eq_key:
            self.eq_key = key
            s = [biquad("hp", 80)] if S["highpass"] else []
            for kind, f, g, q in (("low", 180, S["low"], .707), ("peak", 3200, S["presence"], 0.9),
                                  ("high", 9500, S["air"], .707)):
                if g:
                    s.append(biquad(kind, f, g, q))
            self.sos = np.array(s) if s else None
            self.zi = np.zeros((len(s), 2))
        if self.sos is not None:
            x, self.zi = sosfilt(self.sos, x, zi=self.zi)
        target = 10 ** (S["gain"] / 20)
        self.reduction_db = 0.0
        if S["compressor"]:
            db = 10 * np.log10(np.mean(x * x) + 1e-9)
            self.env += (0.6 if db > self.env else 0.08) * (db - self.env)
            over = max(0.0, self.env - S["threshold"])
            self.reduction_db = over * (1 - 1 / S["ratio"])
            makeup = -S["threshold"] * (1 - 1 / S["ratio"]) * 0.45
            target *= 10 ** ((makeup - self.reduction_db) / 20)
        x = x * np.linspace(self.gain, target, HOP)
        self.gain = target
        if S["limiter"]:   # one block of look-ahead
            top = 0.89
            need = min(1.0, top / (np.abs(x).max() + 1e-9))
            now = min(1.0, top / (np.abs(self.held).max() + 1e-9))
            nxt = min(need, now, self.lim + 0.05)
            out = self.held * np.linspace(min(self.lim, now), nxt, HOP)
            self.held, self.lim = x.astype(np.float32), nxt
            x = np.clip(out, -top, top)
        else:
            x = np.clip(x, -1, 1)
        if S["mute"]:
            x = np.zeros(HOP)
        pk, rms = np.abs(x).max(), np.sqrt(np.mean(x * x))
        self.peak_db = max(20 * np.log10(pk + 1e-6), self.peak_db - 0.6)
        self.rms_db += 0.2 * (20 * np.log10(rms + 1e-6) - self.rms_db)
        self.clipped = max(0, self.clipped - 1)
        return x.astype(np.float32)
