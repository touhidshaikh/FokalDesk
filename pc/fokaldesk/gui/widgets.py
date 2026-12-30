import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QColorDialog, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSizePolicy, QSlider, QVBoxLayout, QWidget)

from . import theme as T


def label(text, **props):
    w = QLabel(text)
    w.setWordWrap(True)
    w.setIndent(0)
    for k, v in props.items():
        w.setProperty(k, v)
    return w


class Switch(QAbstractButton):
    def __init__(self, text=""):
        super().__init__()
        self.setCheckable(True)
        self.setAccessibleName(text)
        self.setFixedSize(38, 22)
        self.setCursor(Qt.PointingHandCursor)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.isChecked()
        p.setPen(QPen(QColor(T.TEXT if self.hasFocus() else (T.DIM if on else T.LINE)), 1))
        p.setBrush(QColor(T.TEXT if on else T.BG))
        p.drawRoundedRect(QRectF(1, 1, 36, 20), 10, 10)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.BG if on else T.DIM))
        p.drawEllipse(QPointF(27 if on else 11, 11), 6.5, 6.5)


class LensRing(QWidget):
    """A lens barrel seen from the front: the bezel and red index of the logo."""
    changed = Signal(float)

    def __init__(self, title, lo, hi, value, fmt):
        super().__init__()
        self.title, self.lo, self.hi, self.v, self.fmt = title, lo, hi, value, fmt
        self.setFixedSize(142, 162)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(title)
        self.setToolTip("Drag or scroll. Arrow keys work too.")
        self.setCursor(Qt.SizeVerCursor)
        self._y = None

    def set_range(self, lo, hi):
        self.lo, self.hi = lo, hi
        self.v = min(max(self.v, lo), hi)
        self.update()

    def set_value(self, v):
        self.v = min(max(float(v), self.lo), self.hi)
        self.update()

    def nudge(self, f):
        v = min(max(self.v + f * (self.hi - self.lo), self.lo), self.hi)
        if v != self.v:
            self.v = v
            self.update()
            self.changed.emit(v)

    def mousePressEvent(self, e):
        self._y = e.position().y()

    def mouseMoveEvent(self, e):
        if self._y is not None:
            self.nudge((self._y - e.position().y()) / 260)
            self._y = e.position().y()

    def mouseReleaseEvent(self, _):
        self._y = None

    def wheelEvent(self, e):
        self.nudge(e.angleDelta().y() / 120 * 0.02)
        e.accept()

    def keyPressEvent(self, e):
        d = {Qt.Key_Up: .01, Qt.Key_Right: .01, Qt.Key_Down: -.01, Qt.Key_Left: -.01, Qt.Key_PageUp: .1, Qt.Key_PageDown: -.1}
        self.nudge(d[e.key()]) if e.key() in d else super().keyPressEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c, R, on = QPointF(71, 71), 66, self.isEnabled()
        p.setPen(QPen(QColor(T.TEXT if self.hasFocus() else T.LINE), 3))
        p.drawEllipse(c, R, R)
        p.setPen(QPen(QColor(T.LINE), 1.5))
        p.drawEllipse(c, 45, 45)
        f = (self.v - self.lo) / max(self.hi - self.lo, 1e-6)
        turn = -f * 270 + 135          # the ring turns under a fixed index
        for i in range(55):
            a = math.radians(-90 - 135 + i * 5 + turn)
            big = i % 6 == 0 or i == 54
            q, r0 = QPointF(math.cos(a), math.sin(a)), 50 if big else 53
            p.setPen(QPen(QColor((T.TEXT if big else T.DIM) if on else T.LINE), 2 if big else 1.3))
            p.drawLine(c + q * r0, c + q * 60)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.RED if on else T.LINE))
        p.drawEllipse(QPointF(71, 71 - 56), 4, 4)
        p.setPen(QColor(T.TEXT if on else "#5F6875"))
        p.setFont(QFont("Inter", 13, QFont.DemiBold))
        p.drawText(QRectF(26, 50, 90, 42), Qt.AlignCenter, self.fmt(self.v) if on else "Auto")
        p.setPen(QColor(T.DIM))
        p.setFont(QFont("Inter", 9))
        p.drawText(QRectF(0, 142, 142, 18), Qt.AlignCenter, self.title)


class Meter(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(18)
        self.setMinimumWidth(120)
        self.rms = self.peak = -60.0
        self.clip = False
        self.setAccessibleName("Microphone level")

    def show_level(self, rms, peak, clip):
        self.rms, self.peak, self.clip = rms, peak, clip
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        n = (self.width() + 2) // 6
        on, pk = [int(np.clip((x + 54) / 54, 0, 1) * n) for x in (self.rms, self.peak)]
        for i in range(n):
            db = i / n * 54 - 54
            col = T.RED if db > -3 else T.WARNC if db > -12 else T.TEXT
            if self.clip and i >= n - 3:
                col = T.RED
            p.fillRect(i * 6, 4, 4, 10, QColor(col if i < on or i == pk - 1 or self.clip and i >= n - 3 else T.RAISED))


class Preview(QWidget):
    box_drawn = Signal(float, float, float, float)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(480, 270)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.img, self.tally, self.drawing = None, "", False
        self._a = self._b = None

    def show_frame(self, bgr, tally):
        self.keep = np.ascontiguousarray(bgr)
        h, w = bgr.shape[:2]
        self.img, self.tally = QImage(self.keep.data, w, h, w * 3, QImage.Format_BGR888), tally
        self.update()

    def rect_(self):
        w, h = (self.img.width(), self.img.height()) if self.img else (16, 9)
        s = min((self.width() - 6) / w, (self.height() - 6) / h)
        return QRectF((self.width() - w * s) / 2, (self.height() - h * s) / 2, w * s, h * s)

    def paintEvent(self, _):
        p = QPainter(self)
        r = self.rect_()
        if self.img:
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(r, self.img)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(T.RED if self.tally in ("live", "rec") else T.LINE), 3 if self.tally else 1))
        p.drawRect(r.adjusted(-1.5, -1.5, 1.5, 1.5))
        if self._a and self._b:
            p.setPen(QPen(QColor(T.TEXT), 1.5, Qt.DashLine))
            p.setBrush(QColor(22, 24, 29, 170))
            p.drawRect(QRectF(self._a, self._b).normalized())

    def set_drawing(self, on):
        self.drawing = on
        self.setCursor(Qt.CrossCursor if on else Qt.ArrowCursor)

    def mousePressEvent(self, e):
        if self.drawing:
            self._a = self._b = e.position()

    def mouseMoveEvent(self, e):
        if self._a:
            self._b = e.position()
            self.update()

    def mouseReleaseEvent(self, _):
        if self._a:
            r, q = self.rect_(), QRectF(self._a, self._b).normalized()
            self._a = self._b = None
            self.set_drawing(False)
            if q.width() > 6 and q.height() > 6:
                self.box_drawn.emit((q.left() - r.left()) / r.width(), (q.top() - r.top()) / r.height(),
                                    (q.right() - r.left()) / r.width(), (q.bottom() - r.top()) / r.height())
            self.update()


# Reset never throws away the script or what your desktop agreed to share
KEEP = {"prompter.text", "scene.current", "scene.screen_token"}


class Form:
    """Rows bound to settings keys, kept in step with hotkeys and the phone."""

    def __init__(self, settings, layout, registry):
        self.S, self.L, self.reg = settings, layout, registry
        self.keys = []             # everything on this page, for its Reset button

    def _bind(self, key, setter):
        self.reg.setdefault(key, []).append(setter)
        if key not in self.keys:
            self.keys.append(key)
        setter(self.S.get(key))

    def reset_button(self, title):
        """Title row with Reset, which turns into Undo for a while."""
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(title, 1)
        b = QPushButton("Reset")
        b.setToolTip("Put this page back to its defaults")
        t = QTimer(b, singleShot=True, interval=12000)
        old = []

        def done():
            old.clear()
            b.setText("Reset")
        t.timeout.connect(done)

        def go():
            if old:
                self.S.restore(list(old))
                t.stop()
                done()
            else:
                old[:] = self.S.reset([k for k in self.keys if k not in KEEP])
                b.setText("Undo")
                t.start()
        b.clicked.connect(go)
        h.addWidget(b)
        self.L.addWidget(w)
        return b

    def section(self, text, hint=""):
        self.L.addWidget(label(text, sect=True))
        if hint:
            self.L.addWidget(label(hint, dim=True))

    def add(self, w):
        self.L.addWidget(w)
        return w

    def row(self, text, w, hint=""):
        box = QWidget()
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 3, 0, 3)
        v = QVBoxLayout()
        v.setSpacing(1)
        v.addWidget(label(text))
        if hint:
            v.addWidget(label(hint, dim=True))
        h.addLayout(v, 1)
        h.addWidget(w)
        self.L.addWidget(box)
        return box

    def toggle(self, key, text, hint=""):
        s = Switch(text)
        s.clicked.connect(lambda on: self.S.set(key, on))
        self._bind(key, s.setChecked)
        return self.row(text, s, hint)

    def slider(self, key, text, lo, hi, unit="", scale=1, fmt=None):
        box = QWidget()
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 3, 0, 3)
        v.setSpacing(4)
        h = QHBoxLayout()
        val = QLabel()
        val.setProperty("dim", True)
        h.addWidget(QLabel(text))
        h.addStretch()
        h.addWidget(val)
        s = QSlider(Qt.Horizontal)
        s.setAccessibleName(text)
        s.setRange(int(lo * scale), int(hi * scale))
        s.wheelEvent = lambda e: e.ignore()      # let the panel scroll
        show = fmt or (lambda x: ("%+d" if lo < 0 else "%d") % x + unit)

        def put(x):
            s.blockSignals(True)
            s.setValue(round(x * scale))
            s.blockSignals(False)
            val.setText(show(x))

        def moved(n):
            x = n / scale if scale != 1 else n
            val.setText(show(x))
            self.S.set(key, x)
        s.valueChanged.connect(moved)
        v.addLayout(h)
        v.addWidget(s)
        self._bind(key, put)
        self.L.addWidget(box)
        box.slider = s
        return box

    def combo(self, key, text, options, hint=""):
        """options: [(value, label)] or [value]"""
        c = QComboBox()
        c.setAccessibleName(text)
        c.wheelEvent = lambda e: e.ignore()
        c.setMinimumWidth(150)
        c.setMaximumWidth(190)

        def fill(opts):
            c.blockSignals(True)
            c.clear()
            for o in opts:
                val, name = o if isinstance(o, tuple) else (o, str(o))
                c.addItem(name, val)
            put(self.S.get(key))
            c.blockSignals(False)

        def put(x):
            i = c.findData(x)
            c.blockSignals(True)
            c.setCurrentIndex(max(i, 0))
            c.blockSignals(False)
        fill(options)
        c.activated.connect(lambda i: self.S.set(key, c.itemData(i)))
        self._bind(key, put)
        c.fill = fill
        self.row(text, c, hint)
        return c

    def text(self, key, text, placeholder=""):
        e = QLineEdit()
        e.setPlaceholderText(placeholder)
        e.setAccessibleName(text)
        e.setFixedWidth(190)
        e.textEdited.connect(lambda t: self.S.set(key, t))
        self._bind(key, lambda t: e.setText(t) if e.text() != t else None)
        return self.row(text, e)

    def color(self, key, text):
        b = QPushButton()
        b.setAccessibleName(text)
        b.setFixedSize(56, 26)
        self._bind(key, lambda c: b.setStyleSheet("background:%s;border:1px solid %s;" % (c, T.LINE)))

        def pick():
            c = QColorDialog.getColor(QColor(self.S.get(key)), b.window(), text)
            if c.isValid():
                self.S.set(key, c.name())
        b.clicked.connect(pick)
        return self.row(text, b)

    def file(self, key, text, filt):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        b, x = QPushButton("Choose"), QPushButton("Clear")

        def pick():
            f, _ = QFileDialog.getOpenFileName(b.window(), text, "", filt)
            if f:
                self.S.set(key, f)

        def put(f):
            b.setText(f.split("/")[-1][-16:] if f else "Choose")
            b.setToolTip(f)
            x.setVisible(bool(f))
        b.clicked.connect(pick)
        x.clicked.connect(lambda: self.S.set(key, ""))
        h.addWidget(b)
        h.addWidget(x)
        self._bind(key, put)
        return self.row(text, w)
