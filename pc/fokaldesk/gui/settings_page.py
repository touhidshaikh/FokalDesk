"""The Settings page: everything that is about the program rather than the picture."""

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence
from PySide6.QtWidgets import (QApplication, QButtonGroup, QComboBox, QDialog, QFileDialog, QGridLayout, QHBoxLayout, QPlainTextEdit, QPushButton,
                               QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from .. import __version__, controllers, doctor, plat, plugins, report, settings, updates
from ..look import ASSETS
from ..screen import on_wayland
from . import theme as T
from .widgets import Form, Switch, label

HOTKEYS = [("scene1", "Camera scene"), ("scene2", "Screen scene"), ("scene3", "Picture in picture"), ("scene4", "Side by side"), ("mute", "Mute"),
           ("record", "Record"), ("replay", "Save replay"), ("cut", "Cut camera"), ("zoom", "Zoom to the cursor"), ("mark", "Add a chapter mark"), ("terminal", "Terminal mode")]
ACT = {"scene1": "scene 1", "scene2": "scene 2", "scene3": "scene 3", "scene4": "scene 4"}


class KeyButton(QPushButton):
    """Click, then press the new combination."""

    def __init__(self, name, get, put):
        super().__init__()
        self.name, self.get, self.put, self.listening = name, get, put, False
        self.setMinimumWidth(150)
        self.setAccessibleName("Shortcut for " + name)
        self.clicked.connect(self.listen)
        self.show_()

    def show_(self):
        self.setText("Press keys, Esc to cancel" if self.listening else (self.get().replace("+", " + ").title() or "None"))

    def listen(self):
        self.listening = True
        self.setFocus()
        self.show_()

    def focusOutEvent(self, e):
        self.listening = False
        self.show_()
        super().focusOutEvent(e)

    def keyPressEvent(self, e):
        if not self.listening:
            return super().keyPressEvent(e)
        k, m = e.key(), e.modifiers()
        if k == Qt.Key_Escape:
            self.listening = False
        elif k in (Qt.Key_Backspace, Qt.Key_Delete):
            self.put("")
            self.listening = False
        elif k not in (Qt.Key_Control, Qt.Key_Alt, Qt.Key_Shift, Qt.Key_Meta, Qt.Key_AltGr):
            mods = [n for n, f in (("ctrl", Qt.ControlModifier), ("alt", Qt.AltModifier), ("shift", Qt.ShiftModifier), ("super", Qt.MetaModifier)) if m & f]
            key = QKeySequence(k).toString().lower()
            if len(key) == 1 and key.isascii() and key.isalnum() and [x for x in mods if x != "shift"]:
                self.put("+".join(mods + [key]))
                self.listening = False
        self.show_()


class SettingsPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.setObjectName("root")
        self.win, self.S, self.e = win, win.S, win.engine
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        side = QWidget(objectName="panel")
        side.setFixedWidth(180)
        sv = QVBoxLayout(side)
        sv.setContentsMargins(10, 16, 10, 16)
        sv.setSpacing(2)
        self.stack, self.names, g = QStackedWidget(), [], QButtonGroup(self)
        for i, (name, make, resets) in enumerate((("General", self.general, True), ("Privacy", self.privacy, True), ("Outputs", self.outputs, True),
                                                  ("Phones", self.phones, True), ("Apps", self.apps, False), ("Shortcuts", self.shortcuts, False),
                                                  ("Controllers", self.controllers, True), ("Plugins", self.plugins_, False),
                                                  ("Setup check", self.check, False), ("About", self.about, False))):
            b = QPushButton(name)
            b.setCheckable(True)
            b.setProperty("nav", True)
            b.clicked.connect(lambda _, n=i: self.stack.setCurrentIndex(n))
            g.addButton(b, i)
            sv.addWidget(b)
            self.names.append(name)
            page = QWidget(objectName="root")
            pv = QVBoxLayout(page)
            pv.setContentsMargins(36, 20, 36, 28)
            pv.setSpacing(7)
            f = Form(self.S, pv, win.reg)
            if resets:
                f.reset_button(label(name, head=True))
            else:
                f.add(label(name, head=True))
            make(f)
            pv.addStretch()
            page.setMaximumWidth(740)
            sc = QScrollArea()
            sc.setStyleSheet("QScrollArea{background:%s}" % T.BG)
            sc.setWidgetResizable(True)
            sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            sc.setWidget(page)
            self.stack.addWidget(sc)
        self.group = g
        g.button(0).setChecked(True)
        sv.addStretch()
        h.addWidget(side)
        h.addWidget(self.stack, 1)

    def open(self, name):
        i = self.names.index(name)
        self.group.button(i).setChecked(True)
        self.stack.setCurrentIndex(i)

    @staticmethod
    def buttons(f, *bs):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 4, 0, 4)
        r = []
        for text, go in bs:
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, go=go: go())
            h.addWidget(b)
            r.append(b)
        h.addStretch()
        f.add(w)
        return r

    # -- pages ------------------------------------------------------------------------
    def general(self, f):
        s = Switch("Start when I log in")
        s.setChecked(plat.autostart())

        def flip(on):
            try:
                s.setChecked(plat.autostart(on))
            except OSError as e:
                s.setChecked(not on)
                self.win.toast("Could not change it: %s" % e, "error")
        s.clicked.connect(flip)
        f.row("Start when I log in", s, "Starts minimised, with the camera closed")
        f.toggle("general.reconnect", "Connect to my phone by itself", "When a paired phone appears on Wi-Fi or USB")
        f.toggle("general.confirm", "Ask before quitting", "Only while you record, are live, or an app uses the camera")
        f.toggle("general.updates", "Tell me about new versions", "Asks GitHub once a day. It sees your internet address and nothing else")
        self.buttons(f, ("Look now", lambda: self.win.look_for_updates(True)), ("Show the first steps again", self.win.welcome))
        f.section("Recordings")
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        b, x = QPushButton("Change"), QPushButton("Use default")
        place = f.row("Save in", w)
        where = f.add(label("", dim=True))

        def pick():
            d = QFileDialog.getExistingDirectory(self, "Folder for recordings", str(settings.media_dir()))
            if d:
                self.S.set("general.folder", d)
        b.clicked.connect(pick)
        x.clicked.connect(lambda: self.S.set("general.folder", ""))
        h.addWidget(b)
        h.addWidget(x)

        def show(v):
            settings.folder[0] = v
            x.setVisible(bool(v))
            try:
                where.setText(str(settings.media_dir()))
            except OSError as e:
                where.setText("Cannot be used: %s" % e)
        f._bind("general.folder", show)
        place.setToolTip("Recordings, snapshots and replays")
        f.section("Back up settings", "One file with all settings. Pairing keys, stream keys and plugins are left out")
        self.buttons(f, ("Save to a file", self.backup), ("Load from a file", self.load))

    def privacy(self, f):
        f.section("While an app uses your camera or microphone")
        f.toggle("guard.banner", "Show who sees me", "A small bar on top of other windows, with a button that cuts the camera" + (
            "" if plat.WINDOWS else ". It hides while you share a screen, so viewers do not see it"))
        f.toggle("guard.muted", "Tell me when I talk while muted")
        f.combo("guard.corner", "Position", [("top", "Top of the screen"), ("bottom", "Bottom of the screen")],
                "On Wayland your desktop decides where it opens" if on_wayland() else "")
        f.section("Lens")
        f.toggle("output.ondemand", "Open the lens only when needed", "The camera rests unless an app, a recording or this preview uses it")
        p = Switch("Preview")
        p.setChecked(True)
        p.clicked.connect(lambda on: setattr(self.e, "preview_on", on))
        f.row("Keep the preview running", p, "Turn off to see on-demand mode work")
        f.section("Recordings")
        f.toggle("record.notes", "Save editor notes with recordings", "Scene changes, chapter marks and, if live captions are on, the words you said. "
                                                                 "A small file next to the video")
        f.section("What leaves this computer", "Nothing, unless you go live. The phone link is encrypted, and text recognition, captions and eye contact "
                                               "run here. FokalDesk goes online only for the speech model of a caption language, once, and to look "
                                               "for new versions if you turned that on.")

    def outputs(self, f):
        f.combo("output.height", "Resolution", [(720, "720p"), (1080, "1080p"), (1440, "1440p"), (2160, "4K")], "For apps, recordings and live streams")
        f.combo("output.fps", "Frame rate", [(24, "24 fps"), (30, "30 fps"), (60, "60 fps")])
        f.section("More outputs")
        f.toggle("output.clean", "Second camera without overlays", "Named FokalDesk Clean")
        f.toggle("output.phones", "A camera for each phone", "Named FokalDesk Phone 1 and 2. With your look, without scenes and overlays. "
                                                             "Use USB for at least one of the phones")
        n = f.add(label("The first time, run the FokalDesk installer again and tick the extra cameras." if plat.WINDOWS else
                        "The first time, the camera driver needs two more cameras: close every app that uses the camera, quit FokalDesk, "
                        "then run <b>fokaldesk doctor --fix</b> in a terminal.", dim=True))
        f._bind("output.phones", n.setVisible)
        sw = self.buttons(f, ("Swap Phone 1 and 2", self.e.swap))[0]
        f._bind("output.phones", sw.parentWidget().setVisible)
        f._bind("output.phones", lambda _: self.win.run_doctor() if hasattr(self.win, "doc") else None)
        if not plat.WINDOWS:
            f.toggle("output.pipewire", "PipeWire camera", "For apps that use the camera portal, such as Flatpaks")
            f.toggle("output.obs", "OBS source", "Picture and sound straight into OBS, without the virtual camera. Needs the FokalDesk plugin for OBS")
            n = f.add(label("The .deb package includes the plugin; otherwise run obs-plugin/build.sh install once. Restart OBS, then add the source FokalDesk.", dim=True))
            f._bind("output.obs", n.setVisible)

    def phones(self, f):
        f.section("Paired phones", "Forget a phone to make it pair again with a new code")
        self.win.paired = QVBoxLayout()
        f.L.addLayout(self.win.paired)
        self.win.show_paired()

    def apps(self, f):
        f.section("Different settings for each app", "While an app uses the camera or microphone, its settings apply. Afterwards yours come back")
        f.toggle("apps.on", "Change settings by app")
        if plat.WINDOWS:
            f.add(label("Windows only tells which app uses the microphone, so an app that uses the camera alone is not recognised.", dim=True))
        self.app_rows = QVBoxLayout()
        f.L.addLayout(self.app_rows)
        f._bind("apps.rules", self.fill_apps)
        f.section("Add an app")
        self.a_app = QComboBox()
        self.a_app.setEditable(True)
        self.a_app.setInsertPolicy(QComboBox.NoInsert)
        self.a_app.lineEdit().setPlaceholderText("zoom, obs, firefox")
        self.a_app.showPopup = lambda: (self.seen_apps(), QComboBox.showPopup(self.a_app))
        self.a_scene, self.a_bg, self.a_name = QComboBox(), QComboBox(), QComboBox()
        self.a_scene.showPopup = lambda: (self.scene_names(), QComboBox.showPopup(self.a_scene))
        self.scene_names()
        for c, opts in ((self.a_bg, (("Leave as it is", ""), ("Blur", "blur"), ("No blur or picture", "none"))),
                        (self.a_name, (("Leave as it is", None), ("Show", True), ("Hide", False)))):
            for t, v in opts:
                c.addItem(t, v)
        for t, c in (("App", self.a_app), ("Scene", self.a_scene), ("Background", self.a_bg), ("Name tag", self.a_name)):
            c.setFixedWidth(190)
            c.setAccessibleName(t)
            f.row(t, c)
        self.buttons(f, ("Add", self.add_app))

    def seen_apps(self):
        t = self.a_app.currentText()
        self.a_app.clear()
        self.a_app.addItems(sorted(self.e.seen_apps - {"an app"}) or ["zoom", "obs", "firefox", "chrome", "teams"])
        self.a_app.setCurrentText(t)

    def scene_names(self):
        now = self.a_scene.currentData()
        self.a_scene.clear()
        self.a_scene.addItem("Leave as it is", "")
        for n in self.e.scenes():
            self.a_scene.addItem(n, n)
        self.a_scene.setCurrentIndex(max(0, self.a_scene.findData(now)))

    def add_app(self):
        app = self.a_app.currentText().strip()
        r = dict(app=app, scene=self.a_scene.currentData(), background=self.a_bg.currentData(), name=self.a_name.currentData())
        if not app or not (r["scene"] or r["background"] or r["name"] is not None):
            self.win.toast("Choose an app and at least one setting", "warn")
            return
        self.S.set("apps.rules", [x for x in self.S["apps"]["rules"] if x.get("app", "").lower() != app.lower()] + [r])
        self.S.set("apps.on", True)
        self.a_app.setCurrentText("")

    def fill_apps(self, rules):
        self.win.clear(self.app_rows)
        for r in rules:
            what = [r.get("scene") or "", {"blur": "blurred background", "none": "plain background"}.get(r.get("background"), ""),
                    {True: "name tag", False: "no name tag"}.get(r.get("name"), "")]
            w = QWidget()
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 2, 0, 2)
            h.addWidget(label("%s   <span style='color:%s'>%s</span>" % (r.get("app", ""), T.DIM, ", ".join(filter(None, what)))), 1)
            b = QPushButton("Remove")
            b.clicked.connect(lambda _=0, r=r: self.S.set("apps.rules", [x for x in self.S["apps"]["rules"] if x != r]))
            h.addWidget(b)
            self.app_rows.addWidget(w)

    def shortcuts(self, f):
        if on_wayland():
            f.add(label("On Wayland only your desktop can catch global shortcuts. Add these commands in its shortcut settings.", dim=True))
            for k, n in HOTKEYS:
                cmd = "fokaldesk ctl " + ACT.get(k, k)
                b = QPushButton("Copy")
                b.clicked.connect(lambda _, c=cmd: (QApplication.clipboard().setText(c), self.win.toast("Copied: " + c)))
                f.row(n, b, cmd)
            return
        f.add(label("They work in every window. Click one, then press the new keys. Backspace removes it.", dim=True))
        bs = []
        for k, n in HOTKEYS:
            b = KeyButton(n, lambda k=k: self.S["hotkeys"][k], lambda v, k=k: self.set_key(k, v))
            f.row(n, b)
            f.reg.setdefault("hotkeys." + k, []).append(lambda _, b=b: b.show_())
            bs.append(b)
        self.buttons(f, ("Back to defaults", lambda: (self.S.reset(["hotkeys." + k for k, _ in HOTKEYS]), self.win.restart_hotkeys())))

    def set_key(self, k, v):
        other = next((o for o, n in HOTKEYS if o != k and v and self.S["hotkeys"][o] == v), None)
        if other:
            self.S.set("hotkeys." + other, "")
            self.win.toast("%s was taken from %s" % (v.replace("+", " + ").title(), dict(HOTKEYS)[other]), "warn")
        self.S.set("hotkeys." + k, v)
        self.win.restart_hotkeys()

    def controllers(self, f):
        f.section("MIDI", "Any controller with buttons, pads or knobs")
        f.toggle("controls.midi_on", "Use MIDI controllers")
        self.midi_note = f.add(label("", dim=True))
        self.midi_rows = QVBoxLayout()
        f.L.addLayout(self.midi_rows)
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 4, 0, 4)
        self.c_what = QComboBox()
        self.c_what.setAccessibleName("Action")
        for c, n in controllers.ACTIONS + [(k, n) for k, n, *_ in controllers.KNOBS]:
            self.c_what.addItem(n, c)
        self.b_learn = QPushButton("Add button or knob")
        self.b_learn.clicked.connect(self.learn)
        h.addWidget(self.c_what)
        h.addWidget(self.b_learn)
        h.addStretch()
        f.add(w)
        f._bind("controls.midi_on", w.setVisible)
        f._bind("controls.midi", lambda _: self.fill_midi())
        f.section("Stream Deck", "Choose what each key does. Mute, Record and Cut turn red while active")
        f.toggle("controls.deck_on", "Use a Stream Deck", "Close the Elgato software first; only one program can use it")
        self.deck_note = f.add(label("", dim=True))
        box = QWidget()
        g = QGridLayout(box)
        g.setContentsMargins(0, 4, 0, 4)
        g.setSpacing(6)
        boxes = []
        for i in range(15):
            c = QComboBox()
            c.setAccessibleName("Key %d" % (i + 1))
            c.setMinimumWidth(90)
            c.addItem("Empty", "")
            for a, n in controllers.ACTIONS:
                c.addItem(n, a)
            c.wheelEvent = lambda e: e.ignore()
            c.activated.connect(lambda _, i=i, c=c: self.set_deck(i, c.currentData()))
            g.addWidget(c, i // 5, i % 5)
            boxes.append(c)
        f.add(box)

        def show(v):
            for i, c in enumerate(boxes):
                c.setCurrentIndex(max(0, c.findData(v[i] if i < len(v) else "")))
        f._bind("controls.deck", show)
        f._bind("controls.deck_on", box.setVisible)

    def set_deck(self, i, cmd):
        v = (list(self.S["controls"]["deck"]) + [""] * 15)[:15]
        v[i] = cmd
        self.S.set("controls.deck", v)

    def fill_midi(self):
        self.win.clear(self.midi_rows)
        names = dict(controllers.ACTIONS + [(k, n) for k, n, *_ in controllers.KNOBS])
        for n, (kind, ch, num, what) in enumerate(self.S["controls"]["midi"]):
            w = QWidget()
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 2, 0, 2)
            h.addWidget(label("%s   <span style='color:%s'>%s %d, channel %d</span>" % (names.get(what, what), T.DIM, "Pad" if kind == "note" else "Control",
                                                                                    num, ch + 1)), 1)
            b = QPushButton("Remove")
            b.clicked.connect(lambda _, n=n: self.S.set("controls.midi", [x for i, x in enumerate(self.S["controls"]["midi"]) if i != n]))
            h.addWidget(b)
            self.midi_rows.addWidget(w)

    def learn(self):
        what = self.c_what.currentData()
        self.b_learn.setText("Press or turn it now")

        def got(kind, ch, n):       # called from the MIDI thread
            self.win.bus.event.emit("midi", (kind, ch, n, what))
        self.e.midimap.learn = got
        QTimer.singleShot(12000, self.unlearn)

    def unlearn(self):
        self.e.midimap.learn = None
        self.b_learn.setText("Add button or knob")

    def learned(self, kind, ch, n, what):
        self.unlearn()
        if what in [k[0] for k in controllers.KNOBS] and kind == "note":
            self.win.toast("That is a button. Choose an action for it, or turn a knob", "warn")
            return
        self.S.set("controls.midi", [x for x in self.S["controls"]["midi"] if tuple(x[:3]) != (kind, ch, n)] + [[kind, ch, n, what]])

    def plugins_(self, f):
        f.add(label("Small Python files that add scenes and effects. <b>A plugin can do anything you can do on this computer</b>, so turn on only "
                    "files you wrote or have read. FokalDesk turns one off again if its file changes.", dim=True))
        self.plug_rows = QVBoxLayout()
        self.plug_rows.setSpacing(6)
        f.L.addLayout(self.plug_rows)
        self.buttons(f, ("Open folder", self.plug_folder), ("Add an example", self.plug_example), ("Look again", self.plug_scan))
        self.fill_plugins()

    def fill_plugins(self):
        self.win.clear(self.plug_rows)
        P = self.e.plugins
        if not P.all:
            self.plug_rows.addWidget(label("No plugins yet", dim=True))
        for p in P.all:
            w = QWidget()
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 4, 0, 4)
            t = QVBoxLayout()
            t.setSpacing(1)
            t.addWidget(label(p.name))
            t.addWidget(label(p.error or p.path.name, dim=True))
            h.addLayout(t, 1)
            s = Switch(p.name)
            s.setChecked(p in P.on)
            s.clicked.connect(lambda on, p=p: self.set_plugin(p, on))
            h.addWidget(s)
            self.plug_rows.addWidget(w)

    def set_plugin(self, p, on):
        self.S.set("plugins.on", [x for x in self.S["plugins"]["on"] if x[0] != p.id] + ([[p.id, p.sha]] if on else []))
        self.win.fill_scenes()
        self.fill_plugins()

    def plug_folder(self):
        plugins.folder().mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(plugins.folder())))

    def plug_example(self):
        plugins.folder().mkdir(parents=True, exist_ok=True)
        f = plugins.folder() / "example.py"
        if not f.exists():
            f.write_text(plugins.EXAMPLE, encoding="utf-8")
        self.plug_scan()

    def plug_scan(self):
        self.e.plugins.scan(self.S["plugins"]["on"])
        self.win.fill_scenes()
        self.fill_plugins()

    def check(self, f):
        w = self.win
        w.doc = QVBoxLayout()
        w.doc.setSpacing(8)
        box = QWidget()
        box.setLayout(w.doc)
        w.doc.setContentsMargins(0, 0, 0, 0)
        f.add(box)
        w.b_fix = self.buttons(f, ("Check again", w.run_doctor), ("Copy fix commands", w.copy_fix))[1]
        f.section("Log", "Useful for a bug report. It never contains keys or passwords")
        w.logbox = QPlainTextEdit(readOnly=True)
        w.logbox.setMaximumBlockCount(400)
        w.logbox.setMinimumHeight(220)
        f.add(w.logbox)
        self.buttons(f, ("Copy log", lambda: (QApplication.clipboard().setText(w.logbox.toPlainText()), w.toast("Copied"))))
        w.run_doctor()

    def about(self, f):
        f.add(label("<b>FokalDesk %s</b><br>Your Android phone as a studio camera and microphone." % __version__))
        f.add(label("The PC app is free software under the GNU General Public License, version 3 or later. You may use, study, share and change it; "
                    "if you pass on a changed version, pass on its source too. It comes without warranty. The phone app, the FokalDesk name and the "
                    "logo are not covered by that licence.", dim=True))
        f.section("Something wrong?", "Collects the setup check, the log and technical settings, without names, addresses and keys. You read "
                                      "it first and send it yourself")
        self.buttons(f, ("Make a bug report", self.bug))
        f.section("Made with")
        f.add(label("FFmpeg, x264 and x265 through PyAV, Qt through PySide6, OpenCV, NumPy, SciPy, RapidOCR and ONNX Runtime, Vosk, MediaPipe models, "
                    "Softcam, and the Inter and Noto Sans typefaces. Their licences are in THIRD_PARTY.md.", dim=True))

    def bug(self):
        d = QDialog(self)
        d.setWindowTitle("Bug report")
        d.resize(720, 560)
        v = QVBoxLayout(d)
        v.setContentsMargins(24, 20, 24, 20)
        v.setSpacing(10)
        v.addWidget(label("Read it before you send it", head=True))
        v.addWidget(label("Names, addresses and keys are removed as far as they can be recognised. Delete anything else you would rather keep to "
                          "yourself. Reports on GitHub are public.", dim=True))
        t = QPlainTextEdit("Collecting")
        v.addWidget(t, 1)
        h = QHBoxLayout()
        a, b = QPushButton("Copy"), QPushButton("Copy and open GitHub")
        a.clicked.connect(lambda: (QApplication.clipboard().setText(t.toPlainText()), self.win.toast("Copied")))
        b.clicked.connect(lambda: (QApplication.clipboard().setText(t.toPlainText()), QDesktopServices.openUrl(QUrl(updates.ISSUES)),
                                   self.win.toast("Copied. Paste it into the report on GitHub")))
        b.setProperty("main", True)
        h.addStretch()
        h.addWidget(a)
        h.addWidget(b)
        v.addLayout(h)
        d.open()
        QTimer.singleShot(50, lambda: t.setPlainText(report.build(self.e, doctor.checks(), self.win.logbox.toPlainText())))
        self.bug_box, self.bug_text = d, t

    # -- backup -------------------------------------------------------------------------
    def backup(self):
        f, _ = QFileDialog.getSaveFileName(self, "Save settings", "FokalDesk settings.json", "Settings (*.json)")
        if f:
            settings.export(self.S, f)
            self.win.toast("Settings saved")

    def load(self):
        f, _ = QFileDialog.getOpenFileName(self, "Load settings", "", "Settings (*.json)")
        if f:
            try:
                settings.restore_from(self.S, f)
                self.win.restart_hotkeys()
                self.win.toast("Settings loaded")
            except (OSError, ValueError) as e:
                self.win.toast("Could not load: %s" % e, "error")

    def refresh(self):
        e, C = self.e, self.S["controls"]
        self.midi_note.setText("" if not C["midi_on"] else e.midi.error or ("%d connected" % e.midi.count if e.midi.count else "No controller found. Plug one in"))
        self.deck_note.setText(e.deck.error or ("Connected" if e.deck.decks else "") if C["deck_on"] else "")
        for n in (self.midi_note, self.deck_note):
            n.setVisible(bool(n.text()))
