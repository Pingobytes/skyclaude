"""The SkyClaude app: a round button in the corner, and a window behind it. On Linux it
runs in the system Python (PySide6), on Windows in the one of SkyClaude. The button is gray when the microphone is off, red
when it listens and blue while Claude works: a ring turns around it, and after 3 seconds it shows how
long this step takes. Orange: it is stuck, or it needs your answer. A click switches the microphone.

usage: app.py COMMAND [ARGS...]   the command that starts SkyClaude. It gets typed
requests on stdin and reports on stdout; lines with @ are for this window.
"""
import ctypes
import json
import os
import re
import signal
import sys
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

WINDOWS = sys.platform == "win32"
ASK = "" if WINDOWS else " If KDE asks, choose the screen to share."
LOCK = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "skyclaude-app.lock"
RESULT = re.compile(r"^(done|unverified|timeout|error|stopped by the user): ?(.*)")
FIRST = "Type what SkyClaude must do, for example: open a browser"
SAY = "Just say what you want, or type it here."
CONFIG = Path.home() / ".config/skyclaude"
MIC_OFF = CONFIG / "microphone-off"  # exists if you switched the microphone off
PLACE = CONFIG / "button-place"  # where you dragged the button
SPEAK_OFF = CONFIG / "speak-off"  # exists if SkyClaude must not read its answers aloud
AUTO_UPDATE = CONFIG / "auto-update"  # exists if SkyClaude updates by itself (update.py)
CHECK_EVERY_MS = 6 * 3600 * 1000
GRAY, RED, BLUE, ORANGE = "#7d8590", "#e5383b", "#1f6feb", "#d9730d"
TURNS = {"think", "work", "slow"}  # the ring turns
TROUBLE = {"stuck", "ask"}
COUNT_FROM_S = 3
SIZE = 60
PLATFORM = os.environ.get("QT_QPA_PLATFORM")


def keep_out_of_pictures(widget):
    """Claude must not see the button and its messages. On Linux, KWin does this (kwin.app_window)."""
    if WINDOWS:
        f = ctypes.windll.user32.SetWindowDisplayAffinity
        f.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        f(int(widget.winId()), 0x11)  # WDA_EXCLUDEFROMCAPTURE


def doing(raw):
    """A command of Claude in plain words, for the bubble. Empty: not worth a message."""
    verb, _, rest = raw.partition(" ")
    name = re.search(r'"([^"]*)"', rest)
    name = name[1].split(",")[0].strip() if name else ""
    name = name if len(name) <= 40 else name[:39] + "…"
    if verb in {"tap", "choose", "pick", "set"} and name:
        return f"→ {name}"
    if verb == "open" and name:
        return f"→ Opening {name.partition(':')[2] or name}"
    if verb == "window" and name:
        return f"→ {name}"
    return {"type": "→ Typing", "scroll": "→ Scrolling", "click": "→ Click"}.get(verb, "")


class Button(QtWidgets.QWidget):
    """Always on top, and it never takes the keyboard. It is not in the pictures that Claude gets, so the ring may turn."""

    clicked = QtCore.Signal()
    menu = QtCore.Signal(QtCore.QPoint)
    moved = QtCore.Signal()

    def __init__(self):
        kind = QtCore.Qt.WindowType
        super().__init__(None, kind.ToolTip | kind.FramelessWindowHint | kind.WindowStaysOnTopHint | kind.WindowDoesNotAcceptFocus
                         | kind.X11BypassWindowManagerHint)
        self.setProperty("_KDE_NET_WM_SKIP_SHADOW", True)  # Breeze draws a box around an empty window
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedSize(SIZE, SIZE)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.color, self.voice, self.waiting, self.grip = GRAY, False, True, None
        self.state, self.angle = "idle", 0
        self.since = QtCore.QElapsedTimer()
        self.timer = QtCore.QTimer(self, interval=50)
        self.timer.timeout.connect(self.turn)
        self.setAccessibleName("SkyClaude")

    def look(self, color, voice=False, waiting=False, state="idle"):
        if (color, voice, waiting, state) == (self.color, self.voice, self.waiting, self.state):
            return
        if state != self.state and not {state, self.state} <= {"think", "slow"}:
            self.since.start()  # "slow" is still the same thinking
        self.color, self.voice, self.waiting, self.state = color, voice, waiting, state
        moving = waiting or state in TURNS
        if moving != self.timer.isActive():
            self.timer.start() if moving else self.timer.stop()
        self.setAccessibleName({"idle": "SkyClaude", "think": "SkyClaude thinks", "work": "SkyClaude works", "slow": "Claude is slow", "watch": "SkyClaude watches",
                                "ask": "SkyClaude needs your answer", "stuck": "SkyClaude is stuck"}.get(state, "SkyClaude"))
        self.update()

    def turn(self):
        self.angle = (self.angle + 15) % 360  # once around in 1.2 s
        self.update()

    def place(self):
        screen = QtGui.QGuiApplication.primaryScreen().availableGeometry()
        spot = QtCore.QPoint(screen.right() - SIZE - 20, screen.bottom() - SIZE - 20)
        try:
            x, y = map(int, PLACE.read_text().split())
            if any(s.geometry().contains(x + SIZE // 2, y + SIZE // 2) for s in QtGui.QGuiApplication.screens()):
                spot = QtCore.QPoint(x, y)
        except (OSError, ValueError):
            pass
        self.move(spot)

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        c, white = SIZE / 2, QtGui.QColor("white")
        turning = self.timer.isActive()
        p.setPen(QtGui.QPen(white, 5 if self.voice else 2) if not turning or self.voice else QtCore.Qt.PenStyle.NoPen)  # a thick ring: it hears you now
        p.setBrush(QtGui.QColor(self.color))
        p.drawEllipse(QtCore.QPointF(c, c), c - 4, c - 4)
        if turning and not self.voice:
            ring = QtCore.QRectF(5, 5, SIZE - 10, SIZE - 10)
            p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 70), 4))
            p.drawEllipse(ring)
            arc = QtGui.QPen(white, 4)
            arc.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
            p.setPen(arc)
            p.drawArc(ring, -self.angle * 16, 100 * 16)
        seconds = self.since.elapsed() // 1000 if self.since.isValid() else 0
        if self.state in TROUBLE or turning and seconds >= COUNT_FROM_S:
            font = QtGui.QFont(self.font())
            font.setBold(True)
            font.setPixelSize(30 if self.state in TROUBLE else 19)
            p.setFont(font)
            p.setPen(white)
            text = {"stuck": "!", "ask": "?"}.get(self.state) or str(min(seconds, 999))
            return p.drawText(self.rect(), int(QtCore.Qt.AlignmentFlag.AlignCenter), text)
        if self.waiting or self.color == BLUE:
            if self.state == "watch":  # an eye
                p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
                p.setPen(QtGui.QPen(white, 2.6))
                eye = QtGui.QPainterPath(QtCore.QPointF(c - 15, c))
                eye.quadTo(c, c - 17, c + 15, c)
                eye.quadTo(c, c + 17, c - 15, c)
                p.drawPath(eye)
                p.setPen(QtCore.Qt.PenStyle.NoPen)
                p.setBrush(white)
                return p.drawEllipse(QtCore.QPointF(c, c), 4.4, 4.4)
            p.setPen(QtCore.Qt.PenStyle.NoPen)  # three dots: it works
            p.setBrush(white)
            for dx in (-10, 0, 10):
                p.drawEllipse(QtCore.QPointF(c + dx, c), 3.2, 3.2)
            return
        pen = QtGui.QPen(white, 2.6)
        pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(white)
        p.drawRoundedRect(QtCore.QRectF(c - 4.5, c - 14, 9, 17), 4.5, 4.5)
        p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        p.drawArc(QtCore.QRectF(c - 9.5, c - 10, 19, 18), 180 * 16, 180 * 16)
        p.drawLine(QtCore.QPointF(c, c + 8.5), QtCore.QPointF(c, c + 13))
        if self.color == GRAY:
            p.drawLine(QtCore.QPointF(c - 12, c - 12), QtCore.QPointF(c + 12, c + 12))

    def mousePressEvent(self, ev):
        if ev.button() == QtCore.Qt.MouseButton.LeftButton:
            self.grip = (ev.globalPosition().toPoint(), self.pos(), False)

    def mouseMoveEvent(self, ev):
        if self.grip is None:
            return
        start, at, dragged = self.grip
        by = ev.globalPosition().toPoint() - start
        if dragged or by.manhattanLength() > 10:
            self.grip = (start, at, True)
            self.move(at + by)

    def mouseReleaseEvent(self, ev):
        if ev.button() == QtCore.Qt.MouseButton.RightButton:
            return self.menu.emit(ev.globalPosition().toPoint())
        grip, self.grip = self.grip, None
        if grip is None:
            return
        if not grip[2]:
            return self.clicked.emit()
        try:
            CONFIG.mkdir(parents=True, exist_ok=True)
            PLACE.write_text(f"{self.x()} {self.y()}")
        except OSError:
            pass
        self.moved.emit()


class Overlay(QtWidgets.QWidget):
    """Always on top; clicks go through it."""

    def __init__(self):
        kind = QtCore.Qt.WindowType
        super().__init__(None, kind.ToolTip | kind.FramelessWindowHint | kind.WindowStaysOnTopHint | kind.WindowDoesNotAcceptFocus
                         | kind.WindowTransparentForInput | kind.X11BypassWindowManagerHint | kind.NoDropShadowWindowHint)
        self.setProperty("_KDE_NET_WM_SKIP_SHADOW", True)  # Breeze draws a box around an empty window
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating)


class Bubble(Overlay):
    """A short message next to the button. Clicks go through it."""

    EDGE, WIDTH = 14, 380
    FLAGS = QtCore.Qt.TextFlag.TextWordWrap | QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter

    def __init__(self, button):
        super().__init__()
        self.at, self.text = button, ""
        self.timer = QtCore.QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.clear)

    def clear(self):
        """Only empty: KWin keeps a window out of the pictures for Claude only until it closes."""
        self.text = ""
        self.update()

    def say(self, text, seconds=5.0):
        self.text = text if len(text) < 260 else text[:257] + "…"
        room = QtCore.QRect(0, 0, self.WIDTH - 2 * self.EDGE, 1000)
        need = self.fontMetrics().boundingRect(room, int(self.FLAGS), self.text)
        self.setFixedSize(need.width() + 2 * self.EDGE + 4, need.height() + 22)
        b = self.at.geometry()
        screen = (QtGui.QGuiApplication.screenAt(b.center()) or QtGui.QGuiApplication.primaryScreen()).geometry()
        x = b.left() - self.width() - 10 if b.left() - self.width() - 10 > screen.left() else b.right() + 10
        self.move(x, max(screen.top() + 4, min(b.center().y() - self.height() // 2, screen.bottom() - self.height() - 4)))
        self.show()
        self.update()
        self.timer.start(int(seconds * 1000))

    def paintEvent(self, _ev):
        if not self.text:
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor("#1c2128"))
        p.drawRoundedRect(self.rect(), 12, 12)
        p.setPen(QtGui.QColor("white"))
        p.drawText(self.rect().adjusted(self.EDGE, 0, -self.EDGE, 0), int(self.FLAGS), self.text)


class Pointer(Overlay):
    """Shows where SkyClaude clicks: a blue pointer glides there and leaves a ring. Only a
    picture: the click is already done, it never waits for this."""

    BOX, GLIDE, STAY, FADE = 72, 0.14, 0.75, 0.25  # size (kwin.window_at knows it, too); seconds
    AWAY = QtCore.QPoint(-9000, -9000)

    def __init__(self):
        super().__init__()
        self.setFixedSize(self.BOX, self.BOX)
        self.move(self.AWAY)
        self.start = self.end = None
        self.clock = QtCore.QElapsedTimer()
        self.timer = QtCore.QTimer(self, interval=8, timerType=QtCore.Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.step)
        self.arrow = QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in ((0, 0), (0, 19), (5, 14.5), (8.5, 22), (12, 20.4), (8.7, 13), (15, 13))])

    def go(self, x, y):
        x, y, _ = Marks.here(x, y)
        target = QtCore.QPointF(x, y)
        self.start = self.spot() if self.timer.isActive() else self.end or target  # from where it is now, or was last
        self.end = target
        self.clock.start()
        self.timer.start()
        self.step()
        self.show()

    def part(self):
        """How far it is on its way: fast at first, soft at the end."""
        return 1 - (1 - min(1.0, self.clock.elapsed() / 1000 / self.GLIDE)) ** 3

    def spot(self):
        return self.start + (self.end - self.start) * self.part()

    def step(self):
        if self.clock.elapsed() / 1000 > self.GLIDE + self.STAY + self.FADE:
            self.timer.stop()  # it stays open (see Bubble.clear), but out of the way
            return self.move(self.AWAY)
        at = self.spot().toPoint() - QtCore.QPoint(self.BOX // 2, self.BOX // 2)
        if at != self.pos():
            self.move(at)
        self.update()

    def paintEvent(self, _ev):
        if not self.timer.isActive():
            return
        t = self.clock.elapsed() / 1000 - self.GLIDE
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.translate(self.BOX / 2, self.BOX / 2)
        if 0 <= t < 0.4:  # the click
            grow = 1 - (1 - t / 0.4) ** 3
            color = QtGui.QColor(BLUE)
            color.setAlphaF(0.9 * (1 - t / 0.4))
            p.setPen(QtGui.QPen(color, 3))
            p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            p.drawEllipse(QtCore.QPointF(0, 0), 6 + 24 * grow, 6 + 24 * grow)
        p.setOpacity(max(0.0, min(1.0, 1 - (t - self.STAY) / self.FADE)))
        p.setPen(QtGui.QPen(QtGui.QColor("white"), 1.8))
        p.setBrush(QtGui.QColor(BLUE))
        p.scale(1.4, 1.4)
        p.drawPolygon(self.arrow)


class Marks(Overlay):
    """Numbers on the buttons of the active window, or a grid. Clicks go through it."""

    def __init__(self):
        super().__init__()
        self.marks = []
        self.timer = QtCore.QTimer(self, singleShot=True, interval=60000)
        self.timer.timeout.connect(self.hide)

    @staticmethod
    def here(x, y):
        """Windows counts real pixels, Qt does not."""
        if WINDOWS:
            for s in QtGui.QGuiApplication.screens():
                g, r = s.geometry(), s.devicePixelRatio()
                if g.x() <= x < g.x() + g.width() * r and g.y() <= y < g.y() + g.height() * r:
                    return g.x() + (x - g.x()) / r, g.y() + (y - g.y()) / r, r
        return x, y, 1

    def put(self, marks):
        self.marks = []
        for n, x, y, w, h, *grid in marks:
            x, y, r = self.here(x, y)
            self.marks.append((str(n), QtCore.QRectF(x, y, w / r, h / r), bool(grid)))
        if not self.marks:
            return self.hide()
        box = QtCore.QRectF()
        for _, r, _g in self.marks:
            box = box.united(r)
        self.setGeometry(box.toAlignedRect().adjusted(-30, -12, 4, 4))
        self.show()
        self.raise_()
        self.update()
        self.timer.start()

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.translate(-self.x(), -self.y())
        font = self.font()
        font.setBold(True)
        for text, r, grid in self.marks:
            font.setPointSizeF(max(8.0, min(40.0, r.height() / 8)) if grid else 9.0)
            p.setFont(font)
            size = p.fontMetrics().size(0, text)
            w, h = size.width() + 8, size.height() + 2
            if grid:
                p.setPen(QtGui.QPen(QtGui.QColor(255, 212, 0, 200), 1.5))
                p.setBrush(QtCore.Qt.BrushStyle.NoBrush)
                p.drawRect(r)
                tag = QtCore.QRectF(r.center().x() - w / 2, r.center().y() - h / 2, w, h)
            else:  # at the left edge, so that the name of the button stays readable
                tag = QtCore.QRectF(max(self.x() + 1.0, r.x() - w * .6), r.center().y() - h / 2 if r.height() < 60 else r.y() - 4, w, h)
            p.setPen(QtGui.QPen(QtGui.QColor("#1c2128"), 1))
            p.setBrush(QtGui.QColor(255, 212, 0, 170 if grid else 235))
            p.drawRoundedRect(tag, 4, 4)
            p.drawText(tag, int(QtCore.Qt.AlignmentFlag.AlignCenter), text)


class App(QtWidgets.QWidget):
    def __init__(self, command):
        super().__init__()
        self.command, self.ready, self.closing, self.voice, self.last_error = command, False, False, False, ""
        self.busy = self.hearing = False
        self.state, self.about = "idle", ""
        self.waits = QtCore.QTimer(self, singleShot=True, interval=1800)  # a quick answer needs no words
        self.waits.timeout.connect(self.explain)
        self.over = QtCore.QTimer(self, singleShot=True, interval=60000)  # an old problem is no news
        self.over.timeout.connect(lambda: self.busy or self.now("idle", ""))
        self.orb = Button()
        self.bubble = Bubble(self.orb)
        self.marks = Marks()
        self.pointer = Pointer()
        self.orb.clicked.connect(self.tapped)
        self.orb.menu.connect(self.show_menu)
        self.orb.moved.connect(self.tell_place)
        self.orb.place()
        self.setWindowTitle("SkyClaude")
        self.setMinimumWidth(460)
        rows = QtWidgets.QVBoxLayout(self)
        self.status = QtWidgets.QLabel(wordWrap=True)
        font = self.status.font()
        font.setPointSizeF(font.pointSizeF() * 1.15)
        self.status.setFont(font)
        self.status.setMinimumHeight(44)
        rows.addWidget(self.status)
        self.ear = QtWidgets.QLabel(wordWrap=True)  # what the microphone hears now
        self.ear.setMinimumHeight(22)
        rows.addWidget(self.ear)
        line = QtWidgets.QHBoxLayout()
        rows.addLayout(line)
        self.text = QtWidgets.QLineEdit(placeholderText=FIRST, clearButtonEnabled=True)
        self.text.returnPressed.connect(self.send)
        line.addWidget(self.text, 1)
        self.go = self.button("Send", "document-send", self.send)
        line.addWidget(self.go)
        line = QtWidgets.QHBoxLayout()
        rows.addLayout(line)
        self.mic = self.button("Microphone", "audio-input-microphone", self.talk)
        self.mic.setCheckable(True)
        self.halt = self.button("Stop", "media-playback-stop", lambda: self.say("stop"))
        self.more = self.button("Details", "view-list-text", lambda: self.show_log(self.more.isChecked()))
        self.more.setCheckable(True)
        self.loud = QtWidgets.QCheckBox("Speak answers", checked=not SPEAK_OFF.exists())
        self.loud.setToolTip("SkyClaude reads its answers aloud. Say “be quiet” to stop it once, or “don't talk” to switch it off.")
        self.loud.toggled.connect(self.speak)
        for b in (self.mic, self.halt, self.loud):
            line.addWidget(b)
        line.addStretch(1)
        line.addWidget(self.more)
        line = QtWidgets.QHBoxLayout()
        rows.addLayout(line)
        self.auto = QtWidgets.QCheckBox("Update automatically", checked=AUTO_UPDATE.exists())
        self.auto.setToolTip("When there is a new version on GitHub and SkyClaude has nothing to do, it updates and starts again.")
        self.auto.toggled.connect(self.auto_update)
        self.check = self.button("Check for updates", "system-software-update", self.check_updates)
        self.news = QtWidgets.QLabel(wordWrap=True)
        self.news.setEnabled(False)
        line.addWidget(self.auto)
        line.addWidget(self.check)
        line.addWidget(self.news, 1)
        self.update_state = None  # the last answer of "skyclaude update --check"
        self.updater = None
        self.updating = False
        self.checks = QtCore.QTimer(self, interval=CHECK_EVERY_MS)
        self.checks.timeout.connect(lambda: self.check_updates(quiet=True))
        self.checks.start()
        QtCore.QTimer.singleShot(30000, lambda: self.check_updates(quiet=True))
        self.idle = QtCore.QTimer(self, interval=20000)  # an automatic update waits until SkyClaude has nothing to do
        self.idle.timeout.connect(self.update_when_idle)
        self.log = QtWidgets.QPlainTextEdit(readOnly=True, maximumBlockCount=500, visible=False)
        self.log.setMinimumHeight(220)
        rows.addWidget(self.log, 1)
        hint = QtWidgets.QLabel("Press Esc two times to stop everything. Hold Right Ctrl and talk to write; hold Right Alt and talk to let Claude rewrite. If you close this window, SkyClaude stays on: right-click the round button to quit.", wordWrap=True)
        hint.setEnabled(False)
        rows.addWidget(hint)
        self.child = QtCore.QProcess(self)
        self.child.setProcessChannelMode(QtCore.QProcess.ProcessChannelMode.MergedChannels)
        self.child.readyReadStandardOutput.connect(self.read)
        self.child.finished.connect(self.ended)
        self.orb.show()
        self.pointer.show()  # empty; open from the start, so that KWin keeps it out of the pictures, too
        for w in (self.orb, self.bubble, self.marks, self.pointer):
            keep_out_of_pictures(w)
        self.start()

    # ------------------------------------------------------------ round button
    def paint(self):
        running = self.child.state() != QtCore.QProcess.ProcessState.NotRunning
        state = self.state if self.busy or self.state in TROUBLE else "idle"
        self.orb.look(ORANGE if state in TROUBLE else BLUE if self.busy else RED if self.voice else GRAY, self.hearing and self.voice, running and not self.ready,
                      "work" if self.busy and state == "idle" else state)

    def now(self, state, about):
        """What Claude does at this moment."""
        self.state, self.about = state, about
        self.over.start() if state == "stuck" else self.over.stop()
        self.paint()
        if state in ("stuck", "slow", "ask"):
            self.waits.stop()
            self.explain()
        elif state == "think":
            self.waits.start()
        else:
            self.waits.stop()

    def explain(self):
        if self.about:
            self.bubble.say(self.about + ("…" if self.state in TURNS else ""), 60 if self.state in TROUBLE else 6)

    @staticmethod
    def speak_file(on):
        try:
            CONFIG.mkdir(parents=True, exist_ok=True)
            SPEAK_OFF.unlink(missing_ok=True) if on else SPEAK_OFF.touch()
        except OSError:
            pass  # only the memory for the next start

    def speak(self, on):
        self.speak_file(on)
        if self.ready:
            self.say("@speak on" if on else "@speak off")

    def tapped(self):
        if self.child.state() == QtCore.QProcess.ProcessState.NotRunning:
            return self.start()
        if self.ready:
            self.mic.setChecked(not self.mic.isChecked())
            self.talk()

    def show_menu(self, at):
        menu = QtWidgets.QMenu()
        menu.addAction("Open the window", self.open_window)
        if self.busy:
            menu.addAction("Stop this task", lambda: self.say("stop"))
        loud = menu.addAction("Speak answers")
        loud.setCheckable(True)
        loud.setChecked(self.loud.isChecked())
        loud.toggled.connect(self.loud.setChecked)
        menu.addAction("Check for updates", self.check_updates)
        menu.addAction("Quit SkyClaude", self.quit)
        menu.exec(at)

    def tell_place(self):
        c, ratio = self.orb.geometry().center(), 1.0
        if WINDOWS and (screen := self.orb.screen()) is not None:  # SkyClaude counts real pixels there
            g, ratio = screen.geometry(), screen.devicePixelRatio()
            c = QtCore.QPoint(round(g.x() + (c.x() - g.x()) * ratio), round(g.y() + (c.y() - g.y()) * ratio))
        self.say(f"@button {c.x()} {c.y()} {round(SIZE * ratio)}")

    def open_window(self):
        area = (self.orb.screen() or QtGui.QGuiApplication.primaryScreen()).availableGeometry()
        self.adjustSize()
        self.move(area.right() - self.width() - 24, area.bottom() - self.height() - SIZE - 70)
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit(self):
        self.closing = True
        for w in (self, self.orb, self.bubble, self.marks, self.pointer):
            w.hide()
        self.stop_child()
        self.closing = True
        QtWidgets.QApplication.quit()

    # ----------------------------------------------------------------- updates
    def updater_command(self, *args):
        python = Path(self.command[0]).with_name("python.exe" if WINDOWS else "python")
        return str(python), ["-m", "skyclaude.update", "--json", *args]

    def run_updater(self, args, done):
        if self.updater is not None:
            return
        self.updater = QtCore.QProcess(self)
        program, argv = self.updater_command(*args)

        def finished(*_):
            out = bytes(self.updater.readAllStandardOutput()).decode(errors="replace").strip().splitlines()
            self.updater = None
            try:
                done(json.loads(out[-1]) if out else {"error": "The update program gave no answer."})
            except ValueError:
                done({"error": out[-1][:200]})
        self.updater.finished.connect(finished)
        self.updater.errorOccurred.connect(lambda e: e == QtCore.QProcess.ProcessError.FailedToStart and finished())
        self.updater.start(program, argv)

    def auto_update(self, on):
        try:
            CONFIG.mkdir(parents=True, exist_ok=True)
            AUTO_UPDATE.touch() if on else AUTO_UPDATE.unlink(missing_ok=True)
        except OSError:
            pass
        self.news.setText("SkyClaude updates by itself when it has nothing to do." if on else "Updates only when you click.")
        if on:
            self.check_updates(quiet=True)

    def check_updates(self, quiet=False):
        if self.updating:
            return
        state = self.update_state
        if not quiet and state and state.get("behind") and not state.get("error"):
            return self.update_now()  # the button says "Update now"
        if not quiet:
            self.check.setEnabled(False)
            self.news.setText("Looking on GitHub…")
        self.run_updater(["--check"], lambda st: self.checked(st, quiet))

    def checked(self, state, quiet):
        self.update_state = state
        self.check.setEnabled(True)
        if state.get("error"):
            self.check.setText("Check for updates")
            if not quiet:
                self.news.setText(state["error"])
            return
        n = state.get("behind", 0)
        if not n:
            self.check.setText("Check for updates")
            self.news.setText(f"Up to date ({state.get('version', '')}).")
            return
        self.check.setText("Update now")
        first = (state.get("news") or [""])[0]
        self.news.setText(f"{n} new change{'s' if n > 1 else ''}: {first}")
        self.news.setToolTip("\n".join(state.get("news") or []))
        if self.auto.isChecked():
            self.idle.start()
            self.update_when_idle()
        elif quiet:
            self.bubble.say(f"A new SkyClaude is ready. Open the window and click Update now.", 6)

    def update_when_idle(self):
        if self.busy or self.hearing or self.updating:
            return  # later
        self.idle.stop()
        self.update_now()

    def update_now(self):
        self.updating = True
        self.check.setEnabled(False)
        self.news.setText("Updating… SkyClaude starts again in a moment.")
        self.bubble.say("SkyClaude updates and starts again…", 6)
        self.stop_child()
        self.run_updater([], self.updated)

    def updated(self, state):
        self.updating = False
        self.check.setEnabled(True)
        if state.get("error") or not state.get("updated"):
            self.news.setText(state.get("error") or "Nothing to update.")
            self.check.setText("Check for updates")
            self.update_state = None
            return self.start()
        self.restart()

    def restart(self):
        """Start the new version of this window, then end this one."""
        env = QtCore.QProcessEnvironment.systemEnvironment()
        env.insert("SKYCLAUDE_RESTART", "1")
        again = QtCore.QProcess()
        again.setProcessEnvironment(env)
        again.setProgram(sys.executable)
        again.setArguments(["-I", str(Path(__file__).resolve()), *sys.argv[1:]])
        again.startDetached()
        self.quit()

    def stop_child(self):
        if self.child.state() == QtCore.QProcess.ProcessState.NotRunning:
            return
        was, self.closing = self.closing, True  # no "SkyClaude is off" message
        if WINDOWS:
            self.say("quit")
        else:
            os.kill(self.child.processId(), signal.SIGINT)
        if not self.child.waitForFinished(4000):
            self.child.kill()
            self.child.waitForFinished(1000)
        self.closing = was

    # ------------------------------------------------------------------ window
    def button(self, text, icon, action):
        b = QtWidgets.QPushButton(QtGui.QIcon.fromTheme(icon), text)
        b.setAutoDefault(False)
        b.clicked.connect(lambda *_: action())
        return b

    def start(self):
        env = QtCore.QProcessEnvironment.systemEnvironment()
        env.insert("SKYCLAUDE_APP", str(os.getpid()))
        env.insert("PYTHONUNBUFFERED", "1")
        env.insert("PYTHONUTF8", "1")
        # The apps that SkyClaude starts must not get the platform of this window.
        env.remove("QT_QPA_PLATFORM")
        if PLATFORM is not None:
            env.insert("QT_QPA_PLATFORM", PLATFORM)
        env.insert("PATH", f"{Path.home() / '.local/bin'}{os.pathsep}{env.value('PATH')}")
        self.child.setProcessEnvironment(env)
        self.ready, self.last_error = False, ""
        self.enable()
        self.status.setText("Starting…" + ASK)
        self.ear.setText("")
        self.bubble.say("SkyClaude starts…" + ASK, 8)
        self.child.start(self.command[0], [*self.command[1:], *([] if MIC_OFF.exists() else ["--listen"])])
        self.paint()

    def enable(self):
        for w in (self.text, self.mic, self.halt):
            w.setEnabled(self.ready)
        running = self.child.state() != QtCore.QProcess.ProcessState.NotRunning
        self.go.setEnabled(self.ready or not running)
        self.go.setText("Send" if self.ready or running else "Start again")

    def say(self, line):
        self.child.write(line.encode() + b"\n")

    def send(self):
        if self.child.state() == QtCore.QProcess.ProcessState.NotRunning:
            return self.start()
        text = " ".join(self.text.text().split())
        if text and self.ready:
            self.text.clear()
            self.status.setText(f"Working: {text}")
            self.say(text)

    def talk(self):
        self.hearing = False
        self.bubble.say("The microphone starts…" if self.mic.isChecked() else "The microphone is off.", 3)
        try:
            MIC_OFF.parent.mkdir(parents=True, exist_ok=True)
            MIC_OFF.unlink(missing_ok=True) if self.mic.isChecked() else MIC_OFF.touch()
        except OSError:
            pass  # only the memory for the next start
        self.status.setText("Starting the microphone…" if self.mic.isChecked() else "The microphone is off.")
        self.say("@voice on" if self.mic.isChecked() else "@voice off")

    def show_log(self, on):
        self.log.setVisible(on)
        if not on:
            QtCore.QTimer.singleShot(0, self.adjustSize)

    def read(self):
        while self.child.canReadLine():
            line = bytes(self.child.readLine()).decode(errors="replace").rstrip()
            if line.startswith("@voice "):
                self.voice, self.hearing = line.endswith("on"), False
                self.paint()
                self.mic.setChecked(self.voice)
                self.mic.setText("Microphone is on" if self.voice else "Microphone")
                self.ear.setText("🎤 Listening" if self.voice else "")
                if self.voice:
                    self.status.setText("Ready. " + SAY)
                    self.bubble.say("I listen. Just say what you want.", 4)
                continue
            if line.startswith("@busy "):
                self.busy = line.endswith("on")
                self.paint()
                continue
            if line.startswith("@state "):
                self.now(*(line[7:].split(" ", 1) + [""])[:2])
                continue
            if line.startswith("@speak "):  # you said "don't talk"
                self.loud.blockSignals(True)
                self.loud.setChecked(line.endswith("on"))
                self.loud.blockSignals(False)
                self.speak_file(line.endswith("on"))
                self.bubble.say("I read my answers aloud." if line.endswith("on") else "I do not talk any more.", 3)
                continue
            if line.startswith("@marks "):
                self.marks.put(json.loads(line[7:]))
                continue
            if line.startswith("@at "):  # SkyClaude clicked here
                self.pointer.go(*map(float, line.split()[1:3]))
                continue
            if line == "@mic off":  # "stop listening"
                self.mic.setChecked(False)
                self.talk()
                continue
            if line == "@aside":  # SkyClaude clicks something that is under the button
                if self.orb.x() > -5000:
                    back = self.orb.pos()
                    self.orb.move(-9000, -9000)
                    QtCore.QTimer.singleShot(1200, lambda: self.orb.move(back))
                self.bubble.clear()
                continue
            if line.startswith("@ear "):
                self.heard(*(line[5:].split(" ", 1) + [""])[:2])
                continue
            self.log.appendPlainText(line)
            said = re.sub(r"^\[ *[\d.]+\] ", "", line)
            if said.startswith("ready in"):
                self.ready = True
                self.enable()
                self.paint()
                self.tell_place()
                if SPEAK_OFF.exists():
                    self.say("@speak off")
                self.status.setText("Ready. " + FIRST + "." if MIC_OFF.exists() else "Almost ready. The microphone starts…")
                if MIC_OFF.exists():
                    self.bubble.say("SkyClaude is ready. The microphone is off: click the button to talk.", 5)
                self.text.setFocus()
            elif said.startswith("heard: "):
                self.status.setText(said)
                self.bubble.say(said[7:], 4)
            elif said.startswith("stopped the task"):
                self.status.setText("Stopped. Ready for the next request.")
                self.bubble.say("Stopped.", 3)
            elif said.startswith("done, checking: "):  # you see the result now; a last look follows
                self.bubble.say("✓ " + said[16:], 5)
            elif said.startswith('say: "'):
                self.bubble.say(said[6:-1], 10)
            elif m := RESULT.match(said):
                self.last_error = m[2] if m[1] == "error" else ""
                self.status.setText({"done": "✓ ", "error": "Error: ", "unverified": "Not sure that it worked: ", "timeout": "Took too long. ",
                                     "stopped by the user": "Stopped. "}[m[1]] + m[2])
                self.bubble.say(self.status.text(), 12 if self.last_error else 7)
            elif m := re.match(r"cmd \d+\.\d+  (.+)", said):
                if text := doing(m[1]):
                    self.bubble.say(text, 3)
            elif said.startswith("instant: "):
                what, _, how = said[9:].partition("  ")
                self.status.setText(f"That did not work at once, Claude tries it: {what}" if how.startswith("failed") else f"✓ {what}")

    def heard(self, what, text):
        self.hearing = what in ("hearing", "words")
        self.paint()
        if what == "words":
            self.bubble.say(text, 3)
        elif what == "ignored":
            self.bubble.clear()
        self.ear.setText({
            "hearing": "🎤 I hear you…", "words": f"🎤 “{text}”", "nothing": "🎤 Listening", "name": "🎤 Yes? Say what I must do.",
            "ignored": f"🎤 No request: “{text}”"}.get(what, ""))

    def ended(self, *_):
        self.read()
        if self.closing:
            return
        self.ready = self.voice = self.busy = self.hearing = False
        self.state, self.about = "idle", ""
        self.waits.stop()
        self.marks.hide()
        self.ear.setText("")
        self.mic.setText("Microphone")
        self.mic.setChecked(False)
        self.enable()
        self.status.setText(f"SkyClaude could not go on: {self.last_error}" if self.last_error else "SkyClaude is off. Click “Start again”.")
        self.go.setFocus()
        self.paint()
        self.bubble.say(self.status.text() if self.last_error else "SkyClaude is off. Click the button to start it.", 12)


def only_one():
    """True if SkyClaude is not open yet. Else the open one shows its window."""
    import fcntl

    global lock  # held until this process ends
    lock = open(LOCK, "a+")
    for _ in range(60 if os.environ.pop("SKYCLAUDE_RESTART", "") else 1):  # after an update: the old window still ends
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            import time

            time.sleep(0.1)
    else:  # a second click on the icon: show the window that is open
        lock.seek(0)
        os.kill(int(lock.read().strip()), signal.SIGUSR1)
        return False
    lock.truncate(0)
    lock.write(str(os.getpid()))
    lock.flush()
    fcntl.fcntl(lock, fcntl.F_SETFD, fcntl.FD_CLOEXEC)
    return True


def only_one_on_windows():
    """The same with a local pipe that only this user can open."""
    from PySide6 import QtNetwork

    global server
    name = f"skyclaude-app-{os.environ.get('USERNAME', '')}"
    ctypes.windll.user32.AllowSetForegroundWindow(-1)  # the click on the icon lets only us come to the front: pass it on
    for _ in range(60 if os.environ.pop("SKYCLAUDE_RESTART", "") else 1):  # after an update: the old window still ends
        other = QtNetwork.QLocalSocket()
        other.connectToServer(name)
        if not other.waitForConnected(500):
            break
        other.abort()
        QtCore.QThread.msleep(100)
    else:
        return False
    server = QtNetwork.QLocalServer()
    server.setSocketOptions(QtNetwork.QLocalServer.SocketOption.UserAccessOption)
    server.listen(name)
    return True


def main():
    if WINDOWS:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SkyClaude")  # its own icon in the task bar
    elif not only_one():
        return
    if os.environ.get("DISPLAY"):  # a Wayland window cannot stay on top or choose its place; KWin shows X11 windows, too
        os.environ["QT_QPA_PLATFORM"] = "xcb;wayland"
    app = QtWidgets.QApplication(sys.argv[:1])
    if WINDOWS and not only_one_on_windows():
        return
    app.setQuitOnLastWindowClosed(False)
    app.setDesktopFileName("skyclaude")
    app.setWindowIcon(QtGui.QIcon(str(Path(__file__).with_name("skyclaude.svg"))))
    window = App(sys.argv[1:])
    if WINDOWS:
        server.newConnection.connect(window.open_window)
    else:
        signal.signal(signal.SIGUSR1, lambda *_: window.open_window())
    signal.signal(signal.SIGTERM, lambda *_: window.quit())
    signal.signal(signal.SIGINT, lambda *_: window.quit())
    beat = QtCore.QTimer(interval=300)  # lets Python see signals
    beat.timeout.connect(lambda: None)
    beat.start()
    app.exec()


main()
