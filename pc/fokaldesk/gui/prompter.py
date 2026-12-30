"""Teleprompter on the PC, kept out of recordings.

Linux has no common way for a window to hide from screen recorders. What FokalDesk does, by session:
- Wayland with KDE Plasma 6.6 or newer: asks KWin to exclude the window, and trusts it only after KWin confirms.
- Wayland otherwise: closes the prompter if it is on the monitor being shared, before that picture is used.
- X11: covers the prompter's area in FokalDesk's own picture.
On Windows, the system hides the window from every recorder (Windows 10 version 2004 or newer).
Otherwise other recorders can see it, and the window says so.
"""
import os, tempfile, threading, time

from PySide6.QtCore import QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QTextDocument, QTextOption
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from .. import plat
from ..screen import on_wayland
from . import theme as T
from .widgets import label

TITLE = "FokalDesk Prompter"

SCRIPT = """
function each(w) {
    if (!w || w.pid !== %d || String(w.caption).indexOf("%s") !== 0) return;
    w.keepAbove = true;
    var ok = false;
    if ("excludeFromCapture" in w) { w.excludeFromCapture = true; ok = w.excludeFromCapture === true; }
    callDBus("%s", "/prompter", "org.fokaldesk.Prompter", "Hidden", ok);
}
(workspace.windowList ? workspace.windowList() : workspace.clientList()).forEach(each);
"""


def hide_from_capture(done):
    """Runs in a thread. Calls done(True) only if KWin reports the window as excluded."""
    path, conn = None, None
    try:
        from jeepney import DBusAddress, MessageType, new_method_call
        from jeepney.io.blocking import open_dbus_connection
        conn = open_dbus_connection()
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(SCRIPT % (os.getpid(), TITLE, conn.unique_name))
            path = f.name
        api = DBusAddress("/Scripting", "org.kde.KWin", "org.kde.kwin.Scripting")
        name = "fokaldesk-prompter-%d" % time.monotonic_ns()
        r = conn.send_and_get_reply(new_method_call(api, "loadScript", "ss", (path, name)), timeout=4)
        if r.header.message_type == MessageType.error or r.body[0] < 0:
            return done(False)
        conn.send(new_method_call(api, "start"))
        end = time.time() + 3
        while time.time() < end:
            m = conn.receive(timeout=max(0.05, end - time.time()))
            if m.header.message_type == MessageType.method_call and m.body:
                done(bool(m.body[0]))
                conn.send_and_get_reply(new_method_call(api, "unloadScript", "s", (name,)), timeout=2)
                return
        done(False)
    except Exception:
        done(False)
    finally:
        if conn:
            conn.close()
        if path:
            os.unlink(path)


class Script(QWidget):
    def __init__(self, S):
        super().__init__()
        self.S, self.y, self.run, self.last = S, 0.0, False, 0.0
        self.key = self.doc = None
        self.timer = QTimer(self, interval=16)
        self.timer.timeout.connect(self.step)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("Script. Click to start or pause, scroll to move.")

    def play(self, on):
        self.run, self.last = on, time.monotonic()
        self.timer.start() if on else self.timer.stop()
        self.update()

    def layout_text(self):
        P = self.S["prompter"]
        key = (P["text"], P["size"], self.width())
        if key != self.key:
            if self.key and key[0] != self.key[0]:
                self.y = 0
            self.key = key
            self.doc = QTextDocument()
            f = QFont("Inter")
            f.setPixelSize(P["size"])
            f.setWeight(QFont.DemiBold)
            self.doc.setDefaultFont(f)
            o = QTextOption()
            o.setWrapMode(QTextOption.WordWrap)
            self.doc.setDefaultTextOption(o)
            self.doc.setDefaultStyleSheet("body{color:#ECEEF1}")
            self.doc.setPlainText(P["text"] or "Write your script on the Prompter page")
            self.doc.setTextWidth(max(50, self.width() - 56))

    def step(self):
        now = time.monotonic()
        P = self.S["prompter"]
        self.y += P["speed"] * (now - self.last) * P["size"] / 34
        self.last = now
        if self.doc and self.y > self.doc.size().height():
            self.play(False)
        self.update()

    def mousePressEvent(self, _):
        self.play(not self.run)

    def wheelEvent(self, e):
        self.y = max(0, self.y - e.angleDelta().y() / 2)
        self.update()

    def paintEvent(self, _):
        self.layout_text()
        from PySide6.QtGui import QAbstractTextDocumentLayout, QPalette
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(T.BG))
        if self.S["prompter"]["mirror"]:
            p.translate(self.width(), 0)
            p.scale(-1, 1)
        line = self.height() * 0.2
        p.fillRect(QRectF(0, line, 6, self.S["prompter"]["size"] * 1.2), QColor(T.RED))
        p.translate(28, line - self.y)
        c = QAbstractTextDocumentLayout.PaintContext()
        c.palette.setColor(QPalette.Text, QColor(T.TEXT))
        self.doc.documentLayout().draw(p, c)


class Prompter(QWidget):
    confirmed = Signal(bool)
    closed = Signal()

    def __init__(self, engine):
        super().__init__(None, Qt.Window | Qt.WindowStaysOnTopHint)
        self.e = engine
        self.setObjectName("root")
        self.setWindowTitle(TITLE)
        self.resize(720, 420)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        self.script = Script(engine.S)
        v.addWidget(self.script, 1)
        h = QHBoxLayout()
        h.setContentsMargins(12, 0, 12, 10)
        self.b_play = QPushButton("Start")
        self.b_play.clicked.connect(lambda: self.engine_do("pause" if self.script.run else "start"))
        top = QPushButton("Back to top")
        top.clicked.connect(lambda: self.engine_do("top"))
        self.note = label("", dim=True)
        h.addWidget(self.b_play)
        h.addWidget(top)
        h.addWidget(self.note, 1)
        v.addLayout(h)
        self.excluded, self.shown_at, self.gone_at = False, 0.0, 0.0
        self.trail, self.conflict = [], False
        self.confirmed.connect(self.on_confirmed)
        self.tick = QTimer(self, interval=60)
        self.tick.timeout.connect(self.check)
        engine.screen.guard, engine.screen.masks = self.guard, self.masks

    def engine_do(self, what):
        self.e.do("prompter", what)

    def do(self, what):
        if what == "hide":
            self.close()
            return
        if not self.isVisible():
            self.open()
        if what == "start":
            self.script.play(True)
        elif what == "pause":
            self.script.play(False)
        elif what == "top":
            self.script.y = 0
            self.script.update()

    def open(self):
        self.excluded, self.conflict = False, False
        self.shown_at = time.time()
        self.show()
        self.tick.start()
        self.say()
        if plat.WINDOWS:
            from ..win_input import hide_from_capture as hide
            self.on_confirmed(hide(int(self.winId())))
        elif on_wayland():
            QTimer.singleShot(400, lambda: threading.Thread(
                target=hide_from_capture, args=(self._report,), daemon=True).start())

    def _report(self, ok):
        try:
            self.confirmed.emit(ok)
        except RuntimeError:
            pass

    def on_confirmed(self, ok):
        self.excluded = ok and self.isVisible()
        self.say()

    def say(self):
        self.note.setText(
            "Hidden from screen recorders" if self.excluded else
            "Closes if you share this monitor in FokalDesk. Other recorders can see it" if on_wayland() else
            "Covered in FokalDesk's picture. Other recorders can see it")

    def check(self):
        """Runs on the GUI thread: records where the window is and gives way to a share."""
        self.b_play.setText("Pause" if self.script.run else "Start")
        now = time.time()
        g, d = self.frameGeometry(), self.devicePixelRatioF()
        self.trail = [t for t in self.trail if now - t[0] < 0.6] + [(now, QRect(g))]
        self.scale = d
        self.monitor = self.screen().geometry() if self.screen() else None
        if self.conflict:
            self.conflict = False
            self.close()
            self.e.log("The prompter was on the monitor you are sharing, so it closed. Move it to another monitor, share a "
                       "window instead, or show it on the phone", "warn")

    # -- called from the screen capture thread ---------------------------------
    def guard(self, kind, area):
        if kind == "window" or self.excluded:
            return True
        if not self.isVisible():
            return time.time() - self.gone_at > 0.5   # let frames that still show it pass
        m = getattr(self, "monitor", None)
        if area and m and kind == "monitor" and not m.intersects(QRect(*area)):
            return True
        if time.time() - self.shown_at < 4 and not self.conflict:
            return False                              # KWin may still confirm
        self.conflict = True
        return False

    def masks(self):
        now = time.time()
        if self.excluded:
            return []
        if not self.isVisible() and now - self.gone_at > 0.5:
            return []
        if self.isVisible() and now - self.shown_at < 0.5:
            return [(-99999, -99999, 99999, 99999)]   # its place is not settled yet: cover everything
        s, pad = getattr(self, "scale", 1), 14
        return [(int(r.left() * s) - pad, int(r.top() * s) - pad, int((r.right() + 1) * s) + pad, int((r.bottom() + 1) * s) + pad)
                for _, r in self.trail]

    def moveEvent(self, ev):
        self.trail.append((time.time(), QRect(self.frameGeometry())))
        super().moveEvent(ev)

    def closeEvent(self, ev):
        self.script.play(False)
        self.tick.stop()
        self.gone_at, self.excluded = time.time(), False
        self.closed.emit()
        ev.accept()
