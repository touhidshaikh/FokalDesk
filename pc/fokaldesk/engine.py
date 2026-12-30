"""Ties phones, picture, sound, scenes and outputs together."""
import os, socket, threading, time
from datetime import datetime

import cv2
import numpy as np

from . import autoscene, outputs, plat, settings as conf
from .controllers import Midi, MidiMap, StreamDeck
from .gaze import EyeContact
from .live import NAMES, Keys as StreamKeys, Live, address
from .notes import Notes
from .plugins import Plugins
from .captions import Captions
from .compose import SCENES, Composer
from .device import PhoneLink, now_us
from .look import Look
from .recorder import Recorder, Replay
from .redact import CameraRedactor, Redactor
from .screen import Keys, Screen
from .settings import Pairs, Settings, media_dir, remote_value, stream_size
from .sound import VoiceChain


class Engine:
    def __init__(self, settings=None, pairs=None):
        self.S = settings or Settings()
        self.pairs = pairs or Pairs()
        self.links, self.active = [], None
        self.look, self.composer, self.voice = Look(), Composer(), VoiceChain()
        self.screen, self.keys = Screen(), Keys()
        self.redactor, self.cam_redactor = Redactor(), CameraRedactor()
        self.screen.redactor = self.redactor
        self.screen.token = self.S["scene"]["screen_token"]
        self.screen.log = lambda m: self.log(m)
        self.screen.on_token = lambda t: self.S.set("scene.screen_token", t)
        self.captions = Captions(self._caption, self._words)
        self.eyes, self.auto = EyeContact(), autoscene.AutoScene()
        self.plugins = Plugins(lambda p: self._plugin_failed(p))
        self.composer.plugin = lambda name, cam, scr, w, h: self.plugins.draw(name, cam, scr, w, h, self.info())
        self.live, self.stream_keys, self.obs, self.notes = None, StreamKeys(), None, None
        self.heard_db, self.muted_talk = -90.0, 0.0
        self.midimap = MidiMap(self)
        self.midi, self.deck = Midi(self.midimap.message), StreamDeck(self)
        self.on_log = lambda level, msg: None
        self.on_event = lambda kind, data=None: None      # GUI hook; called from any thread
        self.confirm = lambda code, name: False            # set by the GUI or CLI
        self.preview_on = True
        self.no_auto, self._auto_after = False, 0.0
        self.cut = False
        self.cam_out = self.clean_out = self.pw_out = self.mic = None
        self.camera_users, self.mic_users = set(), set()
        self.recs, self.replay = [], None
        self.mics, self.pc_mic, self._mic_note = [], None, ""
        self.program = self.camera = None
        self.program_no = 0
        self.render_ms = 0.0
        self.audio_lat = 0.0
        self._raw = None
        self._stop = threading.Event()
        self._users_seen = 0.0
        self._busy = threading.Lock()
        conf.folder[0] = self.S["general"]["folder"]
        self.plugins.scan(self.S["plugins"]["on"])
        if self.S["scene"]["current"] not in self.scenes():
            self.S["scene"]["current"] = "Camera"
        self.S.listeners.append(self._changed)

    # -- lifecycle ------------------------------------------------------------
    def start(self):
        self._apply_static()
        self._controls()
        for f, n in ((self._render, "render"), (self._watch, "watch")):
            threading.Thread(target=f, daemon=True, name=n).start()
        threading.Thread(target=self.open_outputs, daemon=True).start()

    def stop(self):
        if self.recs:
            self.record(False)
        self.go_live(False)
        self.midi.stop()
        self.deck.stop()
        self._stop.set()
        time.sleep(0.1)
        for l in list(self.links):
            l.close()
        self.screen.stop()
        if self.replay:
            self.replay.close()
        for o in (self.pc_mic, self.cam_out, self.clean_out, self.pw_out, self.obs, self.mic):
            if o:
                try:
                    o.close()
                except OSError:
                    pass
        self.S.save()

    def log(self, msg, level="info"):
        self.on_log(level, msg)

    def open_outputs(self):
        with self._busy:
            O = self.S["output"]
            for attr, label, want in (("cam_out", outputs.LABEL, True), ("clean_out", outputs.CLEAN_LABEL, O["clean"])):
                old = getattr(self, attr)
                setattr(self, attr, None)
                if old:
                    old.close()
                if not want:
                    continue
                dev = outputs.find_device(label)
                if dev:
                    try:
                        setattr(self, attr, outputs.V4L2Out(dev, O["width"], O["height"]))
                        self.log("%s is ready on %s" % (label, dev))
                    except OSError as e:
                        self.log("%s could not be opened: %s" % (dev, e), "error")
                else:
                    self.log("%s is not installed. Open Settings, Setup check to fix this." % label, "warn")
            old, self.pw_out = self.pw_out, None
            if old:
                old.close()
            if O["pipewire"]:
                try:
                    self.pw_out = outputs.PipeWireOut(O["width"], O["height"], O["fps"])
                    self.log("PipeWire camera is ready")
                except OSError as e:
                    self.log("PipeWire camera: %s" % e, "error")
            old, self.obs = self.obs, None
            if old:
                old.close()
            if O["obs"] and not plat.WINDOWS:
                try:
                    from .obs_feed import ObsOut
                    self.obs = ObsOut(O["width"], O["height"])
                    self.log("OBS source is ready")
                except OSError as e:
                    self.log("OBS source: %s" % e, "error")
            if not self.mic:
                try:
                    self.mic = outputs.MicOut()
                    self.log("FokalDesk Microphone is ready" if not plat.WINDOWS else
                             "The microphone is ready. In your app, choose %s" % self.mic.label)
                except Exception as e:
                    self.log("Microphone: %s" % e, "warn" if plat.WINDOWS else "error")
        self.on_event("outputs")

    # -- phones ---------------------------------------------------------------
    def connect(self, addr, auto=False):
        """auto: found by itself, so it may only be a phone that is already paired."""
        for l in self.links:
            if l.addr == tuple(addr):
                self.active = l
                return l
        l = PhoneLink(tuple(addr), self.pairs, socket.gethostname(), self._link_event,
                      (lambda c, n: False) if auto else lambda c, n: self.confirm(c, n))
        l.auto = auto
        self.no_auto = False
        l.on_audio = self._audio
        self.links.append(l)
        if self.active is None:
            self.active = l
        return l

    def reconnect(self, found, adb=()):
        """Connects to a paired phone that has appeared. found: Discovery.found, adb: serial numbers."""
        if self.links or self.no_auto or time.time() < self._auto_after or not self.S["general"]["reconnect"]:
            return
        for p in self.pairs.phones.values():
            a = list(p.get("addr") or ())
            to = ("adb", a[1]) if a[:1] == ["adb"] and a[1] in adb else None
            to = to or next((("tcp", h, port) for n, h, port in list(found.values()) if n == p["name"] or a[1:2] == [h]), None)
            if to:
                self._auto_after = time.time() + 20
                self.connect(to, True)
                return

    def disconnect(self, l):
        self.no_auto = True         # until the next connection made by hand
        l.close()
        if l in self.links:
            self.links.remove(l)
        if self.active is l:
            self.active = self.links[0] if self.links else None
        self.on_event("links")

    def _link_event(self, l, kind, data):
        if kind == "connected":
            self.log("Connected to %s" % l.name)
            l.sticky.clear()
            self._push_settings(l)
            l.sticky["camera"] = dict(self.S["camera"])
            l.send("camera", **self.S["camera"])
            l.send("mic", device=self.S["sound"]["mic"])
            l.send("prompter", **self.S["prompter"])
            self._push_state()
        elif kind == "failed":
            self.log(data, "info" if l.auto else "error")
            if l in self.links:
                self.links.remove(l)
            if self.active is l:
                self.active = self.links[0] if self.links else None
        elif kind == "reconnecting":
            self.log("Lost %s, reconnecting" % (l.name or "the phone"), "warn")
        elif kind == "msg":
            t = data.get("t")
            if t == "cmd":
                if str(data.get("do")).split(" ")[0] == "live":     # going public needs a hand on the PC
                    self.log("The phone cannot start a live stream", "warn")
                else:
                    self.do(str(data.get("do")), data.get("arg"))
            elif t == "set":
                key, v = str(data.get("key")), data.get("value")
                if key == "sound.pc_mic":   # only a microphone that is really here
                    v = v if v == "" or v in [i for i, _ in self.mics] else None
                else:
                    v = remote_value(key, v)
                if v is None:
                    self.log("Ignored a setting the phone sent: %s" % key[:40], "warn")
                else:
                    self.S.set(key, v)
            elif t == "sync":
                self._push_settings(l)
                l.send("camera", **self.S["camera"])
            elif t == "error":
                self.log("Phone: %s" % data.get("msg"), "error")
            elif t == "saved":
                self.log("Saved on the phone: %s" % data.get("name"))
        self.on_event("link", (l, kind, data))

    def _push_settings(self, l):
        S = self.S
        l.send("settings", stream=S["stream"], sound=dict({k: S["sound"][k] for k in ("gain", "mic", "pc_mic")},
                                                       pc_mics=[dict(id=i, name=n[:60]) for i, n in self.mics[:20]]),
               prompter={"show": S["prompter"]["show"]},
               record={k: S["record"][k] for k in ("phone_res", "vertical")}, scene={"cam_fit": S["scene"]["cam_fit"]})

    def _push_state(self):
        for l in self.links:
            l.send("state", scene=self.S["scene"]["current"], scenes=self.scenes(), mute=self.S["sound"]["mute"],
                   rec=bool(self.recs), live=bool(self.camera_users), cut=self.cut)

    def video_request(self):
        s = self.S["stream"]
        w, h = stream_size(s["height"], s["aspect"])
        return dict(width=w, height=h, fps=s["fps"], codec=s["codec"], bitrate=s["bitrate"])

    # -- settings -------------------------------------------------------------
    def _apply_static(self):
        D, sc = self.S["demo"], self.S["scene"]
        self.redactor.configure(D)
        self.cam_redactor.style = D["style"]
        self.screen.zoom_on, self.screen.level, self.screen.clicks = D["zoom"], D["zoom_level"] / 100, D["click"]
        self.screen.monitor, self.screen.fps = sc["monitor"], self.S["output"]["fps"]
        self.keys.mode = D["keys"]
        if D["keys"] != "off":
            self.keys.start()

    def _changed(self, key, v):
        sec = key.split(".")[0]
        if sec in ("demo", "scene", "output"):
            self._apply_static()
        if key == "stream.height":
            self.S.set("stream.bitrate", {720: 6, 1080: 12, 1440: 20, 2160: 40}.get(v, 12))
        if sec == "stream" or key in ("sound.gain", "sound.mic", "sound.pc_mic", "prompter.show", "record.phone_res", "record.vertical", "scene.cam_fit"):
            for l in self.links:
                self._push_settings(l)
        if sec == "camera":
            for l in self.links:
                l.send("camera", **self.S["camera"])
        elif key == "sound.mic":
            for l in self.links:
                l.send("mic", device=v)
        elif key == "prompter.show":
            for l in self.links if v == "pc" else ():
                l.send("prompt", do="hide")
        elif sec == "prompter":
            for l in self.links:
                l.send("prompter", **self.S["prompter"])
        elif sec == "output" and key != "output.ondemand":
            threading.Thread(target=self.open_outputs, daemon=True).start()
        elif key == "overlay.captions":
            self.captions.start() if v else self.captions.stop()
        elif key in ("record.replay", "record.replay_s"):
            self._replay_sync()
        elif key in ("controls.midi_on", "controls.deck_on"):
            self._controls()
        elif key == "general.folder":
            conf.folder[0] = v
        elif key == "auto.on":
            self.auto.reset()
        elif key == "plugins.on":
            self.plugins.scan(v)
            if self.S["scene"]["current"] not in self.scenes():
                self.S.set("scene.current", "Camera")
            self._push_state()
        if key == "scene.current":
            self.screen.retry()
        if key in ("scene.current", "sound.mute"):
            self._push_state()
        self.on_event("setting", (key, v))

    def _replay_sync(self):
        old, self.replay = self.replay, None
        if old:
            threading.Thread(target=old.close, daemon=True).start()
        if self.S["record"]["replay"]:
            O = self.S["output"]
            self.replay = Replay(O["width"], O["height"], O["fps"], self.S["record"]["replay_s"])

    # -- commands (GUI, hotkeys, `fokaldesk ctl`, phone remote) ---------------
    def do(self, cmd, arg=None):
        S = self.S
        if cmd == "scene":
            have = self.scenes()
            names = {n.lower(): n for n in have}
            a = str(arg).lower()
            n = have[int(a) - 1] if a.isdigit() and 1 <= int(a) <= len(have) else names.get(a)
            if not n:
                return "unknown scene"
            self.auto.manual(time.monotonic())
            S.set("scene.current", n)
        elif cmd.startswith("scene") and cmd[5:].isdigit():
            return self.do("scene", cmd[5:])
        elif cmd == "mute":
            S.set("sound.mute", not S["sound"]["mute"] if arg is None else str(arg).lower() in ("1", "on", "true"))
        elif cmd == "record":
            self.record(not self.recs if arg is None else str(arg).lower() in ("1", "on", "true"))
        elif cmd == "replay":
            return self.save_replay()
        elif cmd == "cut":
            self.set_cut(not self.cut if arg is None else str(arg).lower() in ("1", "on", "true"))
        elif cmd == "zoom":
            S.set("demo.zoom", not S["demo"]["zoom"])
        elif cmd == "snapshot":
            return self.snapshot()
        elif cmd == "mark":
            if not self.notes:
                return "not recording"
            self.notes.mark(arg or "")
            self.log("Chapter marked")
        elif cmd == "live":
            return self.go_live(not self.live if arg is None else str(arg).lower() in ("1", "on", "true"))
        elif cmd == "angle":
            if self.links:
                i = self.links.index(self.active) + 1 if self.active in self.links else 0
                self.active = self.links[i % len(self.links)]
                self.on_event("links")
        elif cmd == "prompter":
            a = str(arg or "start")
            if a not in ("start", "pause", "top", "hide"):
                return "use start, pause, top or hide"
            where = S["prompter"]["show"]
            for l in self.links if where != "pc" else ():
                l.send("prompt", do=a)
            if where != "phone":
                self.on_event("prompt", a)
        elif cmd == "status":
            l = self.active
            return dict(phone=l.name if l else None, state=l.state if l else "none", scene=S["scene"]["current"],
                        mute=S["sound"]["mute"], recording=bool(self.recs), cut=self.cut,
                        live_stream=self.live.state if self.live else "off",
                        camera_users=sorted(self.camera_users), latency_ms=round(l.latency_ms) if l else None)
        else:
            return "unknown command"
        return "ok"

    def scenes(self):
        return SCENES + [n for n in self.plugins.scenes() if n not in SCENES]

    def info(self):
        """What plugins may know."""
        return dict(scene=self.S["scene"]["current"], time=time.time(), fps=self.S["output"]["fps"], recording=bool(self.recs),
                    voice_db=self.heard_db, subject_x=self.look.subject_x)

    def _plugin_failed(self, p):
        self.log("Plugin %s stopped: %s" % (p.name, p.error), "error")
        self.on_event("plugins")

    def _controls(self):
        for dev, on in ((self.midi, self.S["controls"]["midi_on"]), (self.deck, self.S["controls"]["deck_on"])):
            dev.stop()
            if on:
                new = Midi(self.midimap.message) if dev is self.midi else StreamDeck(self)
                if dev is self.midi:
                    self.midi = new
                else:
                    self.deck = new
                new.start()

    def go_live(self, on):
        L, O = self.S["live"], self.S["output"]
        if on and not self.live:
            key = self.stream_keys.get(L["service"])
            try:
                url = address(L, key)
            except ValueError as e:
                self.log("Cannot go live: %s" % e, "error")
                return str(e)
            self.live = Live(url, key, O["width"], O["height"], O["fps"], L["kbps"], self._live_state)
            self.log("Connecting to %s" % NAMES[L["service"]])
        elif not on and self.live:
            old, self.live = self.live, None
            old.stop()
        self.on_event("live")
        return "ok"

    def _live_state(self, state, detail):
        if state == "live":
            self.log("You are live")
        elif state == "reconnecting":
            self.log("Live stream interrupted, trying again%s" % (": " + detail if detail else ""), "warn")
        else:
            self.log("The live stream has ended")
        self.on_event("live")

    def set_cut(self, on):
        """Kill switch: the lens closes and nothing but a card is sent."""
        self.cut = on
        if on and self.pc_mic:
            old, self.pc_mic = self.pc_mic, None
            old.close()
        if on:
            for l in self.links:
                l.stop_stream()
        self.log("Camera and microphone are cut" if on else "Camera and microphone are back")
        self._push_state()
        self.on_event("cut", on)

    def _name(self, tag="", ext="mp4"):
        return media_dir() / ("FokalDesk %s%s.%s" % (datetime.now().strftime("%Y-%m-%d %H.%M.%S"), tag, ext))

    def record(self, on):
        R, O = self.S["record"], self.S["output"]
        if on and not self.recs:
            try:
                recs = []
                if R["program"] or not (R["vertical"] or R["phone"]):
                    recs.append(("h", Recorder(self._name(), O["width"], O["height"], O["fps"], R["quality"])))
                if R["vertical"]:
                    recs.append(("v", Recorder(self._name(" vertical"), 1080, 1920, O["fps"], R["quality"])))
                if R["camera"] and self.camera is not None and recs:
                    h, w = self.camera.shape[:2]
                    recs.append(("c", Recorder(self._name(" camera"), w & ~1, h & ~1, O["fps"], R["quality"])))
            except Exception as e:
                self.log("Could not start recording: %s" % e, "error")
                return
            if R["phone"] and self.active:
                self.active.send("record", on=True, res=R["phone_res"], vertical=R["vertical"])
            t0 = time.monotonic()
            for _, r in recs:       # one clock for every file, so the editor can line them up
                r.t0 = t0
            self.notes = Notes(t0) if R["notes"] and recs and recs[0][0] == "h" else None
            if self.notes:
                self.notes.camera = next((r.path.name for k, r in recs if k == "c"), "")
            self.recs = recs or [("phone", None)]
            self.log("Recording")
        elif not on and self.recs:
            recs, self.recs = self.recs, []
            notes, self.notes = self.notes, None
            for l in self.links:
                l.send("record", on=False)

            def finish():
                if notes:
                    try:
                        notes.save(recs[0][1].path)
                    except OSError as e:
                        self.log("Editor notes were not saved: %s" % e, "warn")
                for _, r in recs:
                    if r:
                        r.stop()
                        self.log("Saved %s%s" % (r.path.name, " (%d frames dropped)" % r.dropped if r.dropped else "")
                                 if not r.error else "Recording failed: " + r.error, "error" if r.error else "info")
            t = threading.Thread(target=finish)
            t.start()   # not a daemon: quitting still finishes the file
        self._push_state()
        self.on_event("record", bool(self.recs))

    def save_replay(self):
        if not self.replay:
            self.log("Turn on instant replay first", "warn")
            return "replay is off"
        p = self._name(" replay")
        rep = self.replay

        def save():
            try:
                rep.save(p)
                self.log("Saved %s" % p.name)
            except Exception as e:
                self.log("Replay failed: %s" % e, "error")
        threading.Thread(target=save, daemon=True).start()
        return str(p)

    def snapshot(self):
        if self.program is None:
            return "no picture"
        p = self._name("", "png")
        cv2.imwrite(str(p), self.program)
        self.log("Saved %s" % p.name)
        return str(p)

    # -- sound ----------------------------------------------------------------
    def _caption(self, text):
        self.composer.caption, self.composer.caption_until = text[-160:], time.time() + 3.5

    def _words(self, words):
        n = self.notes
        if n:
            n.heard(words)

    def _audio(self, link, pts, x):
        if link is not self.active or self.pc_mic:
            return
        lat = (now_us() - link.pts_to_local(pts)) / 1000
        self.audio_lat += 0.05 * (lat - self.audio_lat)
        self._sound(x, self.audio_lat)

    def _sound(self, x, age_ms):
        """age_ms: how long ago this sound was made."""
        if self.cut:
            return
        S, l = self.S["sound"], self.active
        db = 10 * np.log10(float(np.mean(x * x)) + 1e-9) if len(x) else -90.0
        self.heard_db += (0.5 if db > self.heard_db else 0.1) * (db - self.heard_db)
        self.muted_talk = min(self.muted_talk + len(x) / 48000, 3) if S["mute"] and db > -38 else max(0.0, self.muted_talk - len(x) / 96000)
        if S["delay_auto"]:   # hold sound back until the matching picture is out
            seen = l.latency_ms if l and l.streaming else 0
            d = max(0.0, seen + self.render_ms - age_ms)
        else:
            d = S["delay_ms"]
        y = self.voice.process(x, S, d)
        if not len(y):
            return
        if self.mic:
            self.mic.write(y)
        for _, r in self.recs:
            if r:
                r.push_audio(y)
        if self.live:
            self.live.push_audio(y)
        if self.obs:
            self.obs.write_audio(y)
        if self.replay:
            self.replay.push_audio(y)
        self.captions.feed(y)

    # -- on-demand camera -----------------------------------------------------
    def _watch(self):
        while not self._stop.is_set():
            try:
                self.camera_users = outputs.video_users([o and o.path for o in (self.cam_out, self.clean_out, self.obs)
                                                         if not plat.WINDOWS or o])
                self.mic_users = outputs.mic_users() if self.mic else set()
                self._sync_mic()
                self.sync_streams()
            except Exception as e:
                self.log("watch: %s" % e, "error")
            self._stop.wait(1)

    def _sync_mic(self):
        """Opens the chosen PC microphone only while something needs it, like the lens."""
        new = outputs.pc_mics()
        if new != self.mics:
            self.mics = new
            for l in self.links:
                self._push_settings(l)
            self.on_event("mics")
        want = self.S["sound"]["pc_mic"]
        ok = bool(want) and want in [i for i, _ in new]
        note = "" if ok or not want else "The chosen PC microphone is not connected, so the phone's is used"
        if note != self._mic_note:
            self._mic_note = note
            if note:
                self.log(note, "warn")
        ok = ok and self.needed() and not self.cut
        if self.pc_mic and (not ok or self.pc_mic.name != want or not self.pc_mic.alive):
            old, self.pc_mic = self.pc_mic, None
            old.close()
        if ok and not self.pc_mic:
            try:
                self.pc_mic = outputs.PcMic(want, lambda x: self._sound(x, 30))
            except Exception as e:
                self.log("PC microphone: %s" % e, "error")
                self.S.set("sound.pc_mic", "")

    def needed(self):
        used = bool(self.camera_users or self.mic_users or self.recs or self.replay or self.pw_out or self.live)
        if used:
            self._users_seen = time.time()
        # a short grace period avoids closing the lens while an app switches modes
        return self.preview_on or not self.S["output"]["ondemand"] or time.time() - self._users_seen < 4

    def sync_streams(self):
        on = self.needed() and not self.cut
        for l in list(self.links):
            if l.state != "connected":
                continue
            if on:
                l.start(self.video_request())
                l.nudge()
            elif l.streaming:
                l.stop_stream()
        now = self.S["scene"]["current"]
        # watching for work on the screen needs the screen, except where the desktop would ask for it out of the blue
        sc = now in autoscene.SCREEN or now not in SCENES or self.S["auto"]["on"]
        if sc and on:
            self.screen.start()
        elif not sc or not on:
            self.screen.stop()

    # -- picture --------------------------------------------------------------
    def _render(self):
        seen, nextt = None, time.monotonic()
        while not self._stop.is_set():
            O = self.S["output"]
            W, H, fps = O["width"], O["height"], O["fps"]
            nextt = max(nextt + 1 / fps, time.monotonic() - 0.1)
            t = time.perf_counter()
            try:
                self._tick(W, H, seen)
                l = self.active
                seen = (l, l.frame_no) if l else None
            except Exception as e:
                self.log("render: %s: %s" % (type(e).__name__, e), "error")
                time.sleep(0.5)
            self.render_ms += 0.1 * ((time.perf_counter() - t) * 1000 - self.render_ms)
            time.sleep(max(0.001, nextt - time.monotonic()))

    def _tick(self, W, H, seen):
        S, l = self.S, self.active
        raw = l.frame if l else None
        if raw is None:
            self.camera = None
        elif self._raw is not raw or self.camera is None:
            self._raw = raw
            if S["eyes"]["on"] and not S["desk"]["enabled"]:
                raw = self.eyes.process(raw, S["eyes"]["strength"])
            img = self.look.process(raw, S["look"], S["desk"])
            if S["demo"]["on_camera"]:
                img = self.cam_redactor.process(img)
            if self.plugins.on:
                img = self.plugins.camera(img, self.info())
            self.camera = img
            for kind, r in self.recs:
                if kind == "c" and r.size == (img.shape[1] & ~1, img.shape[0] & ~1):
                    r.push_video(img[:r.size[1], :r.size[0]])
        if S["auto"]["on"] and not self.cut:
            to = self.auto.next(time.monotonic(), S["auto"], S["scene"]["current"], self.screen.frame,
                                -90 if S["sound"]["mute"] else self.heard_db)
            if to:
                S.set("scene.current", to)
        if self.cut:
            clean = out = self.composer.card("Camera is off", W, H)
        else:
            if self.camera is None and S["scene"]["current"] == "Camera":
                clean = self.composer.card("Camera is resting" if l and l.state == "connected" else "Connect your phone", W, H)
                out = clean
            else:
                self.composer.screen_note = self.screen.error
                clean = self.composer.compose(self.camera, self.screen.frame, S["scene"], W, H)
                out = self.composer.overlays(clean.copy(), S["overlay"], self.keys.current())
        self.program = out
        self.program_no += 1
        n = self.notes
        if n:
            n.scene(S["scene"]["current"] if not self.cut else "Break", {} if self.cut else self.composer.rects)
        lv = self.live
        if lv and lv.size == (W, H):
            lv.push_video(out)
        for attr, img in (("cam_out", out), ("clean_out", clean), ("pw_out", out), ("obs", out)):
            o = getattr(self, attr)
            if o:
                try:
                    if getattr(o, "size", (W, H)) != (W, H):
                        continue
                    o.write(img)
                except OSError as e:
                    setattr(self, attr, None)
                    self.log("Output stopped: %s" % e, "error")
        for kind, r in self.recs:
            if kind == "h" and r.size == (W, H):
                r.push_video(out)
            elif kind == "v":
                v = self.composer.vertical(self.camera, self.screen.frame, S["scene"], self.look.subject_x)
                r.push_video(self.composer.overlays(v.copy(), S["overlay"], self.keys.current()))
        if self.replay and out.shape[:2] == (self.replay.args[1], self.replay.args[0]):
            self.replay.push_video(out)
