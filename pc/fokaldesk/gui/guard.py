"""A small bar that stays on top and says who sees you, and when you talk while muted."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from .. import plat
from ..autoscene import SCREEN
from . import theme as T


def message(engine):
    """-> (text, urgent) or None."""
    e, G = engine, engine.S["guard"]
    if e.cut:
        return None
    if G["muted"] and e.muted_talk > 1.2 and e.mic_users:
        return "You are muted", True
    if not G["banner"]:
        return None
    if e.live:
        return ("Live on air" if e.live.state == "live" else "Live stream is reconnecting"), True
    cam, mic = set(e.camera_users), set(e.mic_users)
    if not cam and not mic:
        return None
    who = ", ".join(sorted(cam | mic))
    if cam and mic:
        return "%s sees and hears you" % who, True
    return ("%s sees you" if cam else "%s hears you") % who, True


class Banner(QWidget):
    def __init__(self, win):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.win, self.hidden = win, False
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowTitle("FokalDesk status")
        h = QHBoxLayout(self)
        h.setContentsMargins(34, 7, 8, 7)
        h.setSpacing(12)
        self.text = QLabel()
        self.text.setStyleSheet("font-weight:600")
        self.b = QPushButton("Cut")
        self.b.setToolTip("Closes the lens and mutes the microphone everywhere")
        self.b.setStyleSheet("padding:4px 12px")
        self.b.setFocusPolicy(Qt.NoFocus)
        self.b.clicked.connect(self.act)
        h.addWidget(self.text)
        h.addWidget(self.b)

    def act(self):
        self.win.engine.do("mute" if self.win.S["sound"]["mute"] and self.b.text() == "Unmute" else "cut")
        self.sync()

    def sync(self):
        e, m = self.win.engine, message(self.win.engine)
        # where recorders cannot be kept out, it must not end up in the picture you share
        shared = e.S["scene"]["current"] in SCREEN and not self.hidden
        if m is None or self.win.isActiveWindow() or shared and m[0] != "You are muted":
            if self.isVisible():
                self.hide()
            return
        self.text.setText(m[0])
        self.b.setText("Unmute" if m[0] == "You are muted" else "Cut")
        self.adjustSize()
        g = self.screen().availableGeometry()
        self.move(g.center().x() - self.width() // 2, g.top() + 10 if e.S["guard"]["corner"] == "top" else g.bottom() - self.height() - 10)
        if not self.isVisible():
            self.show()
            if plat.WINDOWS:
                from ..win_input import hide_from_capture
                self.hidden = hide_from_capture(int(self.winId()))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QColor(T.LINE))
        p.setBrush(QColor(T.BG))
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 8, 8)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.RED))
        p.drawEllipse(14, self.height() // 2 - 5, 10, 10)
