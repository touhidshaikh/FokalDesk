"""Mixes several microphones: lines them up in time, evens out drifting clocks and lets whoever speaks lead.

Time is counted in samples at 48 kHz on this computer's clock. Every source writes its sound where it belongs on that
line, and blocks are taken from it a little later, once the slowest source has delivered.
"""
import threading, time, wave

import numpy as np

SR, HOP, RING, MAX_HOLD = 48000, 480, 3 * 48000, 14400


def db(x):
    return 10 * np.log10(float(np.mean(x * x)) + 1e-9) if len(x) else -90.0


class Source:
    def __init__(self):
        self.ring = np.zeros(RING, np.float32)
        self.first = self.pos = None       # valid part of the ring, in samples on the common line
        self.err = self.lat = 0.0
        self.offset = 0                    # found by comparing sounds, see Mixer.compare
        self.gain, self.power = 1.0, 1e-9
        self.last = 0.0

    def push(self, at, x, now):
        """at: where the first sample belongs."""
        at += self.offset
        self.last = time.monotonic()
        if self.pos is None or abs(at - self.pos) > 4800:      # first sound, or a real gap
            self.first = self.pos = int(at)
            self.err = 0.0
        else:
            self.err += 0.03 * (at - self.pos - self.err)
            if abs(self.err) > 48 and len(x) > 100:            # over 1 ms apart: stretch by up to half a percent
                n = int(np.clip(self.err * 0.1, -len(x) // 200, len(x) // 200)) or int(np.sign(self.err))
                x = np.interp(np.linspace(0, len(x) - 1, len(x) + n), np.arange(len(x)), x).astype(np.float32)
                self.err -= n
        self.lat = max(now - self.pos, self.lat - 2)           # how old the sound gets before the next block is here
        self.ring[(self.pos + np.arange(len(x))) % RING] = x
        self.pos += len(x)
        self.first = max(self.first, self.pos - RING)

    def read(self, at, n):
        out = np.zeros(n, np.float32)
        if self.pos is None:
            return out
        a, b = max(at, self.first), min(at + n, self.pos)
        if b > a:
            out[a - at:b - at] = self.ring[np.arange(a, b) % RING]
        return out


class Mixer:
    def __init__(self):
        self.src, self.out, self.volume = {}, None, {}
        self.lock = threading.Lock()
        self.same, self._hits = None, {}
        self.on_block = lambda sid, x: None      # each source by itself, for separate files

    def set(self, wanted):
        """wanted: {id: volume in dB}"""
        with self.lock:
            for k in [k for k in self.src if k not in wanted]:
                del self.src[k]
            for k in wanted:
                self.src.setdefault(k, Source())
            self.volume = {k: 10 ** (v / 20) for k, v in wanted.items()}
        if self.same and not set(self.same) <= set(wanted):
            self.same = None

    def push(self, sid, at_us, x):
        with self.lock:
            s = self.src.get(sid)
            if s is None:
                return
            s.push(at_us * SR / 1e6, x, time.monotonic() * SR)

    def pull(self, auto=True):
        """-> (sound that is ready, its age in ms)"""
        with self.lock:
            return self._pull(auto)

    def _pull(self, auto):
        now, m = time.monotonic() * SR, time.monotonic()
        live = [s for s in list(self.src.values()) if s.pos is not None and m - s.last < 0.4]
        if not live:
            self.out = None
            return np.zeros(0, np.float32), 0.0
        until = now - min(max(s.lat for s in live) + 240, MAX_HOLD)
        if self.out is None or not -SR < until - self.out < SR:
            self.out = int(until) - HOP
        blocks = []
        while self.out + HOP <= until:
            blocks.append(self._mix(self.out, auto))
            self.out += HOP
        return (np.concatenate(blocks) if blocks else np.zeros(0, np.float32)), (now - self.out) * 1000 / SR

    def _mix(self, at, auto):
        items = [(k, s, s.read(at, HOP)) for k, s in list(self.src.items())]
        for k, s, x in items:
            self.on_block(k, x)
            p = float(np.mean(x * x)) * self.volume.get(k, 1) ** 2 + 1e-9
            s.power += (0.35 if p > s.power else 0.03) * (p - s.power)
        total = sum(s.power for _, s, _ in items)
        y = np.zeros(HOP, np.float32)
        for k, s, x in items:
            # gain sharing: the shares always add up to one, so the room noise of many microphones does not pile up
            g = self.volume.get(k, 1) * (s.power / total if auto else 1.0)
            y += x * np.linspace(s.gain, g, HOP, dtype=np.float32)
            s.gain = g
        return y

    def compare(self):
        """Do two microphones hear the same voice? Then line them up exactly and remember the pair for a warning."""
        with self.lock:
            self._compare()

    def _compare(self):
        if self.out is None or len(self.src) < 2:
            self.same = None
            return
        n = SR * 3 // 2
        xs = {}
        for k, s in list(self.src.items()):
            x = s.read(self.out - n, n).reshape(-1, 6).mean(1)      # 8 kHz is enough
            if db(x) > -50:
                xs[k] = x - x.mean()
        if len(xs) < 2:
            return
        ref = max(xs, key=lambda k: float(xs[k] @ xs[k]))
        size = 1 << int(np.ceil(np.log2(2 * n // 6)))
        A = np.fft.rfft(xs[ref], size)
        for k in xs:
            if k == ref:
                continue
            c = np.fft.irfft(A * np.conj(np.fft.rfft(xs[k], size)), size)
            c = np.concatenate([c[-640:], c[:641]]) / np.sqrt(float(xs[ref] @ xs[ref]) * float(xs[k] @ xs[k]) + 1e-9)
            i = int(np.abs(c).argmax())
            pair, lag = tuple(sorted((ref, k))), (i - 640) * 6
            heard, was = self._hits.get(pair, (0, 0))
            if abs(c[i]) > 0.3:
                close = heard and abs(lag - was) < 48
                self._hits[pair] = (min(heard + 1, 4) if close else 1, lag)
                if self._hits[pair][0] >= 2:
                    self.same = pair
                    if abs(lag) >= 24:
                        s = self.src.get(k)
                        if s:
                            s.offset = int(np.clip(s.offset + lag, -5760, 5760))
                            s.pos = None       # start again at the right place
                            self._hits[pair] = (2, 0)
            else:
                self._hits[pair] = (max(heard - 1, 0), was)
                if heard <= 1 and self.same == pair:
                    self.same = None


class Track:
    """One microphone as a WAV file that starts together with the video."""

    def __init__(self, path, t0):
        self.path, self.t0, self.n = path, t0, None
        self.w = wave.open(str(path), "wb")
        self.w.setnchannels(1)
        self.w.setsampwidth(2)
        self.w.setframerate(SR)

    def push(self, x, delay_ms):
        at = max(0, int((time.monotonic() - self.t0) * SR + delay_ms * SR / 1000) - len(x))
        if self.n is None or at - self.n > 9600:        # the start, or the microphone was away for a moment
            self.w.writeframes(bytes(2 * (at - (self.n or 0))))
            self.n = at
        self.w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
        self.n += len(x)

    def close(self):
        self.w.close()


class Router:
    """Decides which microphones are heard, opens the ones on this computer and steps in when one goes silent.

    A source is "phone|<phone id>" or "pc|<name>"; the list for the window adds which microphone of the phone it is.
    """

    def __init__(self, engine):
        self.e, self.mixer = engine, Mixer()
        self.mixer.on_block = self._block
        self.pc, self.route, self.mixing = {}, {}, False
        self.heard, self.since, self.levels = {}, {}, {}
        self.keep, self.standin, self.lat = "", "", 0.0
        self.tracks, self._warned = {}, None

    # -- what there is ----------------------------------------------------------
    def sources(self):
        """[(phone id or "", device, name)] of every microphone that is here."""
        out = []
        for l in list(self.e.links):
            if l.id:
                for m in l.caps.get("mics") or [dict(id="", name="Phone microphone")]:
                    out.append((l.id, m["id"], "%s: %s" % (l.name, m["name"].replace("Phone microphone", "built-in"))))
        return out + [("", i, "PC: " + n) for i, n in self.e.mics]

    @staticmethod
    def key(phone, device):
        return "phone|" + phone if phone else "pc|" + device

    def name(self, key):
        kind, k = key.split("|", 1)
        if kind == "pc":
            return next((n for i, n in self.e.mics if i == k), "the PC microphone")
        return next((l.name for l in self.e.links if l.id == k), None) or \
            self.e.pairs.phones.get(k, {}).get("name") or "the phone"

    def link(self, key):
        return next((l for l in list(self.e.links) if l.id and "phone|" + l.id == key), None)

    def device(self, l):
        """Which of its microphones this phone should use."""
        S = self.e.S["sound"]
        if S["mode"] in ("mix", "auto"):
            m = next((m for m in S["mix"] if l.id and m.get("phone") == l.id), None)
            return m["device"] if m else ""
        return S["mic"]

    def plan(self):
        """{source: volume in dB} as chosen, whether or not it works right now."""
        S, e = self.e.S["sound"], self.e
        if S["mode"] in ("mix", "auto"):
            out = {}
            for m in S["mix"]:
                if m.get("phone") or m.get("device"):
                    out[self.key(m.get("phone", ""), m.get("device", ""))] = -120.0 if m.get("mute") else float(m.get("volume", 0))
            return out
        if S["mode"] == "one" and S["pc_mic"]:
            return {"pc|" + S["pc_mic"]: 0.0}
        ids = [l.id for l in e.links if l.id]
        now = e.active.id if e.active else None
        if S["mode"] == "one":              # stays where it is when the camera angle changes
            if S["phone"]:
                return {"phone|" + S["phone"]: 0.0}
            if self.keep not in ids:
                self.keep = now or ""
            now = self.keep
        return {"phone|" + now: 0.0} if now else {}

    def alive(self, key, now):
        kind, k = key.split("|", 1)
        if kind == "pc":
            m = self.pc.get(k)
            return k in [i for i, _ in self.e.mics] and (m is None or m.alive)
        l = self.link(key)
        if l is None or l.state != "connected":
            return False
        if not l.streaming:
            self.since.pop(key, None)
            return True
        return now - max(self.heard.get(key, 0), self.since.setdefault(key, now) + 1.5) < 1.5

    def refresh(self):
        S, now = self.e.S["sound"], time.monotonic()
        want = self.plan()
        good = {k: v for k, v in want.items() if self.alive(k, now)}
        if not good and want and S["backup"]:
            spare = [k for k in ("phone|" + l.id for l in list(self.e.links) if l.id) if now - self.heard.get(k, -9) < 1.5] \
                if S["backup"] == "phone" else ["pc|" + S["backup"]]
            good = {k: 0.0 for k in spare if k not in want and self.alive(k, now)}
            good = dict(list(good.items())[:1])
            who = next(iter(good), "")
            if who and who != self.standin:
                self.e.log("No sound from %s. Using %s until it is back" % (self.name(next(iter(want))), self.name(who)), "warn")
            self.standin = who or self.standin
        elif self.standin and good:
            self.e.log("%s is back" % self.name(next(iter(good))))
            self.standin = ""
        self.mixing = S["mode"] in ("mix", "auto")
        if self.mixing:
            self.mixer.set(good)
        self.route = good
        for l in list(self.e.links):
            d = self.device(l)
            if l.state == "connected" and getattr(l, "mic_device", None) != d:
                l.mic_device = d
                l.send("mic", device=d)

    # -- sound comes in -----------------------------------------------------------
    def _level(self, key, x):
        self.levels[key] = max(db(x), self.levels.get(key, -90) - 60 * len(x) / SR)

    def phone(self, link, pts, x):
        if not link.id:
            return
        k = "phone|" + link.id
        self.heard[k] = time.monotonic()
        self._level(k, x)
        if k not in self.route or self.e.cut:
            return
        at = link.pts_to_local(pts)
        if self.mixing:
            self.mixer.push(k, at, x)
        else:
            self.lat += 0.05 * ((time.monotonic_ns() // 1000 - at) / 1000 - self.lat)
            self.e._sound(x, self.lat)

    def _pc_sound(self, name, x):
        k = "pc|" + name
        self.heard[k] = time.monotonic()
        self._level(k, x)
        if k not in self.route or self.e.cut:
            return
        if self.mixing:
            self.mixer.push(k, time.monotonic_ns() / 1000 - 30000 - len(x) * 1e6 / SR, x)
        else:
            self.e._sound(x, 30)

    def sync_pc(self, make, needed):
        """Opens PC microphones only while something needs them, like the lens."""
        want = [k[3:] for k in self.route if k.startswith("pc|")] if needed and not self.e.cut else []
        for n, m in list(self.pc.items()):
            if n not in want or not m.alive:
                self.pc.pop(n, None)
                m.close()
        for n in want:
            if n not in self.pc:
                try:
                    self.pc[n] = make(n, lambda x, n=n: self._pc_sound(n, x))
                except Exception as e:
                    self.e.log("PC microphone: %s" % e, "error")
                    self._forget(n)

    def _forget(self, name):
        """It cannot be opened, so it is not tried again every second."""
        S = self.e.S
        if S["sound"]["pc_mic"] == name:
            S.set("sound.pc_mic", "")
        if S["sound"]["backup"] == name:
            S.set("sound.backup", "phone")
        S.set("sound.mix", [m for m in S["sound"]["mix"] if m.get("phone") or m.get("device") != name])

    def close_pc(self):
        old, self.pc = self.pc, {}
        for m in old.values():
            m.close()

    # -- one file per microphone ----------------------------------------------------
    def start_tracks(self, name, t0):
        """name(tag, ext) -> path"""
        if self.mixing and len(self.plan()) > 1:
            out = {}
            for i, k in enumerate(self.plan()):
                safe = "".join(c for c in self.name(k) if c.isalnum() or c in " -_")[:40].strip()
                out[k] = Track(name(" mic %d %s" % (i + 1, safe), "wav"), t0)
            self.tracks = out
        return list(self.tracks.values())

    def stop_tracks(self):
        with self.mixer.lock:
            old, self.tracks = self.tracks, {}
        for t in old.values():
            t.close()

    def _block(self, key, x):
        t = self.tracks.get(key)
        if t:
            S = self.e.S["sound"]
            t.push(x * 0 if S["mute"] or self.mixer.volume.get(key, 0) < 1e-5 else x, self.e.sound_delay)

    # -- the clockwork ----------------------------------------------------------------
    def run(self, stop):
        looked = compared = 0.0
        while not stop.is_set():
            now = time.monotonic()
            try:
                if now - looked > 0.25:
                    looked = now
                    self.refresh()
                if self.mixing and not self.e.cut:
                    y, age = self.mixer.pull(self.e.S["sound"]["mode"] == "auto")
                    if len(y):
                        self.e._sound(y, age)
                    if now - compared > 1:
                        compared = now
                        self.mixer.compare()
                        same = self.mixer.same if self.e.S["sound"]["mode"] == "mix" else None
                        if same and same != self._warned:
                            self.e.log("%s and %s hear the same voice, which can sound hollow. Auto mix avoids it" %
                                       tuple(self.name(k) for k in same), "warn")
                        self._warned = same or self._warned
            except Exception as e:
                self.e.log("microphones: %s: %s" % (type(e).__name__, e), "error")
                time.sleep(0.5)
            stop.wait(0.01 if self.mixing else 0.1)
