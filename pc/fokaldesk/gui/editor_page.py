"""The Editor page: trim, reel, secret check, captions, chapters, export."""
import time
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPainter, QPen
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFileDialog, QHBoxLayout, QListWidget, QListWidgetItem, QPlainTextEdit,
                               QProgressBar, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from .. import editor
from ..settings import media_dir
from . import theme as T
from .player import Player
from .widgets import Preview, Switch, label

FILES = "Videos (*.mp4 *.mkv *.mov *.webm *.m4v)"


def clock(t):
    return "%d:%04.1f" % (int(t) // 60, t % 60)


class Timeline(QWidget):
    seek = Signal(float)
    trimmed = Signal()

    def __init__(self):
        super().__init__()
        self.setFixedHeight(64)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Timeline. Left and right arrows move; I and O set the start and end")
        self.setMouseTracking(True)
        self.edit, self.t, self.grab = None, 0.0, None

    def x(self, t):
        return 10 + (self.width() - 20) * t / max(self.edit.length, 0.01)

    def at(self, x):
        return min(max((x - 10) / max(self.width() - 20, 1), 0), 1) * self.edit.length

    def paintEvent(self, _):
        p = QPainter(self)
        if not self.edit:
            return
        p.setRenderHint(QPainter.Antialiasing)
        e, x0, x1 = self.edit, self.x(self.edit.start), self.x(self.edit.end)
        p.fillRect(QRectF(10, 12, self.width() - 20, 36), QColor(T.RAISED))
        tones = {"Camera": "#5B6675", "Screen": "#3F4854", "Picture in picture": "#4C5664", "Side by side": "#4C5664", "Break": "#2C313A"}
        sc = e.notes["scenes"]
        p.setFont(QFont("Inter", 8))
        for i, s in enumerate(sc):
            a, b = self.x(min(s["t"], e.length)), self.x(sc[i + 1]["t"] if i + 1 < len(sc) else e.length)
            p.fillRect(QRectF(a, 12, max(1, b - a - 1), 36), QColor(tones.get(s["scene"], "#4C5664")))
            if b - a > 74:
                p.setPen(QColor("#D3D8DF"))
                p.drawText(QRectF(a + 7, 12, b - a - 10, 36), Qt.AlignVCenter | Qt.AlignLeft, s["scene"])
        shade = QColor(22, 24, 29, 190)
        p.fillRect(QRectF(10, 12, x0 - 10, 36), shade)
        p.fillRect(QRectF(x1, 12, self.width() - 10 - x1, 36), shade)
        p.setPen(Qt.NoPen)
        for f in e.findings:      # where something is hidden
            a, b = self.x(f["t0"]), self.x(min(f["t1"], e.length))
            p.setBrush(QColor(T.RED if f["on"] else T.DIM))
            p.drawRect(QRectF(a, 51, max(3, b - a), 4))
        p.setPen(QPen(QColor(T.TEXT), 2))
        p.setBrush(Qt.NoBrush)
        p.drawRect(QRectF(x0, 12, x1 - x0, 36))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(T.TEXT))
        for x in (x0, x1):
            p.drawRoundedRect(QRectF(x - 5, 8, 10, 44), 3, 3)
        x = self.x(self.t)
        p.setBrush(QColor(T.RED))
        p.drawRect(QRectF(x - 1, 4, 2, 54))
        p.drawEllipse(QRectF(x - 5, 0, 10, 10))

    def mousePressEvent(self, ev):
        if not self.edit:
            return
        x = ev.position().x()
        d0, d1 = abs(x - self.x(self.edit.start)), abs(x - self.x(self.edit.end))
        self.grab = ("start" if d0 <= d1 else "end") if min(d0, d1) < 9 and ev.position().y() > 10 else "head"
        self.mouseMoveEvent(ev)

    def mouseMoveEvent(self, ev):
        if not self.edit:
            return
        x = ev.position().x()
        if self.grab is None:
            near = min(abs(x - self.x(self.edit.start)), abs(x - self.x(self.edit.end))) < 9
            self.setCursor(Qt.SizeHorCursor if near else Qt.PointingHandCursor)
            return
        t = self.at(x)
        if self.grab == "start":
            self.edit.start = t = min(t, self.edit.end - 0.5)
            self.trimmed.emit()
        elif self.grab == "end":
            self.edit.end = t = max(t, self.edit.start + 0.5)
            self.trimmed.emit()
        self.seek.emit(t)
        self.update()

    def mouseReleaseEvent(self, _):
        self.grab = None

    def keyPressEvent(self, ev):
        k = ev.key()
        if self.edit and k in (Qt.Key_Left, Qt.Key_Right):
            self.seek.emit(self.t + (-1 if k == Qt.Key_Left else 1) * (5 if ev.modifiers() & Qt.ShiftModifier else 0.2))
        elif self.edit and k in (Qt.Key_I, Qt.Key_O):
            self.set_edge("start" if k == Qt.Key_I else "end")
        else:
            super().keyPressEvent(ev)

    def set_edge(self, which):
        e = self.edit
        if which == "start":
            e.start = max(0.0, min(self.t, e.end - 0.5))
        else:
            e.end = min(e.length, max(self.t, e.start + 0.5))
        self.trimmed.emit()
        self.update()


class EditorPage(QWidget):
    done = Signal(str, object, object)

    def __init__(self, win):
        super().__init__()
        self.setObjectName("root")
        self.win, self.S, self.edit, self.player, self.job = win, win.S, None, None, editor.Job()
        self.drawing, self.saved = "", None
        self.done.connect(self.on_done)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        v.addWidget(self.stack)
        self.stack.addWidget(self.start_page())
        self.stack.addWidget(self.work_page())
        self.timer = QTimer(self, interval=300)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    # -- choosing a recording ---------------------------------------------------
    def start_page(self):
        w = QWidget(objectName="root")
        v = QVBoxLayout(w)
        v.setContentsMargins(36, 24, 36, 24)
        v.setSpacing(10)
        h = QHBoxLayout()
        h.addWidget(label("Editor", head=True), 1)
        b = QPushButton("Open another video")
        b.clicked.connect(self.choose)
        h.addWidget(b)
        v.addLayout(h)
        v.addWidget(label("Trim, make a reel, add captions, and check for secrets before you publish. The original is always kept.", dim=True))
        self.recent = QListWidget()
        self.recent.setAccessibleName("Recent recordings")
        self.recent.itemActivated.connect(lambda i: self.open(i.data(Qt.UserRole)))
        self.recent.itemClicked.connect(lambda i: self.open(i.data(Qt.UserRole)))
        v.addWidget(self.recent, 1)
        self.empty = label("Your recordings will appear here. Press Record in the studio, or open any video.", dim=True)
        v.addWidget(self.empty)
        return w

    def showEvent(self, ev):
        super().showEvent(ev)
        self.fill_recent()

    def fill_recent(self):
        self.recent.clear()
        files = sorted((f for f in media_dir().glob("*.mp4") if not f.name.endswith((" camera.mp4", ".part.mp4"))),
                       key=lambda f: f.stat().st_mtime, reverse=True)[:40]
        for f in files:
            s = f.stat()
            i = QListWidgetItem("%s\n%s, %.0f MB" % (f.stem, time.strftime("%d %b %Y, %H:%M", time.localtime(s.st_mtime)), s.st_size / 1e6))
            i.setData(Qt.UserRole, str(f))
            self.recent.addItem(i)
        self.recent.setVisible(bool(files))
        self.empty.setVisible(not files)

    def choose(self):
        f, _ = QFileDialog.getOpenFileName(self, "Open a video", str(media_dir()), FILES)
        if f:
            self.open(f)

    def open(self, path):
        self.close_edit()
        try:
            self.edit = editor.Edit(path)
        except Exception as e:
            self.win.toast("Could not open %s: %s" % (Path(path).name, e), "error")
            return
        self.saved = None
        self.player = Player(self.edit)
        self.player.frame.connect(self.on_frame)
        self.player.stopped.connect(lambda: self.b_play.setText("Play"))
        self.line.edit, self.line.t = self.edit, 0.0
        self.name.setText(self.edit.path.stem)
        self.chap.setPlainText("")
        self.b_wide.setChecked(True)
        self.b_burn.setChecked(self.edit.burn)
        self.fill_findings()
        self.fill_cues()
        self.sync()
        self.stack.setCurrentIndex(1)
        self.player.show(0.0)

    def close_edit(self):
        self.job.stop()
        if self.player:
            self.player.close()
        self.player = self.edit = None

    def back(self):
        self.close_edit()
        self.fill_recent()
        self.stack.setCurrentIndex(0)

    # -- the working page ---------------------------------------------------------
    def work_page(self):
        w = QWidget(objectName="root")
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        left = QVBoxLayout()
        left.setContentsMargins(20, 8, 20, 16)
        left.setSpacing(10)
        top = QHBoxLayout()
        b = QPushButton("All recordings")
        b.clicked.connect(self.back)
        self.name = label("")
        self.name.setStyleSheet("font-weight:600")
        top.addWidget(b)
        top.addSpacing(8)
        top.addWidget(self.name, 1)
        left.addLayout(top)
        self.view = Preview()
        self.view.setMinimumSize(320, 180)
        self.view.box_drawn.connect(self.on_box)
        left.addWidget(self.view, 1)
        self.line = Timeline()
        self.line.seek.connect(self.seek)
        self.line.trimmed.connect(self.sync)
        left.addWidget(self.line)
        bar = QHBoxLayout()
        self.b_play = QPushButton("Play")
        self.b_play.setProperty("main", True)
        self.b_play.setMinimumWidth(84)
        self.b_play.clicked.connect(self.toggle)
        bar.addWidget(self.b_play)
        self.time = label("")
        bar.addWidget(self.time, 1)
        for text, which, key in (("Start here", "start", "I"), ("End here", "end", "O")):
            b = QPushButton(text)
            b.setToolTip("Key: " + key)
            b.clicked.connect(lambda _, x=which: self.line.set_edge(x))
            bar.addWidget(b)
        left.addLayout(bar)
        h.addLayout(left, 1)

        page = QWidget(objectName="page")
        v = QVBoxLayout(page)
        v.setContentsMargins(20, 14, 20, 20)
        v.setSpacing(7)
        self.side(v)
        v.addStretch()
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sc.setWidget(page)
        col = QWidget(objectName="panel")
        col.setFixedWidth(372)
        cv = QVBoxLayout(col)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(0)
        cv.addWidget(sc, 1)
        cv.addWidget(self.export_bar())
        h.addWidget(col)
        return w

    def side(self, v):
        def pair(*bs):
            h = QHBoxLayout()
            h.setSpacing(8)
            for b in bs:
                h.addWidget(b)
            h.addStretch()
            v.addLayout(h)

        def switch(text, go, hint=""):
            s, h, t = Switch(text), QHBoxLayout(), QVBoxLayout()
            t.setSpacing(1)
            t.addWidget(label(text))
            if hint:
                t.addWidget(label(hint, dim=True))
            h.addLayout(t, 1)
            h.addWidget(s)
            v.addLayout(h)
            s.clicked.connect(go)
            return s
        v.addWidget(label("Shape", sect=True))
        self.b_wide, self.b_reel = QPushButton("As recorded"), QPushButton("Reel, 9:16")
        g = QButtonGroup(self)
        for b, name in ((self.b_wide, "wide"), (self.b_reel, "reel")):
            b.setCheckable(True)
            b.setProperty("nav", True)
            b.clicked.connect(lambda _, n=name: self.set_layout(n))
            g.addButton(b)
        self.shapes = g
        pair(self.b_wide, self.b_reel)
        self.reel_note = label("", dim=True)
        v.addWidget(self.reel_note)
        self.b_face, self.b_noface = QPushButton("Mark the face"), QPushButton("Clear")
        self.b_face.clicked.connect(lambda: self.draw("face", "Drag around the face in the picture"))
        self.b_noface.clicked.connect(self.clear_face)
        pair(self.b_face, self.b_noface)

        v.addWidget(label("Secrets", sect=True))
        self.sec_note = label("", dim=True)
        v.addWidget(self.sec_note)
        self.b_scan, self.b_hand = QPushButton("Check for secrets"), QPushButton("Cover by hand")
        self.b_scan.clicked.connect(self.scan)
        self.b_hand.clicked.connect(lambda: self.draw("cover", "Drag over the area to cover, from here to the end of the selection"))
        pair(self.b_scan, self.b_hand)
        self.finds = QListWidget()
        self.finds.setAccessibleName("Things to cover")
        self.finds.setStyleSheet("QListWidget::item{padding:6px}")
        self.finds.itemChanged.connect(self.find_changed)
        self.finds.itemClicked.connect(lambda i: self.seek(self.edit.findings[i.data(Qt.UserRole)]["boxes"][0][0]))
        v.addWidget(self.finds)
        self.b_pixel = switch("Pixels instead of a block", self.set_style, "A solid block cannot be reversed")

        v.addWidget(label("Captions", sect=True))
        self.cap_note = label("", dim=True)
        v.addWidget(self.cap_note)
        self.b_words, self.b_srt = QPushButton("Write captions"), QPushButton("Save as SRT")
        self.b_words.clicked.connect(self.transcribe)
        self.b_srt.clicked.connect(self.save_srt)
        pair(self.b_words, self.b_srt)
        self.b_burn = switch("Show them in the video", self.set_burn)
        self.cues = QListWidget()
        self.cues.setAccessibleName("Captions. Double-click to correct one")
        self.cues.setStyleSheet("QListWidget::item{padding:5px}")
        self.cues.setFixedHeight(170)
        self.cues.itemChanged.connect(self.cue_changed)
        self.cues.itemClicked.connect(lambda i: self.seek(self.edit.cues[i.data(Qt.UserRole)]["t0"]))
        v.addWidget(self.cues)

        v.addWidget(label("Chapters", sect=True))
        self.chap_note = label("", dim=True)
        v.addWidget(self.chap_note)
        self.b_chap, copy = QPushButton("Suggest chapters"), QPushButton("Copy")
        self.b_chap.clicked.connect(self.chapters)
        copy.clicked.connect(lambda: (QApplication.clipboard().setText(self.chap.toPlainText()), self.win.toast("Copied. Paste into the YouTube description")))
        self.b_copy = copy
        pair(self.b_chap, copy)
        self.chap = QPlainTextEdit()
        self.chap.setAccessibleName("Chapters")
        self.chap.setFixedHeight(110)
        self.chap.textChanged.connect(self.sync)
        v.addWidget(self.chap)

    def export_bar(self):
        w = QWidget(objectName="panel")
        v = QVBoxLayout(w)
        v.setContentsMargins(20, 10, 20, 16)
        v.setSpacing(8)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.bar.setRange(0, 1000)
        self.job_note = label("", dim=True)
        v.addWidget(self.job_note)
        v.addWidget(self.bar)
        h = QHBoxLayout()
        self.b_stop, self.b_show, self.b_save = QPushButton("Stop"), QPushButton("Show file"), QPushButton("Save video")
        self.b_save.setProperty("main", True)
        self.b_stop.clicked.connect(self.job.stop)
        self.b_show.clicked.connect(lambda: self.saved and QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.saved.parent))))
        self.b_save.clicked.connect(self.save)
        h.addWidget(self.b_stop)
        h.addWidget(self.b_show)
        h.addStretch()
        h.addWidget(self.b_save)
        v.addLayout(h)
        return w

    # -- playing --------------------------------------------------------------------
    def on_frame(self, img, t):
        self.view.show_frame(img, "")
        self.line.t = t
        self.line.update()
        self.show_time(t)

    def show_time(self, t):
        e = self.edit
        if e:
            self.time.setText("%s   <span style='color:%s'>%s selected</span>" % (clock(t), T.DIM, clock(e.end - e.start)))

    def seek(self, t):
        if self.player:
            self.player.play(False)
            self.b_play.setText("Play")
            self.line.t = min(max(t, 0), self.edit.length)
            self.line.update()
            self.player.show(t)

    def toggle(self):
        on = not self.player.playing
        self.player.play(on)
        self.b_play.setText("Pause" if on else "Play")

    def redraw(self):
        if self.player:
            self.player.show()

    # -- actions ----------------------------------------------------------------------
    def set_layout(self, n):
        self.edit.layout = n
        self.sync()
        self.redraw()

    def draw(self, what, say):
        if self.edit.layout == "reel":      # areas are marked on the picture as it was recorded
            self.edit.layout = "wide"
            self.b_wide.setChecked(True)
            self.was_reel = True
            self.redraw()
        self.player.play(False)
        self.b_play.setText("Play")
        self.drawing = what
        self.view.set_drawing(True)
        self.win.toast(say)

    def on_box(self, *b):
        b = [min(max(x, 0), 1) for x in b]
        e = self.edit
        if self.drawing == "face":
            e.face = b
        elif self.drawing == "cover":
            t = self.line.t
            e.findings.append(dict(kind="manual", text="", t0=round(t, 2), t1=round(e.end, 2), boxes=[[round(t, 2), *b]], on=True))
            self.fill_findings()
        self.drawing = ""
        if getattr(self, "was_reel", False):
            self.was_reel, e.layout = False, "reel"
            self.b_reel.setChecked(True)
        self.sync()
        self.redraw()

    def clear_face(self):
        self.edit.face = None
        self.sync()
        self.redraw()

    def set_style(self, on):
        self.edit.style = "pixelate" if on else "solid"
        self.redraw()

    def set_burn(self, on):
        self.edit.burn = on
        self.redraw()

    def scan(self):
        e, D = self.edit.snapshot(), self.S["demo"]
        kinds, custom = list(editor.KINDS)[:5], D["custom"]
        self.job.start("Checking for secrets", lambda p, s: editor.scan(e.path, kinds, custom, p, s), lambda r, err: self.done.emit("scan", r, err))

    def transcribe(self):
        p = self.edit.path
        self.job.start("Writing captions", lambda pr, s: editor.transcribe(p, pr, s), lambda r, err: self.done.emit("words", r, err))

    def save(self):
        e = self.edit
        f, _ = QFileDialog.getSaveFileName(self, "Save video", str(e.suggest()), "MP4 video (*.mp4)")
        if not f:
            return
        f = f if f.lower().endswith(".mp4") else f + ".mp4"
        self.player.play(False)
        self.b_play.setText("Play")
        e = e.snapshot()
        self.job.start("Saving", lambda p, s: e.export(f, p, s), lambda r, err: self.done.emit("export", r, err))

    def save_srt(self):
        e = self.edit
        f, _ = QFileDialog.getSaveFileName(self, "Save captions", str(e.path.with_suffix(".srt")), "Subtitles (*.srt)")
        if f:
            Path(f).write_text(editor.srt(e.cues, e.start, e.end), encoding="utf-8")
            self.win.toast("Saved " + Path(f).name)

    def chapters(self):
        e = self.edit
        ch = editor.chapters(e.notes, e.length, e.start, e.end)
        self.chap.setPlainText(editor.chapter_text(ch))

    def on_done(self, what, r, err):
        if self.edit is None:
            return
        if err:
            self.win.toast({"scan": "Secret check", "words": "Captions", "export": "Saving"}[what] + ": " + err, "warn" if err == "Stopped" else "error")
        elif what == "scan":
            self.edit.findings = [f for f in self.edit.findings if f["kind"] == "manual"] + r
            self.edit.scanned = True
            self.fill_findings()
            self.redraw()
        elif what == "words":
            self.edit.notes["words"] = r
            self.edit.cues, self.edit.burn = editor.group(r), bool(r)
            self.b_burn.setChecked(self.edit.burn)
            self.fill_cues()
            self.redraw()
        else:
            self.saved = Path(r)
            self.win.toast("Saved " + self.saved.name)
        self.sync()

    # -- lists --------------------------------------------------------------------------
    def fill_findings(self):
        self.finds.blockSignals(True)
        self.finds.clear()
        for n, f in enumerate(self.edit.findings):
            i = QListWidgetItem("%s   %s%s" % (clock(f["t0"]), editor.KINDS[f["kind"]], "\n" + f["text"] if f["text"] else ""))
            i.setData(Qt.UserRole, n)
            i.setFlags(i.flags() | Qt.ItemIsUserCheckable)
            i.setCheckState(Qt.Checked if f["on"] else Qt.Unchecked)
            self.finds.addItem(i)
        self.finds.setVisible(bool(self.edit.findings))
        self.finds.setFixedHeight(min(230, 6 + sum(self.finds.sizeHintForRow(i) for i in range(self.finds.count()))))
        self.finds.blockSignals(False)
        self.line.update()

    def find_changed(self, i):
        self.edit.findings[i.data(Qt.UserRole)]["on"] = i.checkState() == Qt.Checked
        self.line.update()
        self.redraw()

    def fill_cues(self):
        self.cues.blockSignals(True)
        self.cues.clear()
        for n, c in enumerate(self.edit.cues):
            i = QListWidgetItem(c["text"])
            i.setToolTip(clock(c["t0"]))
            i.setData(Qt.UserRole, n)
            i.setFlags(i.flags() | Qt.ItemIsEditable)
            self.cues.addItem(i)
        self.cues.setVisible(bool(self.edit.cues))
        self.cues.blockSignals(False)

    def cue_changed(self, i):
        self.edit.cues[i.data(Qt.UserRole)]["text"] = i.text()
        self.redraw()

    # -- keeping it all in step -------------------------------------------------------------
    def sync(self):
        e = self.edit
        if not e:
            return
        reel, known = e.layout == "reel", any(s.get("camera") for s in e.notes["scenes"])
        self.reel_note.setText(
            "" if not reel else "The screen goes on top and your face below, in full quality from the separate camera file." if e.camera else
            "The screen goes on top and your face below." if known or e.face else
            "Follows your face. If the screen is in the picture too, mark the face to get the screen on top and you below.")
        self.reel_note.setVisible(reel)
        self.b_face.setVisible(reel and not e.camera and not known)
        self.b_noface.setVisible(reel and bool(e.face))
        n = sum(f["on"] for f in e.findings)
        self.sec_note.setText("Reads every changed picture for tokens, addresses, card numbers and keys. Nothing leaves this computer." if not e.scanned else
                              ("%d covered. Click one to see it." % n if e.findings else "Nothing was found.") +
                              " Text recognition can miss things, so watch the result once before you publish.")
        self.b_scan.setText("Check again" if e.scanned else "Check for secrets")
        self.b_burn.parentWidget()
        self.cap_note.setText("Double-click a line to correct it." if e.cues else "English, transcribed on this computer. The first use downloads a speech model of about 40 MB.")
        self.b_words.setText("Write again" if e.cues else "Write captions")
        self.b_words.setEnabled(e.sound)
        self.b_srt.setVisible(bool(e.cues))
        self.chap_note.setText("From your scene changes and the marks you made while recording (Ctrl+Alt+C)." if e.notes["scenes"] else
                               "This video has no scene notes, so type the chapters yourself, for example: 0:00 Introduction")
        self.b_chap.setVisible(bool(e.notes["scenes"]))
        self.b_copy.setVisible(bool(self.chap.toPlainText()))
        self.show_time(self.line.t)
        self.tick()

    def tick(self):
        j, busy = self.job, self.job.running
        for b in (self.b_scan, self.b_words, self.b_save):
            b.setEnabled(not busy and (b is not self.b_words or bool(self.edit and self.edit.sound)))
        self.bar.setVisible(busy)
        self.b_stop.setVisible(busy)
        self.b_show.setVisible(bool(self.saved) and not busy)
        self.job_note.setVisible(busy or bool(self.saved))
        if busy:
            left = j.left()
            self.bar.setValue(int(j.part * 1000))
            self.job_note.setText("%s, %d%%%s%s" % (j.name, j.part * 100, ", " + j.note if j.note else "",
                                                     ", about %s left" % ("%d min" % round(left / 60) if left > 90 else "%d s" % left) if left else ""))
        elif self.saved:
            self.job_note.setText("Saved as " + self.saved.name)
