"""Ties phones, picture, sound, scenes and outputs together."""
import os, socket, threading, time
from datetime import datetime

import cv2
import numpy as np

from . import autoscene, outputs, plat, settings as conf
from .controllers import Midi, MidiMap, StreamDeck
from .live import NAMES, Keys as StreamKeys, Live, address
from .notes import Notes
from .plugins import Plugins
from .captions import Captions
from .compose import SCENES, Composer
from .device import PhoneLink
from .mixer import Router
from .recorder import Recorder, Replay
from .redact import Redactor
from .screen import Keys, Screen
from .shot import Shot
from .settings import Pairs, Settings, media_dir, remote_value, stream_size
from .sound import VoiceChain


class Engine:
    def __init__(self, settings=None, pairs=None):
        self.S = settings or Settings()
        self.pairs = pairs or Pairs()
        self.links, self.active = [], None
        self.shot, self.second = Shot(), Shot()      # the active phone and the other one
        self.look, self.composer, self.voice = self.shot.look, Composer(), VoiceChain()
        self.screen, self.keys = Screen(), Keys()
        self.redactor, self.cam_redactor = Redactor(), self.shot.redactor
        self.screen.redactor = self.redactor
        self.screen.token = self.S["scene"]["screen_token"]
        self.screen.log = lambda m: self.log(m)
        self.screen.on_token = lambda t: self.S.set("scene.screen_token", t)
        self.captions = Captions(self._caption, self._words)
        self.eyes, self.auto = self.shot.eyes, autoscene.AutoScene()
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
        self.phone_outs, self.phone_users = [None, None], [set(), set()]
        self.slots = ["", ""]          # which phone is Phone 1 and which is Phone 2
        self.camera_users, self.mic_users = set(), set()
        self.app_rule, self._app_old, self.seen_apps = None, [], set()
        self.recs, self.replay = [], None
        self.mics, self._mic_note = [], ""
        self.router, self.sound_delay = Router(self), 0.0
        self.program = self.camera = None
        self.program_no = 0
        self.render_ms = 0.0
        self._ticks = 0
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
        threading.Thread(target=self.router.run, args=(self._stop,), daemon=True, name="microphones").start()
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
        self.router.close_pc()
        for o in (*self.phone_outs, self.cam_out, self.clean_out, self.pw_out, self.obs, self.mic):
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
            for attr, label, want in (("cam_out", outputs.LABEL, True), ("clean_out", outputs.CLEAN_LABEL, O["clean"]),
                                      (0, outputs.PHONE_LABELS[0], O["phones"]), (1, outputs.PHONE_LABELS[1], O["phones"])):
                old = self._output(attr)
                self._output(attr, None)
                if old:
                    old.close()
                if not want:
                    continue
                dev = outputs.find_device(label)
                if dev:
                    try:
                        self._output(attr, outputs.V4L2Out(dev, O["width"], O["height"]))
                        self.log("%s is ready on %s" % (label, dev))
                    except OSError as e:
                        self.log("%s could not be opened: %s" % (dev, e), "error")
                else:
                    self.log("%s is not installed. %s" % (label, "Run the FokalDesk installer again and tick the extra cameras"
                                                          if plat.WINDOWS and label in outputs.PHONE_LABELS else
                                                          "Open Settings, Setup check to fix this."), "warn")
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

    def _output(self, which, *new):
        """A camera by attribute name, or by number for the cameras of single phones."""
        if new:
            if isinstance(which, int):
                self.phone_outs[which] = new[0]
            else:
                setattr(self, which, new[0])
        return self.phone_outs[which] if isinstance(which, int) else getattr(self, which)

    @property
    def pc_mic(self):
        return next(iter(self.router.pc.values()), None)

    # -- phones ---------------------------------------------------------------
    def slot(self, i):
        """The phone behind FokalDesk Phone 1 or 2, or None."""
        return next((l for l in list(self.links) if l.id and l.id == self.slots[i]), None)

    def other(self):
        """The second phone for scenes with two."""
        return next((l for l in (self.slot(0), self.slot(1)) if l and l is not self.active), None)

    def swap(self):
        self.slots.reverse()
        self.on_event("links")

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
        l.on_audio = self.router.phone
        self.links.append(l)
        if self.active is None:
            self.active = l
        return l

    def reconnect(self, found, adb=()):
        """Connects to a paired phone that has appeared. found: Discovery.found, adb: serial numbers."""
        if len(self.links) > 1 or self.no_auto or time.time() < self._auto_after or not self.S["general"]["reconnect"]:
            return
        here = {l.id for l in self.links}
        if self.links and None in here:      # one is still introducing itself
            return
        for pid, p in list(self.pairs.phones.items()):
            if pid in here:
                continue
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
        self._push_state()          # with one phone left, Two cameras goes from its list
        self.on_event("links")

    def _link_event(self, l, kind, data):
        if kind == "connected":
            self.log("Connected to %s" % l.name)
            if l.id not in self.slots:
                free = next((i for i in (0, 1) if not self.slot(i)), None)
                if free is not None:
                    self.slots[free] = l.id
            l.sticky.clear()
            l.mic_device = self.router.device(l)
            self._push_settings(l)
            l.sticky["camera"] = dict(self.S["camera"])
            l.send("camera", **self.S["camera"])
            l.send("mic", device=l.mic_device)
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
                elif key in ("sound.mic", "sound.pc_mic"):
                    self._phone_picks_mic(l, key, v)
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

    def _phone_picks_mic(self, l, key, v):
        S = self.S["sound"]
        if S["mode"] in ("mix", "auto") and not (key == "sound.pc_mic" and v):
            if key == "sound.mic":      # only which of its own microphones that phone uses
                self.S.set("sound.mix", [dict(m, device=v) if m.get("phone") == l.id else m for m in S["mix"]])
            return
        if v and key == "sound.pc_mic":
            self.S.set("sound.mode", "one")
        elif key == "sound.mic" or S["pc_mic"]:
            self.S.set("sound.phone", l.id)
        self.S.set(key, v)

    def _push_settings(self, l):
        S = self.S
        l.send("settings", stream=S["stream"], sound=dict(gain=S["sound"]["gain"], mic=self.router.device(l), pc_mic=S["sound"]["pc_mic"],
                                                       pc_mics=[dict(id=i, name=n[:60]) for i, n in self.mics[:20]]),
               prompter={"show": S["prompter"]["show"]},
               record={k: S["record"][k] for k in ("phone_res", "vertical")}, scene={"cam_fit": S["scene"]["cam_fit"]})

    def _push_state(self):
        for l in self.links:
            l.send("state", scene=self.S["scene"]["current"], scenes=self.scenes(True), mute=self.S["sound"]["mute"],
                   rec=bool(self.recs), live=bool(self.camera_users), cut=self.cut)

    def video_request(self):
        s = self.S["stream"]
        w, h = stream_size(s["height"], s["aspect"])
        return dict(width=w, height=h, fps=s["fps"], codec=s["codec"], bitrate=s["bitrate"])

    # -- settings -------------------------------------------------------------
    def _apply_static(self):
        D, sc = self.S["demo"], self.S["scene"]
        self.redactor.configure(D)
        self.screen.zoom_on, self.screen.level, self.screen.clicks = D["zoom"], D["zoom_level"] / 100, D["click"]
        self.screen.hidden.apps = [w for w in D["windows"] if isinstance(w, str)]
        self.screen.term.on = D["terminal"]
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
        if sec == "stream" or key in ("sound.gain", "sound.mic", "sound.pc_mic", "sound.mode", "sound.mix", "prompter.show", "record.phone_res", "record.vertical", "scene.cam_fit"):
            for l in self.links:
                self._push_settings(l)
        if sec == "camera":
            for l in self.links:
                l.send("camera", **self.S["camera"])
        elif key == "prompter.show":
            for l in self.links if v == "pc" else ():
                l.send("prompt", do="hide")
        elif sec == "prompter":
            for l in self.links:
                l.send("prompter", **self.S["prompter"])
        elif sec == "output" and key != "output.ondemand":
            threading.Thread(target=self.open_outputs, daemon=True).start()
        elif key == "overlay.captions":
            self.captions.start(self.S["overlay"]["caption_lang"]) if v else self.captions.stop()
        elif key == "overlay.caption_lang" and self.captions.on:
            self.captions.start(v)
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
        elif cmd.startswith("scene") and cmd[5:].strip():
            return self.do("scene", cmd[5:].strip())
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
        elif cmd == "terminal":
            S.set("demo.terminal", not S["demo"]["terminal"])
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

    def scenes(self, useful=False):
        """Two cameras comes last, so the numbers of older scenes stay the same. useful: only what makes sense now."""
        two = SCENES[5]
        r = SCENES[:5] + [n for n in self.plugins.scenes() if n not in SCENES] + [two]
        return r if not useful or len(self.links) > 1 or self.S["scene"]["current"] == two else r[:-1]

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
        if on:
            self.router.close_pc()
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
            if R["tracks"]:
                try:
                    if not self.router.start_tracks(self._name, t0):
                        self.log("Only one microphone is in use, so there are no separate sound files")
                except OSError as e:
                    self.log("Separate sound files: %s" % e, "error")
            self.recs = recs or [("phone", None)]
            self.log("Recording")
        elif not on and self.recs:
            recs, self.recs = self.recs, []
            notes, self.notes = self.notes, None
            self.router.stop_tracks()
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
        self.sound_delay = d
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
                self.phone_users = [outputs.video_users([o.path]) if o else set() for o in self.phone_outs]
                self.camera_users = self.camera_users | self.phone_users[0] | self.phone_users[1]
                self.mic_users = outputs.mic_users() if self.mic else set()
                self._sync_mic()
                self.sync_streams()
                self._apps(self.camera_users | self.mic_users)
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
        note = "" if ok or not want or self.S["sound"]["mode"] != "one" else "The chosen PC microphone is not connected%s" % (
            ", so the phone's is used" if self.S["sound"]["backup"] else "")
        if note != self._mic_note:
            self._mic_note = note
            if note:
                self.log(note, "warn")
        self.router.refresh()
        self.router.sync_pc(outputs.PcMic, self.needed())

    def _apps(self, users):
        """Settings that belong to one app: used while it runs the camera or microphone, put back afterwards."""
        A = self.S["apps"]
        rule = None
        self.seen_apps |= users
        if A["on"]:
            names = [u.lower() for u in users]
            rule = next((r for r in A["rules"] if r.get("app") and any(r["app"].lower() in n for n in names)), None)
        if rule == self.app_rule:
            return
        for k, was, now in self._app_old:       # what the person changed meanwhile stays
            if self.S.get(k) == now:
                self.S.set(k, was)
        self._app_old, self.app_rule = [], rule
        if rule:
            for k, v in (("scene.current", rule.get("scene")), ("look.background", rule.get("background")), ("overlay.name_on", rule.get("name"))):
                if v in ("", None) or k == "scene.current" and v not in self.scenes() or k == "look.background" and v not in ("none", "blur"):
                    continue
                if self.S.get(k) != v:
                    self._app_old.append((k, self.S.get(k), v))
                    self.S.set(k, v)
            self.log("Using your settings for %s" % rule["app"])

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

    def _phones_out(self, W, H, active, other):
        """Each phone by itself. The look applies, so a blurred background stays blurred; scenes and overlays do not."""
        self._ticks += 1
        for i, dev in enumerate(self.phone_outs):
            if not dev or dev.size != (W, H):
                continue
            if not self.phone_users[i] and self._ticks % 30:      # nobody is watching: just keep the camera alive
                continue
            p = self.slot(i)
            img = None if self.cut or p is None else self.camera if p is active else self.second.img if p is other else None
            img = self.composer.camera(img, self.S["scene"], W, H) if img is not None else \
                self.composer.card("Camera is off" if self.cut else "Phone %d is not connected" % (i + 1) if not p else "Camera is resting", W, H)
            try:
                dev.write(img)
            except OSError as e:
                self.phone_outs[i] = None
                self.log("%s stopped: %s" % (outputs.PHONE_LABELS[i], e), "error")

    def _tick(self, W, H, seen):
        S, l = self.S, self.active
        new = self.shot.update(l.frame if l else None, S)
        if self.shot.img is None:
            self.camera = None
        elif new or self.camera is None:
            img = self.shot.img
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
        cams, scene = None, S["scene"]["current"]
        o = self.other()
        if scene == SCENES[5] or any(p and u for p, u in zip(self.phone_outs, self.phone_users)):
            self.second.update(o.frame if o else None, S)
            cams = (self.camera, self.second.img)
            if S["scene"]["two"] == "split" and o and o is self.slot(0):     # so the angle does not swap the sides
                cams = cams[::-1]
            if S["scene"]["two_swap"]:
                cams = cams[::-1]
        self._phones_out(W, H, l, o)
        if self.cut:
            clean = out = self.composer.card("Camera is off", W, H)
        else:
            if self.camera is None and S["scene"]["current"] == "Camera":
                clean = self.composer.card("Camera is resting" if l and l.state == "connected" else "Connect your phone", W, H)
                out = clean
            else:
                self.composer.screen_note = self.screen.error
                clean = self.composer.compose(self.camera, self.screen.frame, S["scene"], W, H, cams)
                typed = self.screen.term.caption() or self.keys.current()
                out = self.composer.overlays(clean.copy(), S["overlay"], typed)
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
                v = self.composer.vertical(self.camera, self.screen.frame, S["scene"], self.look.subject_x, cams=cams)
                r.push_video(self.composer.overlays(v.copy(), S["overlay"], self.keys.current()))
        if self.replay and out.shape[:2] == (self.replay.args[1], self.replay.args[0]):
            self.replay.push_video(out)
