"""The first steps: phone, camera, microphone, screen."""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog, QHBoxLayout, QPushButton, QStackedWidget, QVBoxLayout, QWidget

from .. import doctor, plat
from ..screen import on_wayland
from . import theme as T
from .widgets import Form, Meter, Preview, label


class Welcome(QDialog):
    TITLES = ("Connect your phone", "Check the camera", "Check the microphone", "Show your screen", "Ready")

    def __init__(self, win, connect):
        super().__init__(win)
        self.win, self.e, self.S, self.connect_phone = win, win.engine, win.S, connect
        self.scene = self.S["scene"]["current"]
        self.setWindowTitle("Welcome to FokalDesk")
        self.setFixedSize(620, 560)
        v = QVBoxLayout(self)
        v.setContentsMargins(32, 26, 32, 24)
        v.setSpacing(12)
        self.step = label("", dim=True)
        self.title = label("", head=True)
        v.addWidget(self.step)
        v.addWidget(self.title)
        self.pages = QStackedWidget()
        v.addWidget(self.pages, 1)
        self.reg = {}
        for make in (self.phone, self.camera, self.mic, self.screen, self.ready):
            w = QWidget()
            p = QVBoxLayout(w)
            p.setContentsMargins(0, 4, 0, 0)
            p.setSpacing(12)
            make(p)
            self.pages.addWidget(w)
        h = QHBoxLayout()
        self.b_skip, self.b_back, self.b_next = QPushButton("Skip all"), QPushButton("Back"), QPushButton("Next")
        self.b_next.setProperty("main", True)
        self.b_skip.clicked.connect(self.reject)
        self.b_back.clicked.connect(lambda: self.go(self.pages.currentIndex() - 1))
        self.b_next.clicked.connect(lambda: self.go(self.pages.currentIndex() + 1))
        h.addWidget(self.b_skip)
        h.addStretch()
        h.addWidget(self.b_back)
        h.addWidget(self.b_next)
        v.addLayout(h)
        self.timer = QTimer(self, interval=60)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self.finished.connect(self.over)
        self.go(0)

    def over(self, _=0):
        self.timer.stop()
        for k, fs in self.reg.items():
            for f in fs:
                if f in self.win.reg.get(k, ()):
                    self.win.reg[k].remove(f)
        self.e.do("scene", self.scene)

    # -- pages ----------------------------------------------------------------------
    def phone(self, p):
        p.addWidget(label("1. Install FokalDesk on your Android phone and open it.<br>2. Put both on the same Wi-Fi, or plug in a USB cable.<br>"
                          "3. Press the button and choose your phone. Both show the same six digits, once."))
        b = QPushButton("Connect a phone")
        b.setProperty("main", True)
        b.clicked.connect(self.connect_phone)
        h = QHBoxLayout()
        h.addWidget(b)
        h.addStretch()
        p.addLayout(h)
        self.n_phone = label("", dim=True)
        p.addWidget(self.n_phone)
        p.addStretch()

    def camera(self, p):
        self.view = Preview()
        self.view.setMinimumSize(440, 250)
        p.addWidget(self.view, 1)
        p.addWidget(label("In Zoom, Meet or OBS, choose <b>FokalDesk Camera</b>. The lens opens only while something uses it."))
        self.n_camera = label("", dim=True)
        p.addWidget(self.n_camera)

    def form(self, p):
        """Rows here follow the settings too, until this window closes."""
        f = Form(self.S, p, self.reg)
        return f

    def mic(self, p):
        p.addWidget(label("Say a few words. The bar should move and stay out of the red."))
        self.meter = Meter()
        p.addWidget(self.meter)
        f = self.form(p)
        f.toggle("sound.denoise", "Noise removal", "Takes out fans, keyboards and traffic")
        f.slider("sound.gain", "Gain", -12, 24, " dB")
        self.n_mic = label("", dim=True)
        p.addWidget(self.n_mic)
        p.addStretch()

    def screen(self, p):
        self.view2 = Preview()
        self.view2.setMinimumSize(440, 230)
        p.addWidget(self.view2, 1)
        h = QHBoxLayout()
        b = QPushButton("Choose screen or window" if on_wayland() else "Show my screen")
        b.clicked.connect(self.show_screen)
        h.addWidget(b)
        h.addStretch()
        p.addLayout(h)
        f = self.form(p)
        f.toggle("demo.redact", "Hide secrets on screen", "Covers tokens, keys and addresses before anyone sees them. It can miss some")
        self.n_screen = label("", dim=True)
        p.addWidget(self.n_screen)

    def ready(self, p):
        p.addWidget(label("Choose scenes under the picture. <b>Cut camera</b> closes the lens and mutes everything at once.<br><br>"
                          "Every page on the left has a Reset button, so try things out."))
        self.form(p).toggle("general.updates", "Tell me about new versions", "Asks GitHub once a day. It sees your internet address and nothing else")
        p.addStretch()

    # -- moving on ----------------------------------------------------------------------
    def go(self, i):
        if i >= self.pages.count():
            self.accept()
            return
        i = max(i, 0)
        for k, fs in self.reg.items():       # start following the settings once the page is built
            have = self.win.reg.setdefault(k, [])
            have += [f for f in fs if f not in have]
        self.pages.setCurrentIndex(i)
        self.title.setText(self.TITLES[i])
        self.step.setText("Step %d of %d" % (i + 1, self.pages.count()))
        self.b_back.setVisible(i > 0)
        self.b_skip.setVisible(i < self.pages.count() - 1)
        self.b_next.setText("Start" if i == self.pages.count() - 1 else "Next")
        if i == 1:
            self.e.do("scene", "Camera")
            bad = [c for c in doctor.checks() if c[0] in ("FokalDesk Camera", "Camera driver installed") and c[1] != "ok"]
            self.n_camera.setText("Other apps cannot see the camera yet: %s Settings, Setup check shows how to fix it." % bad[0][2] if bad else
                                  "The virtual camera is installed.")
            self.n_camera.setStyleSheet("color:%s" % (T.WARNC if bad else T.DIM))

    def show_screen(self):
        if on_wayland():
            self.e.screen.choose()
        self.e.do("scene", "Picture in picture")

    def tick(self):
        e, i = self.e, self.pages.currentIndex()
        l = e.active
        if i == 0:
            on = l and l.state == "connected"
            self.n_phone.setText("Connected to %s" % l.name if on else "Waiting for your phone" if l else
                                 "No phone yet. You can go on and connect one later.")
            self.n_phone.setStyleSheet("color:%s" % (T.OKC if on else T.DIM))
        elif i in (1, 3) and e.program is not None:
            (self.view if i == 1 else self.view2).show_frame(e.program, "")
            if i == 3:
                self.n_screen.setText(e.screen.error)
        elif i == 2:
            on = any(x.streaming for x in e.links) or e.pc_mic
            self.meter.show_level(e.voice.rms_db if on else -60, e.voice.peak_db if on else -60, bool(on) and e.voice.clipped > 0)
            label_ = getattr(e.mic, "label", "") or "FokalDesk-Microphone"
            self.n_mic.setText(("In your app, choose %s as the microphone." % label_) if e.mic else
                               "Windows needs VB-CABLE before other apps can use this microphone. Settings, Setup check has the details." if plat.WINDOWS else
                               "The virtual microphone could not be created. See Settings, Setup check.")
