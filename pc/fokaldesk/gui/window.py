import shlex, signal, sys, threading, time

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFontDatabase, QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QSlider,
                               QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
                               QStackedWidget, QVBoxLayout, QWidget)

from .. import doctor, plat, sound, speech, transport, updates
from ..compose import SCENES
from ..control import Server
from ..engine import Engine
from ..hidewin import open_apps
from ..hotkeys import Hotkeys
from ..live import NAMES
from ..look import ASSETS, PRESETS
from ..screen import Screen, on_wayland
from ..settings import media_dir
from . import theme as T
from .editor_page import EditorPage
from .guard import Banner
from .prompter import Prompter
from .settings_page import SettingsPage
from .welcome import Welcome
from .widgets import Form, LensRing, Meter, Preview, Switch, label

AWB = [("auto", "Auto"), ("daylight", "Daylight"), ("cloudy", "Cloudy"), ("shade", "Shade"), ("incandescent", "Tungsten"),
       ("fluorescent", "Fluorescent"), ("manual", "Set Kelvin")]
SHUTTERS = [100, 125, 200, 250, 500, 1000, 2000, 4000, 8000, 10000, 16666, 20000, 25000, 33333, 40000, 66666]


class Bus(QObject):
    event = Signal(str, object)
    log = Signal(str, str)
    pair = Signal(str, str, object)
    doctor = Signal(object)
    update = Signal(str, bool)


class Connect(QDialog):
    """Lists phones on USB and Wi-Fi; no IP address or port typing needed."""
    found = Signal(object)

    def __init__(self, win):
        super().__init__(win)
        self.win, self.alive = win, True
        self.setWindowTitle("Connect a phone")
        self.setMinimumWidth(460)
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 22, 24, 22)
        v.setSpacing(10)
        v.addWidget(label("Connect a phone", head=True))
        v.addWidget(label("Open FokalDesk on the phone. Use the same Wi-Fi, or plug in a USB cable.", dim=True))
        self.list = QListWidget()
        self.list.setMinimumHeight(180)
        self.list.itemActivated.connect(self.go)
        self.list.itemSelectionChanged.connect(lambda: self.ok.setEnabled(bool(self.list.selectedItems())))
        v.addWidget(self.list)
        self.note = label("Looking for phones", dim=True)
        v.addWidget(self.note)
        h = QHBoxLayout()
        self.ip = QLineEdit()
        self.ip.setPlaceholderText("Or type the address shown on the phone")
        self.ip.returnPressed.connect(self.manual)
        b = QPushButton("Use address")
        b.setAutoDefault(False)
        b.clicked.connect(self.manual)
        h.addWidget(self.ip, 1)
        h.addWidget(b)
        v.addLayout(h)
        h = QHBoxLayout()
        sim = QPushButton("Try without a phone")
        sim.setToolTip("Starts a simulated phone on this computer")
        sim.setAutoDefault(False)
        sim.clicked.connect(self.sim)
        self.ok = QPushButton("Connect")
        self.ok.setProperty("main", True)
        self.ok.setEnabled(False)
        self.ok.clicked.connect(self.go)
        h.addWidget(sim)
        h.addStretch()
        h.addWidget(self.ok)
        v.addLayout(h)
        self.found.connect(self.show_found)
        threading.Thread(target=self.scan, daemon=True).start()

    def scan(self):
        while self.alive:
            adb = transport.adb_devices()
            r = [(("adb", s), m, "USB") for s, m in adb]
            r += [(("tcp", h, p), n, "Wi-Fi  %s" % h) for n, h, p in list(self.win.discovery.found.values())]
            if not adb:
                r += [(("aoa", b, a), n, "USB, without debugging") for b, a, n in transport.aoa_candidates()]
            try:
                self.found.emit(r)
            except RuntimeError:
                return
            time.sleep(2)

    def show_found(self, r):
        cur = [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())]
        new = [x[0] for x in r]
        if cur != new:
            row = self.list.currentRow()
            self.list.clear()
            for addr, name, how in r:
                i = QListWidgetItem("%s\n%s" % (name, how))
                i.setData(Qt.UserRole, addr)
                self.list.addItem(i)
            self.list.setCurrentRow(row if 0 <= row < len(r) else 0 if r else -1)
        self.note.setText("" if r else "Looking for phones. On public or office Wi-Fi, devices are often hidden from each "
                                       "other; USB works there.")
        self.note.setVisible(not r)

    def go(self, *_):
        i = self.list.currentItem()
        if i:
            self.win.engine.connect(i.data(Qt.UserRole))
            self.accept()

    def manual(self):
        t = self.ip.text().strip()
        if t:
            host, _, port = t.partition(":")
            self.win.engine.connect(("tcp", host, int(port) if port.isdigit() else transport.PORT))
            self.accept()

    def sim(self):
        self.win.start_sim()
        self.accept()

    def done(self, r):
        self.alive = False
        super().done(r)


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("root")
        self.setWindowTitle("FokalDesk")
        self.resize(1320, 820)
        self.setMinimumSize(1040, 640)
        self.engine = Engine()
        self.S = self.engine.S
        self.reg, self.sim, self.shown, self.prompter = {}, None, -1, None
        self.closing = False
        self.bus = Bus()
        self.bus.event.connect(self.on_event)
        self.bus.log.connect(self.on_log)
        self.bus.pair.connect(self.on_pair)
        self.bus.doctor.connect(self.show_doctor)
        self.bus.update.connect(self.show_update)
        self.new_version = ""
        self.engine.on_event = lambda k, d=None: self.bus.event.emit(k, d)
        self.engine.on_log = lambda lv, m: self.bus.log.emit(lv, m)
        self.engine.confirm = self.ask_pair
        self.discovery = transport.Discovery()
        threading.Thread(target=self.discovery.start, daemon=True).start()
        self.build()
        self.engine.start()
        self.server = Server(self.engine)
        self.hot = Hotkeys(lambda a: self.engine.do(a))
        if not on_wayland():   # there, X11 hotkeys only fire while an X11 app has focus
            self.hot.start({k: v for k, v in self.S["hotkeys"].items() if v})
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(33)
        self.slow = QTimer(self)
        self.slow.timeout.connect(self.refresh)
        self.slow.start(500)
        self.save_timer = QTimer(self, singleShot=True, interval=1500)
        self.save_timer.timeout.connect(self.S.save)
        self.banner = Banner(self)
        self.look_for_phones()
        self.look_for_updates()
        self.refresh_caps()

    # -- layout ---------------------------------------------------------------
    def build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self.top_bar())
        mid = QHBoxLayout()
        mid.setSpacing(0)
        root.addLayout(mid, 1)
        rail = QWidget(objectName="rail")
        rail.setFixedWidth(118)
        rv = QVBoxLayout(rail)
        rv.setContentsMargins(8, 6, 8, 12)
        rv.setSpacing(2)
        self.stack = QStackedWidget()
        self.stack.setFixedWidth(348)
        g = QButtonGroup(self)
        for i, (name, make) in enumerate((("Camera", self.page_camera), ("Look", self.page_look), ("Sound", self.page_sound),
                                          ("Scenes", self.page_scenes), ("Demo", self.page_demo),
                                          ("Prompter", self.page_prompter), ("Record", self.page_record),
                                          ("Editor", None), ("Settings", None))):
            b = QPushButton(name)
            b.setCheckable(True)
            b.setProperty("nav", True)
            b.clicked.connect(lambda _, n=i: self.show_page(n))
            g.addButton(b, i)
            if name == "Editor":
                rv.addSpacing(14)
            if name == "Settings":
                rv.addStretch()
            rv.addWidget(b)
            if make is None:
                continue
            page = QWidget(objectName="page")
            pv = QVBoxLayout(page)
            pv.setContentsMargins(20, 16, 20, 24)
            pv.setSpacing(5)
            form = Form(self.S, pv, self.reg)
            form.reset_button(label(name, head=True))
            make(form)
            pv.addStretch()
            sc = QScrollArea()
            sc.setWidgetResizable(True)
            sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            sc.setWidget(page)
            self.stack.addWidget(sc)
            if i == 0:
                b.setChecked(True)
        self.nav = g
        mid.addWidget(rail)
        self.body = QStackedWidget()
        mid.addWidget(self.body, 1)
        studio = QWidget(objectName="root")
        self.body.addWidget(studio)
        sh = QHBoxLayout(studio)
        sh.setContentsMargins(0, 0, 0, 0)
        sh.setSpacing(0)
        sh.addWidget(self.stack)
        stage = QVBoxLayout()
        stage.setContentsMargins(20, 6, 20, 16)
        stage.setSpacing(12)
        self.view = Preview()
        self.view.box_drawn.connect(self.add_box)
        stage.addWidget(self.view, 1)
        scenes = QHBoxLayout()
        scenes.setSpacing(0)
        self.scene_row, self.scene_btn, self.scene_group = scenes, {}, QButtonGroup(self)
        self.reg.setdefault("scene.current", []).append(lambda n: n in self.scene_btn and self.scene_btn[n].setChecked(True))
        self.fill_scenes()
        stage.addLayout(scenes)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.b_mute, self.b_rec = QPushButton("Mute"), QPushButton("Record")
        self.b_replay, snap = QPushButton("Save replay"), QPushButton("Snapshot")
        for b, c in ((self.b_mute, "mute"), (self.b_rec, "record"), (self.b_replay, "replay"), (snap, "snapshot")):
            b.clicked.connect(lambda _, c=c: self.engine.do(c))
        self.b_mute.setMinimumWidth(76)
        self.b_rec.setMinimumWidth(128)
        self.b_rec.setProperty("main", True)
        self.meter = Meter()
        bar.addWidget(self.b_mute)
        bar.addWidget(self.meter, 1)
        bar.addWidget(snap)
        bar.addWidget(self.b_replay)
        bar.addWidget(self.b_rec)
        stage.addLayout(bar)
        sh.addLayout(stage, 1)
        self.status = label("", dim=True)
        self.status.setContentsMargins(138, 0, 20, 10)
        root.addWidget(self.status)
        self.editor, self.settings_page = EditorPage(self), SettingsPage(self)
        self.body.addWidget(self.editor)
        self.body.addWidget(self.settings_page)
        QShortcut(QKeySequence("Ctrl+Q"), self, self.close)

    def show_page(self, n):
        self.nav.button(n).setChecked(True)
        if n < self.stack.count():
            self.stack.setCurrentIndex(n)
        self.body.setCurrentIndex(max(0, n - self.stack.count() + 1))
        if n != self.stack.count() and self.editor.player:
            self.editor.player.play(False)
            self.editor.b_play.setText("Play")

    def fill_scenes(self):
        have = self.engine.scenes(True)
        if list(self.scene_btn) == have:
            return
        for b in self.scene_btn.values():
            self.scene_group.removeButton(b)
            self.scene_row.removeWidget(b)
            b.hide()
            b.setParent(None)
            b.deleteLater()
        self.scene_btn = {}
        for i, n in enumerate(have):
            b = QPushButton(n)
            b.setCheckable(True)
            b.setProperty("scene", True)
            b.setToolTip("Ctrl+Alt+%d" % (i + 1) if i < 4 else "")
            b.clicked.connect(lambda _, x=n: self.engine.do("scene", x))
            self.scene_group.addButton(b)
            self.scene_row.addWidget(b, 1)
            self.scene_btn[n] = b
        self.scene_btn[self.S["scene"]["current"]].setChecked(True)

    def restart_hotkeys(self):
        self.hot.stop()
        if not on_wayland():
            self.hot = Hotkeys(lambda a: self.engine.do(a))
            self.hot.start({k: v for k, v in self.S["hotkeys"].items() if v})

    def top_bar(self):
        w = QWidget(objectName="top")
        h = QHBoxLayout(w)
        h.setContentsMargins(18, 10, 20, 8)
        h.setSpacing(10)
        m = QLabel()
        px = QPixmap(str(ASSETS / "mark-light.png")).scaledToHeight(68, Qt.SmoothTransformation)
        px.setDevicePixelRatio(2)
        m.setPixmap(px)
        h.addWidget(m)
        n = QLabel("<span style='font-size:17px;font-weight:700'>Fokal</span>"
                   "<span style='font-size:17px;color:%s'>Desk</span>" % T.DIM)
        h.addWidget(n)
        h.addSpacing(22)
        self.phones = QComboBox()
        self.phones.setMinimumWidth(190)
        self.phones.setAccessibleName("Active phone")
        self.phones.activated.connect(self.pick_phone)
        h.addWidget(self.phones)
        self.b_drop = QPushButton("Disconnect")
        self.b_drop.clicked.connect(lambda: self.engine.active and self.engine.disconnect(self.engine.active))
        h.addWidget(self.b_drop)
        self.info = QLabel()
        self.info.setProperty("dim", True)
        h.addWidget(self.info)
        h.addStretch()
        self.live = QLabel()
        h.addWidget(self.live)
        self.b_update = QPushButton()
        self.b_update.setVisible(False)
        self.b_update.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(updates.PAGE)))
        h.addWidget(self.b_update)
        self.b_cut = QPushButton("Cut camera")
        self.b_cut.setToolTip("Closes the lens and mutes the microphone everywhere (Ctrl+Alt+X)")
        self.b_cut.clicked.connect(lambda: self.engine.do("cut"))
        h.addWidget(self.b_cut)
        self.b_conn = QPushButton("Connect a phone")
        self.b_conn.setProperty("main", True)
        self.b_conn.clicked.connect(lambda: Connect(self).exec())
        h.addWidget(self.b_conn)
        return w

    # -- pages ----------------------------------------------------------------
    def page_camera(self, f):
        self.c_lens = f.combo("camera.lens", "Lens", [("", "Default")])
        rings = QWidget()
        h = QHBoxLayout(rings)
        h.setContentsMargins(0, 8, 0, 8)
        self.r_focus = LensRing("Focus", 0, 10, 0, lambda v: "\u221e" if v < 0.05 else "%.0f cm" % (100 / v) if v > 1 else "%.1f m" % (1 / v))
        self.r_zoom = LensRing("Zoom", 1, 8, 1, lambda v: "%.1f\u00d7" % v)
        for r, k in ((self.r_focus, "camera.focus"), (self.r_zoom, "camera.zoom")):
            r.changed.connect(lambda v, k=k: self.S.set(k, round(v, 3)))
            f._bind(k, r.set_value)
            h.addWidget(r)
        f.add(rings)
        f.toggle("camera.auto_focus", "Autofocus")
        f._bind("camera.auto_focus", lambda a: self.r_focus.setEnabled(not a))
        f.slider("camera.pull_ms", "Pull speed", 0, 3000, " ms")
        f.section("Camera angle", "Applied on the phone, so its recordings match")
        f.combo("camera.turn", "Turn", [(0, "None"), (90, "90° right"), (180, "Upside down"), (270, "90° left")])
        f.slider("camera.tilt", "Straighten", -45, 45, scale=2, fmt=lambda v: "%+.1f°" % v)
        f.toggle("look.mirror", "Mirror")
        f.section("Exposure")
        f.toggle("camera.auto_exposure", "Automatic")
        self.s_ev = f.slider("camera.ev", "Compensation", -12, 12)
        self.t_lock = f.toggle("camera.ae_lock", "Lock exposure")
        self.s_iso = f.slider("camera.iso", "ISO", 50, 3200)
        self.c_shut = f.combo("camera.shutter_us", "Shutter", [(u, "1/%d s" % round(1e6 / u)) for u in SHUTTERS])

        def expo(auto):
            for w, on in ((self.s_ev, auto), (self.t_lock, auto), (self.s_iso, not auto), (self.c_shut.parentWidget(), not auto)):
                w.setVisible(on)
        f._bind("camera.auto_exposure", expo)
        f.section("White balance")
        f.combo("camera.awb", "Mode", AWB)
        k = f.slider("camera.kelvin", "Kelvin", 2500, 9000, " K")
        f._bind("camera.awb", lambda m: k.setVisible(m == "manual"))
        f.section("Phone")
        f.toggle("camera.torch", "Torch as fill light")
        f.toggle("camera.stabilize", "Stabilise")
        f.section("Stream quality")
        self.plan_note = f.add(label("", dim=True))
        self.c_res = f.combo("stream.height", "Resolution", [(720, "720p"), (1080, "1080p"), (1440, "1440p"), (2160, "4K")])
        f.combo("stream.fps", "Frame rate", [(24, "24 fps"), (30, "30 fps"), (60, "60 fps")])
        f.combo("stream.codec", "Codec", [("h264", "H.264"), ("hevc", "HEVC")])
        f.combo("stream.aspect", "Shape", ["16:9", "9:16", "1:1", "4:3"])
        f.combo("scene.cam_fit", "Other shapes", [("fill", "Fill, crop edges"), ("fit", "Fit, add bars")])
        f.slider("stream.bitrate", "Bitrate", 2, 60, " Mbps")
        f.section("Focus aids", "Shown only in this preview")
        f.toggle("monitor.peaking", "Focus peaking")
        f.toggle("monitor.zebra", "Zebra on overexposed areas")
        f.toggle("monitor.histogram", "Histogram")
        f.toggle("monitor.safe", "Safe areas and 9:16 guide")

    def page_look(self, f):
        c = f.combo("look.preset", "Preset", list(PRESETS))
        c.activated.connect(lambda i: self.S.restore([("look." + a, b) for a, b in PRESETS[c.itemData(i)].items()]))
        f.section("Background")
        f.combo("look.background", "Background", [("none", "Leave as is"), ("blur", "Blur"), ("image", "Picture"), ("color", "Colour")])
        bl = f.slider("look.blur", "Blur strength", 5, 100, "%")
        im = f.file("look.bg_image", "Picture", "Images (*.png *.jpg *.jpeg *.webp)")
        co = f.color("look.bg_color", "Colour")
        ed = f.slider("look.edge", "Edge sharpness", 0, 100, "%")
        ch = f.toggle("look.chroma", "I have a green screen")
        cc = f.color("look.chroma_color", "Screen colour")
        ct = f.slider("look.chroma_tol", "Tolerance", 10, 90)

        def bg(_=None):
            L = self.S["look"]
            b, c = L["background"], L["chroma"]
            for w, on in ((bl, b == "blur"), (im, b == "image"), (co, b == "color"), (ed, b != "none" and not c),
                          (ch, b != "none"), (cc, b != "none" and c), (ct, b != "none" and c)):
                w.setVisible(on)
        f._bind("look.background", bg)
        f._bind("look.chroma", bg)
        f.section("Eyes")
        f.toggle("eyes.on", "Eye contact", "Turns your eyes towards the lens a little, for reading a script beside it")
        es = f.slider("eyes.strength", "Strength", 20, 100, "%")
        f._bind("eyes.on", es.setVisible)
        self.eye_note = f.add(label("", dim=True))
        f.section("Framing")
        f.toggle("look.autoframe", "Keep me centred")
        fr = f.slider("look.framing", "Tightness", 0, 100, "%")
        f._bind("look.autoframe", fr.setVisible)
        f.section("Colour")
        for k, n in (("exposure", "Exposure"), ("contrast", "Contrast"), ("saturation", "Saturation"),
                     ("temperature", "Warmth"), ("tint", "Tint")):
            f.slider("look." + k, n, -100, 100)
        f.toggle("look.lowlight", "Low-light boost")
        f.file("look.lut", "LUT", "3D LUT (*.cube)")
        mx = f.slider("look.lut_mix", "LUT strength", 0, 100, "%")
        self.lut_note = f.add(label("", dim=True))
        f._bind("look.lut", lambda v: mx.setVisible(bool(v)))
        f.section("Desk mode", "Flattens a page, notebook or board into a straight top view")
        f.toggle("desk.enabled", "Desk mode")
        f.toggle("desk.auto", "Follow the page", "Turn off to hold the current position")
        f.toggle("desk.glare", "Even out light and glare")

    def page_sound(self, f):
        c = f.combo("sound.preset", "Preset", list(sound.PRESETS))
        c.activated.connect(lambda i: self.S.restore([("sound." + a, b) for a, b in sound.PRESETS[c.itemData(i)].items()]))
        self.c_mic = QComboBox()
        self.c_mic.setAccessibleName("Microphone")
        self.c_mic.setFixedWidth(190)
        self.c_mic.wheelEvent = lambda e: e.ignore()
        self.c_mic.activated.connect(self.pick_mic)
        f.combo("sound.mode", "Listen to", [("one", "One microphone"), ("auto", "Several, auto mix"), ("mix", "Several, all open"),
                                            ("follow", "Phone on camera")])
        one = f.row("Microphone", self.c_mic)
        hint = f.add(label("", dim=True))
        box = QWidget()
        self.mic_rows = QVBoxLayout(box)
        self.mic_rows.setContentsMargins(0, 2, 0, 4)
        self.mic_rows.setSpacing(8)
        f.add(box)
        self.mic_shown, self.mic_meters = None, {}
        self.same_box = QWidget()
        sh = QHBoxLayout(self.same_box)
        sh.setContentsMargins(0, 2, 0, 6)
        self.same_note = label("")
        self.same_note.setStyleSheet("color:%s" % T.WARNC)
        b = QPushButton("Use auto mix")
        b.clicked.connect(lambda: self.S.set("sound.mode", "auto"))
        sh.addWidget(self.same_note, 1)
        sh.addWidget(b)
        self.same_box.setVisible(False)
        f.add(self.same_box)
        self.c_spare = f.combo("sound.backup", "If it goes silent", [("phone", "Use another phone"), ("", "Do nothing")])

        def mode(v):
            one.setVisible(v == "one")
            box.setVisible(v in ("mix", "auto"))
            self.c_spare.parentWidget().setVisible(v != "follow")
            hint.setText({"one": "It stays the same when you change the camera angle.",
                          "auto": "Whoever speaks is heard and the others are turned down, so the room does not echo.",
                          "mix": "Every ticked microphone is heard all the time. Best when people sit far apart.",
                          "follow": "The sound changes with the camera angle."}[v])
        f._bind("sound.mode", mode)
        for k in ("sound.pc_mic", "sound.mic", "sound.phone", "sound.mode", "sound.mix"):
            f._bind(k, lambda _: self.fill_mics())
        f.toggle("sound.denoise", "Noise removal")
        a = f.slider("sound.gate", "Amount", 0, 100, "%")
        f._bind("sound.denoise", a.setVisible)
        f.slider("sound.gain", "Gain", -12, 24, " dB")
        f.section("Tone")
        f.toggle("sound.highpass", "Cut rumble")
        for k, n in (("low", "Warmth"), ("presence", "Clarity"), ("air", "Air")):
            f.slider("sound." + k, n, -12, 12, " dB")
        f.section("Level")
        f.toggle("sound.compressor", "Compressor")
        t = f.slider("sound.threshold", "Threshold", -50, -6, " dB")
        r = f.slider("sound.ratio", "Ratio", 1, 10, ":1", fmt=lambda x: "%d:1" % x)
        f._bind("sound.compressor", lambda v: (t.setVisible(v), r.setVisible(v)))
        f.toggle("sound.limiter", "Limiter", "Stops loud peaks from distorting")
        f.section("Lip sync")
        f.toggle("sound.delay_auto", "Match the picture")
        d = f.slider("sound.delay_ms", "Sound delay", 0, 500, " ms")
        f._bind("sound.delay_auto", lambda v: d.setVisible(not v))

    def page_scenes(self, f):
        if on_wayland():
            b = QPushButton("Choose screen or window")
            b.clicked.connect(self.engine.screen.choose)
            f.add(b)
            f.add(label("Your desktop asks what to share. Pick your monitor by name, not New Virtual Output, which is empty.", dim=True))
        else:
            f.combo("scene.monitor", "Screen", Screen.monitors())
        f.slider("scene.transition", "Cross-fade", 0, 1000, " ms")
        f.section("Change by itself", "Shows the screen while you work on it and your face while you talk")
        f.toggle("auto.on", "Automatic scenes", "Watches the screen for movement, never your keyboard. A scene you pick yourself stays for 20 seconds")
        w = [f.combo("auto.talk", "While I talk", ["Camera", "Side by side"]).parentWidget(),
             f.combo("auto.screen", "While I work", ["Picture in picture", "Side by side", "Screen"]).parentWidget(),
             f.slider("auto.hold", "Wait before changing back", 2, 15, " s")]
        f._bind("auto.on", lambda v: [x.setVisible(v) for x in w])
        f.section("Picture in picture")
        f.combo("scene.pip_pos", "Corner", [(p, p.capitalize().replace("-", " ")) for p in
                                            ("bottom-right", "bottom-left", "top-right", "top-left")])
        f.combo("scene.pip_shape", "Shape", [("rounded", "Rounded"), ("circle", "Circle"), ("square", "Square")])
        f.slider("scene.pip_size", "Size", 12, 50, "%")
        f.section("Side by side")
        f.slider("scene.split", "Screen share", 0, 100, "%")
        self.two_box = QWidget()
        tv = QVBoxLayout(self.two_box)
        tv.setContentsMargins(0, 0, 0, 0)
        tv.setSpacing(5)
        g = Form(self.S, tv, self.reg)
        g.keys = f.keys
        g.section("Two cameras", "For two phones: a face and a pair of hands, or two people")
        g.combo("scene.two", "Layout", [("split", "Next to each other"), ("corner", "One in the corner")])
        g.toggle("scene.two_swap", "Change places")
        f.add(self.two_box)
        f.section("Name tag")
        f.toggle("overlay.name_on", "Show name tag")
        f.text("overlay.name", "Name", "Your name")
        f.text("overlay.title", "Line below", "Role or topic")
        f.color("overlay.accent", "Accent")
        f.section("Logo")
        f.toggle("overlay.logo_on", "Show logo")
        f.file("overlay.logo", "Logo file", "Images (*.png *.webp *.jpg)")
        f.combo("overlay.logo_pos", "Corner", [("top-left", "Top left"), ("top-right", "Top right"),
                                               ("bottom-right", "Bottom right")])
        f.section("Timer")
        f.toggle("overlay.timer_on", "Show timer")
        f.combo("overlay.timer_mode", "Counts", [("up", "Up"), ("down", "Down")])
        m = f.slider("overlay.timer_min", "Length", 1, 90, " min")
        f._bind("overlay.timer_mode", lambda v: m.setVisible(v == "down"))
        f.section("Captions")
        f.toggle("overlay.captions", "Live captions", "Transcribed on this computer. The first use of a language downloads "
                                                      "its speech model, about 40 MB")
        f.combo("overlay.caption_lang", "Language", speech.choices(), "Also for the Editor")
        self.cap_note = f.add(label("", dim=True))

    def page_demo(self, f):
        f.section("Hide secrets", "Covers tokens, keys and addresses on the screen before anyone sees them. It can still "
                                  "miss things, so check recordings before you publish.")
        f.toggle("demo.redact", "Hide secrets on screen")
        f.toggle("demo.strict", "Strict", "Anything new stays covered until it has been checked")
        kinds = (("token", "Tokens and passwords"), ("ip", "IP addresses"), ("email", "Email addresses"),
                 ("card", "Card numbers"), ("key", "Private keys"))
        for k, n in kinds:
            c = Switch(n)

            def flip(on, k=k):
                self.S.set("demo.kinds", [x for x in self.S["demo"]["kinds"] if x != k] + ([k] if on else []))
            c.clicked.connect(flip)
            f._bind("demo.kinds", lambda v, c=c, k=k: c.setChecked(k in v))
            f.row(n, c)
        f.text("demo.custom", "Also hide", "client name, hostname")
        f.combo("demo.style", "Cover with", [("solid", "Solid block"), ("pixelate", "Pixels")],
                "A solid block cannot be reversed")
        self.scan_note = f.add(label("", dim=True))
        f.section("Always hide", "These stay covered even when reading the screen misses something")
        if on_wayland():
            f.add(label("On Wayland a program cannot know where other windows are. Share a single window instead of the whole screen, "
                        "or draw a box.", dim=True))
        else:
            w = QWidget()
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 4, 0, 4)
            self.c_apps = QComboBox()
            self.c_apps.setAccessibleName("Program to hide")
            self.c_apps.setPlaceholderText("Choose an open program")
            self.c_apps.setMinimumWidth(190)
            self.c_apps.showPopup = lambda: (self.fill_apps(), QComboBox.showPopup(self.c_apps))
            self.c_apps.setCurrentIndex(-1)
            self.c_apps.activated.connect(self.hide_app)
            h.addWidget(self.c_apps)
            h.addStretch()
            f.add(w)
            self.hide_rows = QVBoxLayout()
            f.L.addLayout(self.hide_rows)
            f._bind("demo.windows", self.fill_hidden)
        f.add(label("A box covers a fixed part of the screen.", dim=True))
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 4, 0, 4)
        a, self.b_boxes = QPushButton("Draw a box"), QPushButton("Remove all")
        a.clicked.connect(self.draw_box)
        self.b_boxes.clicked.connect(lambda: self.S.set("demo.boxes", []))
        f._bind("demo.boxes", lambda v: self.b_boxes.setEnabled(bool(v)))
        h.addWidget(a)
        h.addWidget(self.b_boxes)
        h.addStretch()
        f.add(w)
        f.section("Camera")
        f.toggle("demo.on_camera", "Hide readable text on camera", "Badges, papers and monitors behind you. Best effort: "
                                                                   "moving text can show briefly")
        f.section("Show your actions")
        f.toggle("demo.terminal", "Terminal mode", "Zooms to the command you type and shows it large. Reads the picture, never the "
                                                   "keyboard, so hidden passwords stay hidden")
        f.toggle("demo.zoom", "Zoom to the cursor", "Ctrl+Alt+Z")
        f.slider("demo.zoom_level", "Zoom level", 125, 400, "%")
        f.toggle("demo.click", "Ring on click")
        f.combo("demo.keys", "Keystrokes", [("off", "Off"), ("shortcuts", "Shortcuts only"), ("all", "Everything")])
        n = f.add(label("Everything includes passwords as you type them.", dim=True))
        f._bind("demo.keys", lambda v: n.setVisible(v == "all"))

    def page_prompter(self, f):
        f.combo("prompter.show", "Show on", [("phone", "Phone"), ("pc", "This PC"), ("both", "Both")])
        where = f.add(label("The PC prompter is hidden from screen recorders and calls. The prompter window says so once "
                        "Windows confirms it." if plat.WINDOWS else
                        "On KDE Plasma 6.6 or newer with Wayland, the PC prompter is hidden from screen recorders. "
                        "Elsewhere only FokalDesk's own picture leaves it out, so other recorders would show it.", dim=True))
        f._bind("prompter.show", lambda v: where.setVisible(v != "phone"))
        f.section("Script")
        t = QPlainTextEdit()
        t.setPlaceholderText("Paste or write your script")
        t.setMinimumHeight(240)
        t.setAccessibleName("Teleprompter script")
        f._bind("prompter.text", lambda v: t.setPlainText(v) if t.toPlainText() != v else None)
        self.ptimer = QTimer(self, singleShot=True, interval=400)
        self.ptimer.timeout.connect(lambda: self.S.set("prompter.text", t.toPlainText()))
        t.textChanged.connect(self.ptimer.start)
        f.add(t)
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 6, 0, 6)
        for n, c in (("Start", "start"), ("Pause", "pause"), ("Back to top", "top"), ("Hide", "hide")):
            b = QPushButton(n)
            b.setStyleSheet("padding:7px 10px")
            b.clicked.connect(lambda _, c=c: self.engine.do("prompter", c))
            h.addWidget(b)
        f.add(w)
        f.slider("prompter.speed", "Speed", 5, 120)
        f.slider("prompter.size", "Text size", 18, 72)
        f.toggle("prompter.mirror", "Mirror", "For a glass teleprompter")

    def page_record(self, f):
        f.section("What to record")
        f.toggle("record.program", "This picture", "Scenes, overlays and processed sound")
        f.toggle("record.vertical", "Vertical 9:16 as well", "A second file, laid out for reels")
        f.toggle("record.phone", "Clean copy on the phone", "Full quality, unaffected by Wi-Fi")
        c = f.combo("record.phone_res", "Phone quality", [("1080p", "1080p"), ("2160p", "4K")])
        f._bind("record.phone", c.parentWidget().setVisible)
        tr = f.toggle("record.tracks", "Each microphone as its own file", "WAV files next to the video, for evening out voices later")
        f._bind("sound.mode", lambda v: tr.setVisible(v in ("mix", "auto")))
        f.toggle("record.camera", "Camera as its own file", "Sharper face in reels made later in the Editor. Uses more processor and space")
        f.slider("record.quality", "Compression", 14, 30, fmt=lambda v: "Larger, sharper" if v < 18 else "Balanced" if v < 24 else "Smaller")
        f.section("Instant replay")
        f.toggle("record.replay", "Keep the last moments", "Save them with Ctrl+Alt+S. Keeps the camera open")
        r = f.slider("record.replay_s", "Length", 10, 120, " s")
        f._bind("record.replay", r.setVisible)
        f.L.addSpacing(10)
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        b, ed = QPushButton("Open folder"), QPushButton("Edit a recording")
        b.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(media_dir()))))
        ed.clicked.connect(lambda: self.show_page(self.stack.count()))
        h.addWidget(ed)
        h.addWidget(b)
        h.addStretch()
        f.add(w)
        f.section("Go live", "Sends this picture and sound straight to a streaming service")
        f.combo("live.service", "Service", [("youtube", "YouTube"), ("twitch", "Twitch"), ("custom", "Other server")])
        sv = f.text("live.server", "Server", "rtmp://")
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setFixedWidth(190)
        self.key.setAccessibleName("Stream key")
        self.key.editingFinished.connect(lambda: self.engine.stream_keys.set(self.S["live"]["service"], self.key.text()))
        f.row("Stream key", self.key)
        f.add(label("The key is kept in its own file on this computer.", dim=True))

        def service(v):
            sv.setVisible(v == "custom")
            self.key.setText(self.engine.stream_keys.get(v))
        f._bind("live.service", service)
        f.slider("live.kbps", "Bitrate", 1500, 12000, fmt=lambda v: "%.1f Mbps" % (v / 1000))
        self.b_live = QPushButton("Go live")
        self.b_live.setProperty("main", True)
        self.b_live.clicked.connect(self.ask_live)
        f.L.addSpacing(4)
        f.add(self.b_live)
        self.live_note = f.add(label("", dim=True))

    # -- setup page -----------------------------------------------------------
    def run_doctor(self):
        threading.Thread(target=lambda: self.bus.doctor.emit(doctor.checks()), daemon=True).start()

    @staticmethod
    def clear(lay):
        while lay.count():
            i = lay.takeAt(0)
            w = i.widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def show_doctor(self, r):
        self.clear(self.doc)
        for t, s, d, _ in r:
            col = {"ok": T.OKC, "warn": T.WARNC, "bad": T.RED}[s]
            sym = {"ok": "\u2713", "warn": "!", "bad": "\u2715"}[s]
            w = QLabel("<table cellspacing=0 cellpadding=0><tr><td width=20 style='color:%s;font-weight:700'>%s</td><td><b style="
                       "'font-weight:600'>%s</b><br><span style='color:%s;font-size:12px'>%s</span></td></tr></table>"
                       % (col, sym, t, T.DIM, d))
            w.setWordWrap(True)
            self.doc.addWidget(w)
        self.fixes = []
        for c in r:
            self.fixes += [x for x in c[3] if x not in self.fixes]
        self.b_fix.setVisible(bool(self.fixes))

    def copy_fix(self):
        if plat.WINDOWS:
            QApplication.clipboard().setText("\n".join(self.fixes))
            self.toast("Copied. Paste into Terminal or PowerShell")
            return
        QApplication.clipboard().setText("\n".join("sudo sh -c %s" % shlex.quote(c) for c in self.fixes))
        self.toast("Copied. Paste into a terminal, read them, then run. Or use: fokaldesk doctor --fix")

    def show_paired(self):
        self.clear(self.paired)
        ph = self.engine.pairs.phones
        if not ph:
            self.paired.addWidget(label("None yet", dim=True))
        for pid, p in ph.items():
            w = QWidget()
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 2, 0, 2)
            here = next((i for i in (0, 1) if self.engine.slot(i) and self.engine.slots[i] == pid), None)
            h.addWidget(label(p["name"] + ("" if here is None else "   <span style='color:%s'>Phone %d</span>" % (T.DIM, here + 1))), 1)
            b = QPushButton("Forget")
            b.clicked.connect(lambda _, i=pid: (self.engine.pairs.forget(i), self.show_paired()))
            h.addWidget(b)
            self.paired.addWidget(w)

    # -- actions --------------------------------------------------------------
    def ask_live(self):
        e = self.engine
        if e.live:
            e.do("live", "off")
            return
        self.engine.stream_keys.set(self.S["live"]["service"], self.key.text())
        screen = self.S["scene"]["current"] in ("Screen", "Picture in picture", "Side by side") or self.S["auto"]["on"]
        m = QMessageBox(self)
        m.setWindowTitle("Go live")
        m.setText("Start streaming to %s?" % NAMES[self.S["live"]["service"]])
        m.setInformativeText("Anyone who can watch your channel will see this picture and hear your microphone." + (
            "" if not screen else " Your screen is part of it, and Hide secrets is on." if self.S["demo"]["redact"] else
            " <b>Your screen is part of it, and Hide secrets is off.</b> You can turn it on under Demo."))
        yes = m.addButton("Go live", QMessageBox.AcceptRole)
        m.setDefaultButton(m.addButton("Not yet", QMessageBox.RejectRole))
        m.exec()
        if m.clickedButton() is yes:
            r = e.do("live", "on")
            if r != "ok":
                self.toast("Cannot go live: " + r, "error")

    def look_for_phones(self):
        """Every few seconds, in the background: a paired phone that appeared is connected."""
        def look():
            while not self.closing:
                e = self.engine
                if len(e.links) < min(2, len(e.pairs.phones)) and self.S["general"]["reconnect"] and not e.no_auto:
                    usb = [s for s, _ in transport.adb_devices()] if any((p.get("addr") or [""])[0] == "adb" for p in e.pairs.phones.values()) else ()
                    e.reconnect(self.discovery.found, usb)
                time.sleep(3)
        threading.Thread(target=look, daemon=True, name="reconnect").start()

    def start_sim(self):
        from ..sim import SimPhone
        if not self.sim:
            self.sim = SimPhone()
        self.engine.connect(("tcp", "127.0.0.1", self.sim.port))

    def draw_box(self):
        self.S.set("demo.zoom", False)
        self.engine.do("scene", "Screen")
        self.view.set_drawing(True)
        self.toast("Drag over the area to cover")

    def add_box(self, x0, y0, x1, y1):
        fr = self.engine.screen.frame
        O = self.S["output"]
        if fr is not None:   # undo the letterboxing of the Screen scene
            s = min(O["width"] / fr.shape[1], O["height"] / fr.shape[0])
            fw, fh = fr.shape[1] * s / O["width"], fr.shape[0] * s / O["height"]
            x0, x1 = ((v - (1 - fw) / 2) / fw for v in (x0, x1))
            y0, y1 = ((v - (1 - fh) / 2) / fh for v in (y0, y1))
        b = [min(max(v, 0), 1) for v in (x0, y0, x1, y1)]
        self.S.set("demo.boxes", self.S["demo"]["boxes"] + [b])

    def pick_phone(self, i):
        l = self.phones.itemData(i)
        if l in self.engine.links:
            self.engine.active = l
            self.refresh_caps()

    def ask_pair(self, code, name):
        """Runs on the link thread; waits for the person to compare codes."""
        done = {"e": threading.Event(), "ok": False}
        self.bus.pair.emit(code, name, done)
        done["e"].wait(85)
        return done["ok"]

    def on_pair(self, code, name, done):
        d = QDialog(self)
        d.setWindowTitle("Pair phone")
        v = QVBoxLayout(d)
        v.setContentsMargins(32, 26, 32, 24)
        v.setSpacing(12)
        v.addWidget(label("Does %s show this code?" % name, head=True))
        c = QLabel(code[:3] + " " + code[3:])
        c.setAlignment(Qt.AlignCenter)
        c.setStyleSheet("font-size:44px;font-weight:700;padding:14px 0")
        v.addWidget(c)
        v.addWidget(label("Matching codes mean nobody is in between. You only do this once per phone.", dim=True))
        h = QHBoxLayout()
        n, y = QPushButton("No, cancel"), QPushButton("Yes, it matches")
        y.setProperty("main", True)
        n.clicked.connect(d.reject)
        y.clicked.connect(d.accept)
        n.setAutoDefault(False)
        h.addWidget(n)
        h.addStretch()
        h.addWidget(y)
        v.addLayout(h)
        QTimer.singleShot(84000, d.reject)
        self.pair_dialog = d

        def finish(r):
            done["ok"] = r == QDialog.Accepted
            done["e"].set()
        d.finished.connect(finish)
        d.open()

    # -- updates --------------------------------------------------------------
    def on_log(self, lv, m):
        self.logbox.appendPlainText(time.strftime("%H:%M:%S  ") + m)
        self.toast(m, lv)

    def toast(self, m, lv="info"):
        self.status.setText(m)
        self.status.setStyleSheet("color:%s" % {"error": T.RED, "warn": T.WARNC}.get(lv, T.DIM))
        self.status_until = time.time() + 8

    def on_event(self, kind, d):
        if kind == "setting":
            k, v = d
            for f in self.reg.get(k, ()):
                f(v)
            if k == "output.height":
                self.S.set("output.width", v * 16 // 9)
            self.save_timer.start()
        elif kind == "plugins":
            self.fill_scenes()
            self.settings_page.fill_plugins()
        elif kind == "links":
            self.show_paired()
            self.fill_mics()
        elif kind == "midi":
            self.settings_page.learned(*d)
        elif kind == "mics":
            self.fill_mics()
        elif kind == "prompt":
            if self.prompter is None:
                self.prompter = Prompter(self.engine)
            self.prompter.do(d)
        elif kind == "link":
            if d[1] == "caps":
                self.refresh_caps()
            if d[1] == "connected":
                self.show_paired()
        self.refresh()

    def fill_mics(self):
        if not hasattr(self, "c_spare"):
            return
        c, S, src = self.c_mic, self.S["sound"], self.engine.router.sources()
        c.blockSignals(True)
        c.clear()
        if not any(p for p, _, _ in src):
            c.addItem("Phone: built-in", ("", ""))
        for p, d, n in src:
            c.addItem(n, (p, d))
        ph = next(iter(self.engine.router.plan()), "").partition("|")[2] if S["mode"] == "one" and not S["pc_mic"] else S["phone"]
        want = ("", S["pc_mic"]) if S["pc_mic"] else (ph, S["mic"])
        at = next((i for i in range(c.count()) if tuple(c.itemData(i)) == want),
                  next((i for i in range(c.count()) if c.itemData(i)[0] == ph and not S["pc_mic"]), 0))
        if S["backup"] not in ("", "phone") and S["backup"] not in [i for i, _ in self.engine.mics]:
            src = src + [("", S["backup"], "PC: not connected")]
        self.c_spare.fill([("phone", "Use another phone"), ("", "Do nothing")] + [(d, n) for p, d, n in src if not p])
        self.fill_mix(src)
        c.setCurrentIndex(at)
        c.setToolTip(c.itemText(at))
        c.view().setMinimumWidth(320)
        c.blockSignals(False)

    def pick_mic(self, i):
        phone, mic = self.c_mic.itemData(i)
        if phone or not mic:
            self.S.set("sound.phone", phone)
            self.S.set("sound.mic", mic)
        self.S.set("sound.pc_mic", "" if phone else mic)

    def fill_mix(self, src):
        """A row for every microphone: tick it, set its volume, see that it hears something."""
        mix = self.S["sound"]["mix"]
        at = lambda m: (m.get("phone", ""), m.get("device", ""))
        gone = [(p, d, "%s: not connected" % (self.engine.router.name(self.engine.router.key(p, d)) if p else "PC")) for p, d in map(at, mix)
                if (p, d) not in [(a, b) for a, b, _ in src]]
        rows = src + gone
        sig = (rows, [(at(m), m.get("mute")) for m in mix])
        if sig == self.mic_shown:       # only a volume moved
            return
        self.mic_shown, self.mic_meters = sig, {}
        self.clear(self.mic_rows)
        if not rows:
            self.mic_rows.addWidget(label("Connect a phone or plug in a microphone.", dim=True))
        for p, d, n in rows:
            m = next((m for m in mix if at(m) == (p, d)), None)
            w = QWidget()
            v = QVBoxLayout(w)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(4)
            h = QHBoxLayout()
            t = label(n)
            h.addWidget(t, 1)
            if m:
                b = QPushButton("Muted" if m.get("mute") else "Mute")
                b.setAccessibleName("Mute " + n)
                b.setStyleSheet("padding:3px 9px" + (";color:%s" % T.RED if m.get("mute") else ""))
                b.clicked.connect(lambda _=0, k=(p, d), on=not m.get("mute"): self.set_mix(k, mute=on))
                h.addWidget(b)
            s = Switch(n)
            s.setChecked(bool(m))
            s.clicked.connect(lambda on, k=(p, d): self.set_mix(k, on=on))
            h.addWidget(s)
            v.addLayout(h)
            if m:
                h = QHBoxLayout()
                sl, val = QSlider(Qt.Horizontal), QLabel("%+d dB" % m.get("volume", 0))
                sl.setAccessibleName("Volume of " + n)
                sl.setRange(-24, 12)
                sl.setValue(int(m.get("volume", 0)))
                sl.wheelEvent = lambda e: e.ignore()
                val.setProperty("dim", True)
                val.setFixedWidth(44)
                sl.valueChanged.connect(lambda x, k=(p, d), val=val: (val.setText("%+d dB" % x), self.set_mix(k, volume=x)))
                h.addWidget(sl, 1)
                h.addWidget(val)
                v.addLayout(h)
                lv = Meter()
                lv.setAccessibleName("Level of " + n)
                v.addWidget(lv)
                self.mic_meters[self.engine.router.key(p, d)] = lv
            self.mic_rows.addWidget(w)

    def set_mix(self, key, on=None, **change):
        phone, device = key
        mix = [dict(m) for m in self.S["sound"]["mix"]]
        if on is not None:       # a phone can only use one of its microphones at a time
            mix = [m for m in mix if (m.get("phone", ""), m.get("device", "")) != key and not (on and phone and m.get("phone") == phone)]
            if on:
                mix.append(dict(phone=phone, device=device, volume=0, mute=False))
        for m in mix:
            if (m.get("phone", ""), m.get("device", "")) == key:
                m.update(change)
        self.S.set("sound.mix", mix)

    # -- programs that are never shown --------------------------------------------
    def fill_apps(self):
        self.c_apps.clear()
        have = [a.lower() for a in self.S["demo"]["windows"]]
        for n in open_apps():
            if n.lower() not in have:
                self.c_apps.addItem(n)
        if not self.c_apps.count():
            self.c_apps.addItem("Open the program first")
            self.c_apps.model().item(0).setEnabled(False)

    def hide_app(self, i):
        n = self.c_apps.itemText(i)
        self.c_apps.setCurrentIndex(-1)
        self.S.set("demo.windows", self.S["demo"]["windows"] + [n])

    def fill_hidden(self, v):
        self.clear(self.hide_rows)
        for n in v:
            w = QWidget()
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 2, 0, 2)
            h.addWidget(label(n), 1)
            b = QPushButton("Show again")
            b.clicked.connect(lambda _=0, n=n: self.S.set("demo.windows", [x for x in self.S["demo"]["windows"] if x != n]))
            h.addWidget(b)
            self.hide_rows.addWidget(w)

    # -- new versions ----------------------------------------------------------------
    def look_for_updates(self, now=False):
        def go():
            while not self.closing:
                G = self.S["general"]
                if now or G["updates"] and not 0 <= time.time() - G["checked"] < updates.DAY:
                    try:
                        v = updates.look()
                        self.S.set("general.checked", int(time.time()))
                        self.bus.update.emit(v, now)
                    except OSError as e:
                        if now:
                            self.bus.log.emit("warn", "Could not ask GitHub: %s" % e)
                if now:
                    return
                for _ in range(600):
                    if self.closing:
                        return
                    time.sleep(3)
        threading.Thread(target=go, daemon=True, name="updates").start()

    def show_update(self, v, asked):
        self.new_version = v
        self.b_update.setVisible(bool(v))
        self.b_update.setText("Get version %s" % v)
        if v or asked:
            self.toast("FokalDesk %s is available" % v if v else "You have the newest version")

    def welcome(self):
        self.S.set("general.welcomed", True)
        self.welcome_box = Welcome(self, lambda: Connect(self).exec())
        self.welcome_box.open()

    def refresh_caps(self):
        l = self.engine.active
        cams = l.caps.get("cameras", []) if l else []
        self.c_lens.fill([(c["id"], c["label"]) for c in cams] or [("", "Default")])
        modes = l.caps.get("modes") if l else None
        names = {720: "720p", 1080: "1080p", 1440: "1440p", 2160: "4K"}
        ok = {m[0] for m in modes} if modes else set(names)
        if l and (l.caps.get("limits") or {}).get("height"):
            ok = {h for h in ok if h <= l.caps["limits"]["height"]} | {720}
        self.c_res.fill([(h, n) for h, n in names.items() if h in ok or h == self.S["stream"]["height"]])
        lim = (l.caps.get("limits") or {}) if l else {}
        self.plan_note.setText("This phone uses FokalDesk Free: %sp at %s fps, with automatic focus and exposure. Pro, on the phone, "
                               "unlocks the rest." % (lim.get("height"), lim.get("fps")) if lim.get("height") else "")
        self.plan_note.setVisible(bool(lim.get("height")))
        self.fill_mics()
        cur = next((c for c in cams if c["id"] == self.S["camera"]["lens"]), cams[0] if cams else None)
        if cur:
            self.r_zoom.set_range(*cur["zoom"])
            self.r_focus.set_range(0, cur["focus"] or 0.1)
            self.s_iso.slider.setRange(*cur["iso"])
            self.s_ev.slider.setRange(*cur["ev"])

    def refresh(self):
        e = self.engine
        l = e.active
        if [self.phones.itemData(i) for i in range(self.phones.count())] != e.links or \
                [self.phones.itemText(i) for i in range(self.phones.count())] != [x.name or "Connecting" for x in e.links]:
            self.phones.clear()
            for x in e.links:
                self.phones.addItem(x.name or "Connecting", x)
        if l in e.links:
            self.phones.setCurrentIndex(e.links.index(l))
        self.phones.setVisible(bool(e.links))
        self.fill_scenes()
        self.two_box.setVisible(len(e.links) > 1 or self.S["scene"]["current"] == "Two cameras")
        same = e.router.mixer.same if self.S["sound"]["mode"] == "mix" else None
        self.same_box.setVisible(bool(same))
        if same:
            self.same_note.setText("%s and %s hear the same voice, which can sound hollow." % tuple(e.router.name(k) for k in same))
        if sorted(self.engine.router.sources()) != getattr(self, "mic_have", None):
            self.mic_have = sorted(self.engine.router.sources())
            self.fill_mics()
        self.b_drop.setVisible(bool(e.links))
        self.b_conn.setText("Add a phone" if e.links else "Connect a phone")
        if l:
            s, p = l.status, []
            if l.state != "connected":
                p.append({"connecting": "Connecting", "reconnecting": "Reconnecting"}.get(l.state, l.state))
            elif l.streaming:
                p.append("%d fps   %d ms   %.0f Mbps" % (l.fps, l.latency_ms, l.mbps))
            else:
                p.append("Camera resting")
            if s:
                p.append("%d%%%s   %.0f °C" % (s.get("battery", 0), " charging" if s.get("charging") else "", s.get("temp", 0)))
                if s.get("thermal", 0) >= 3:
                    p.append("Phone is hot, quality reduced")
            self.info.setText("      ".join(p))
        else:
            self.info.setText("")
        who = sorted(e.camera_users | e.mic_users)
        air = ["Live on %s" % NAMES[self.S["live"]["service"]]] if e.live and e.live.state == "live" else []
        text = ", ".join(air + (["In use by %s" % ", ".join(who)] if who else []))
        self.live.setText("<span style='color:%s'>\u25cf</span> %s" % (T.RED, text) if text and not e.cut else "")
        self.b_cut.setText("Camera is cut" if e.cut else "Cut camera")
        self.style(self.b_cut, live=e.cut)
        m = self.S["sound"]["mute"]
        self.b_mute.setText("Muted" if m else "Mute")
        self.style(self.b_mute, live=m)
        rec = next((r for _, r in e.recs if r), None)
        self.b_rec.setText("Stop  %02d:%02d" % divmod(int(rec.seconds), 60) if rec else "Stop" if e.recs else "Record")
        self.style(self.b_rec, live=bool(e.recs), main=not e.recs)
        self.b_replay.setVisible(self.S["record"]["replay"])
        self.lut_note.setText(e.look.grade.error)
        self.lut_note.setVisible(bool(e.look.grade.error))
        self.cap_note.setText(e.captions.status if e.captions.status not in ("on", "off") else "")
        self.eye_note.setText(e.eyes.error)
        self.eye_note.setVisible(bool(e.eyes.error))
        self.settings_page.refresh()
        self.banner.sync()
        lv = e.live
        self.b_live.setText("End the live stream" if lv else "Go live")
        self.style(self.b_live, live=bool(lv), main=not lv)
        self.live_note.setVisible(bool(lv))
        if lv:
            self.live_note.setText({"connecting": "Connecting", "reconnecting": "Interrupted, trying again"}.get(
                lv.state, "On air for %d:%02d" % divmod(int(time.time() - (lv.since or time.time())), 60)) +
                (". %d frames dropped; a lower bitrate may help" % lv.dropped if lv.dropped > 30 else ""))
        r = e.redactor
        self.scan_note.setText(r.error or ("%d hidden now, last check took %d ms" % (r.hits, r.scan_ms) if r.enabled and r.scan_ms else ""))
        if time.time() > getattr(self, "status_until", 0):
            self.toast(e.screen.error or e.keys.error or self.hot.error or
                       ("Hotkeys taken by another app: " + ", ".join(self.hot.failed) if self.hot.failed else
                        ("Drawing takes %d ms per frame" % e.render_ms if e.links else "Connect a phone to begin")))

    @staticmethod
    def style(w, **p):
        if any(w.property(k) != v for k, v in p.items()):
            for k, v in p.items():
                w.setProperty(k, v)
            w.style().unpolish(w)
            w.style().polish(w)

    def tick(self):
        e = self.engine
        if e.program is not None and e.program_no != self.shown and self.isVisible() and not self.isMinimized():
            self.shown = e.program_no
            from ..look import monitor_assist
            tally = "rec" if e.recs else "live" if e.camera_users and not e.cut else ""
            self.view.show_frame(monitor_assist(e.program, self.S["monitor"]), tally)
        on = bool(e.pc_mic or any(l.streaming for l in e.links)) and not e.cut
        if self.mic_meters and self.stack.currentIndex() == 2 and self.isVisible():
            now = time.monotonic()
            for k, w in self.mic_meters.items():
                v = e.router.levels.get(k, -90) if on and now - e.router.heard.get(k, 0) < 0.6 else -90
                w.show_level(v, v, False)
        self.meter.show_level(e.voice.rms_db if on else -60, e.voice.peak_db if on else -60, on and e.voice.clipped > 0)

    def closeEvent(self, ev):
        e = self.engine
        busy = [n for n, on in (("recording", e.recs), ("live", e.live), ("used by an app", e.camera_users or e.mic_users), ("saving a video", self.editor.job.running)) if on]
        if busy and self.S["general"]["confirm"] and QMessageBox.question(
                self, "Quit FokalDesk", "FokalDesk is %s. Quit anyway?" % " and ".join(busy)) != QMessageBox.Yes:
            ev.ignore()
            return
        self.closing = True
        self.banner.close()
        self.editor.close_edit()
        if self.prompter:
            self.prompter.close()
        self.timer.stop()
        self.slow.stop()
        self.hot.stop()
        self.server.close()
        self.engine.stop()
        if self.sim:
            self.sim.close()
        self.discovery.stop()
        ev.accept()


def setup_app(argv):
    app = QApplication(argv)
    app.setApplicationName("FokalDesk")
    app.setDesktopFileName("fokaldesk")
    app.setWindowIcon(QIcon(str(ASSETS / "icon-256.png")))
    for w in ("Regular", "SemiBold", "Bold"):
        QFontDatabase.addApplicationFont(str(ASSETS / ("Inter-%s.ttf" % w)))
    QFontDatabase.addApplicationFont(str(ASSETS / "NotoHindi-Regular.ttf"))
    app.setStyleSheet(T.QSS)
    return app


def main(background=False):
    from ..control import send
    if send("status") is not None:
        print("FokalDesk is already running", file=sys.stderr)
        return 1
    app = setup_app(sys.argv)
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    w = Window()
    w.showMinimized() if background else w.show()
    if not background and not w.S["general"]["welcomed"]:
        if w.engine.pairs.phones:       # not new here
            w.S.set("general.welcomed", True)
        else:
            QTimer.singleShot(400, w.welcome)
    r = app.exec()
    return r
