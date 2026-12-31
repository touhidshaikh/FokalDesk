"""Hardware buttons: any MIDI controller, and Elgato Stream Deck."""
import glob, os, threading, time

from . import plat

# what a button can do: command for Engine.do -> name
ACTIONS = [("scene 1", "Camera"), ("scene 2", "Screen"), ("scene 3", "Picture in picture"), ("scene 4", "Side by side"),
           ("scene 5", "Break"), ("scene two cameras", "Two cameras"), ("mute", "Mute"), ("record", "Record"), ("replay", "Save replay"), ("cut", "Cut camera"),
           ("snapshot", "Snapshot"), ("mark", "Add a chapter mark"), ("zoom", "Zoom to the cursor"), ("terminal", "Terminal mode"), ("angle", "Next phone"),
           ("prompter start", "Start prompter"), ("prompter pause", "Pause prompter")]
KNOBS = [("camera.zoom", "Camera zoom", 1, 8), ("sound.gain", "Microphone gain", -12, 24), ("prompter.speed", "Prompter speed", 5, 120),
         ("look.blur", "Background blur", 5, 100)]


class Midi:
    """Turns a MIDI byte stream into (kind, channel, number, value). Reads devices directly, without extra software."""

    def __init__(self, on_msg):
        self.on_msg, self.open, self.error = on_msg, {}, ""
        self._stop = threading.Event()

    def start(self):
        self._stop.clear()
        threading.Thread(target=self._windows if plat.WINDOWS else self._linux, daemon=True, name="midi").start()

    def stop(self):
        self._stop.set()

    @property
    def count(self):
        return len(self.open)

    def _linux(self):
        while not self._stop.is_set():
            for dev in glob.glob("/dev/snd/midiC*D*"):
                if dev not in self.open:
                    try:
                        self.open[dev] = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
                        self.error = ""
                    except OSError as e:
                        self.error = "%s: %s" % (dev, e.strerror)
                        continue
                    threading.Thread(target=self._read, args=(dev,), daemon=True, name="midi-read").start()
            self._stop.wait(2)

    def _read(self, dev):
        import select
        fd, p = self.open[dev], Parser(self.on_msg)
        try:
            while not self._stop.is_set():
                if select.select([fd], [], [], 0.5)[0]:
                    b = os.read(fd, 256)
                    if not b:
                        break
                    p.feed(b)
        except OSError:
            pass
        os.close(fd)
        self.open.pop(dev, None)

    def _windows(self):
        import ctypes
        from ctypes import wintypes
        mm = ctypes.windll.winmm
        proc = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.UINT, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t)

        def got(_h, msg, _i, a, _b):
            if msg == 0x3C3:     # MIM_DATA
                Parser(self.on_msg).feed(bytes((a & 255, a >> 8 & 255, a >> 16 & 255)))
        cb = proc(got)
        known = 0
        while not self._stop.is_set():
            n = mm.midiInGetNumDevs()
            if n != known:
                self._close_windows(mm)
                for i in range(n):
                    h = wintypes.HANDLE()
                    if mm.midiInOpen(ctypes.byref(h), i, cb, 0, 0x30000) == 0:
                        mm.midiInStart(h)
                        self.open[i] = h
                known = n
            self._stop.wait(2)
        self._close_windows(mm)

    def _close_windows(self, mm):
        for h in self.open.values():
            mm.midiInStop(h)
            mm.midiInClose(h)
        self.open.clear()


class Parser:
    def __init__(self, on_msg):
        self.on_msg, self.status, self.data = on_msg, 0, []

    def feed(self, data):
        for b in data:
            if b >= 0xF8:        # clock and similar may appear anywhere
                continue
            if b & 0x80:
                self.status, self.data = b if b < 0xF0 else 0, []
                continue
            if not self.status:
                continue
            self.data.append(b)
            kind = self.status & 0xF0
            if len(self.data) == (1 if kind in (0xC0, 0xD0) else 2):
                d, self.data = self.data, []
                ch = self.status & 15
                if kind == 0x90 and d[1]:
                    self.on_msg("note", ch, d[0], d[1])
                elif kind == 0xB0:
                    self.on_msg("knob", ch, d[0], d[1])


class MidiMap:
    """Settings hold [[kind, channel, number, what], ...]; what is a command or a settings key for knobs."""

    def __init__(self, engine):
        self.e, self.learn, self.down = engine, None, {}

    def message(self, kind, ch, n, v):
        if self.learn:
            f, self.learn = self.learn, None
            f(kind, ch, n)
            return
        for k, c, m, what in self.e.S["controls"]["midi"]:
            if (k, c, m) != (kind, ch, n):
                continue
            knob = next((x for x in KNOBS if x[0] == what), None)
            if knob:
                self.e.S.set(what, round(knob[2] + (knob[3] - knob[2]) * v / 127, 2 if what == "camera.zoom" else None))
            else:      # buttons sent as controllers count once, when pressed
                was, self.down[k, c, m] = self.down.get((k, c, m), 0), v
                if kind == "note" or v >= 64 > was:
                    self.e.do(*what.split(" ", 1))


class StreamDeck:
    """Draws and reads an Elgato Stream Deck through the `streamdeck` library."""

    def __init__(self, engine, devices=None):
        self.e, self.devices, self.decks, self.error = engine, devices, [], ""
        self._stop = threading.Event()
        self.shown = {}

    def start(self):
        self._stop.clear()
        threading.Thread(target=self._run, daemon=True, name="deck").start()

    def stop(self):
        self._stop.set()

    def _find(self):
        if self.devices is not None:
            return self.devices
        from StreamDeck.DeviceManager import DeviceManager
        return DeviceManager().enumerate()

    def _run(self):
        while not self._stop.is_set():
            if not self.decks:
                try:
                    for d in self._find():
                        d.open()
                        d.reset()
                        d.set_brightness(60)
                        d.set_key_callback(self._key)
                        self.decks.append(d)
                    self.error = "" if self.decks else "No Stream Deck found"
                except Exception as e:
                    self.error = (("Stream Deck needs the hidapi library: " + ("put hidapi.dll next to FokalDesk.exe" if plat.WINDOWS else "sudo apt install libhidapi-libusb0")) if "hidapi" in str(e).lower() or
                                  "probe" in type(e).__name__.lower() else "Stream Deck: %s" % e)
            for d in list(self.decks):
                try:
                    self._draw(d)
                except Exception as e:
                    self.error = "Stream Deck was unplugged" if "write" in str(e).lower() else "Stream Deck: %s" % e
                    self.decks.remove(d)
                    self.shown.clear()
            self._stop.wait(0.25 if self.decks else 3)
        for d in self.decks:
            try:
                d.reset()
                d.close()
            except Exception:
                pass
        self.decks = []
        self.shown.clear()

    def _active(self, cmd):
        e = self.e
        if cmd.startswith("scene "):
            from .compose import SCENES
            n = cmd[6:]
            return (SCENES[int(n) - 1] if n.isdigit() else n.capitalize()) == e.S["scene"]["current"]
        return {"mute": e.S["sound"]["mute"], "record": bool(e.recs), "cut": e.cut, "zoom": e.S["demo"]["zoom"]}.get(cmd, False)

    def _draw(self, d):
        from PIL import Image, ImageDraw
        from StreamDeck.ImageHelpers import PILHelper
        from .compose import font
        names = dict(ACTIONS)
        for i, cmd in enumerate(self.e.S["controls"]["deck"][:d.key_count()]):
            state = (cmd, self._active(cmd))
            if self.shown.get((id(d), i)) == state or cmd not in names:
                continue
            w, h = d.key_image_format()["size"]
            red = state[1] and cmd in ("mute", "record", "cut")
            im = Image.new("RGB", (w, h), "#E63A47" if red else "#ECEEF1" if state[1] else "#1C1F25")
            f, lines = font(max(10, h // 6), "SemiBold"), [""]
            for word in names[cmd].split():
                if lines[-1] and f.getlength(lines[-1] + " " + word) > w * 0.9:
                    lines.append("")
                lines[-1] = (lines[-1] + " " + word).strip()
            ImageDraw.Draw(im).multiline_text((w / 2, h / 2), "\n".join(lines), font=f, anchor="mm", align="center",
                                              fill="#16181D" if state[1] and not red else "white")
            d.set_key_image(i, PILHelper.to_native_format(d, im))
            self.shown[id(d), i] = state

    def _key(self, _d, i, down):
        keys = self.e.S["controls"]["deck"]
        if down and i < len(keys) and keys[i]:
            self.e.do(*keys[i].split(" ", 1))
