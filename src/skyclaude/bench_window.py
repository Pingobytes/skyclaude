"""Full-screen target for `skyclaude bench`. Runs in the system Python (PySide6).

stdin: "go DELAY_MS" changes the color after the delay, "spin MS" animates,
"wizard A|B|C" shows one page for each name, "popup" opens a pop-up with two buttons, "surprise JSON" one from bench_popups.json, "clear" closes it, "squares MS" is the click test: one square, click it, the next appears. "quit" ends. stdout, one JSON line each, t = time.monotonic:
{"ready": t}, {"flip": t} (color set, before it is painted), {"press": t}, {"painted": n}, {"popup": t, "button": name} (pop-up shown at t), {"pressed": t}.
"""
import json
import random
import sys
import threading
import time

from PySide6 import QtCore, QtGui, QtWidgets


def say(**kw):
    print(json.dumps(kw), flush=True)


DECOYS = ["Archive", "Colors", "Printer", "Language", "Weather", "Calendar", "Keyboard", "Pictures", "Network", "Clock", "History", "Music"]


class Target(QtWidgets.QWidget):
    order = QtCore.Signal(str)

    def __init__(self):
        super().__init__()
        self.on, self.shade, self.painted, self.until = False, 0, 0, 0.0
        self.shown = None
        self.square, self.hits, self.misses = None, 0, 0
        self.setWindowTitle("SkyClaude speed test")
        self.order.connect(self.obey)
        self.spin = QtCore.QTimer(self, interval=5)
        self.spin.timeout.connect(self.step)

    def obey(self, line):
        word, _, arg = line.partition(" ")
        if word == "go":
            QtCore.QTimer.singleShot(int(arg), self.flip)
        elif word == "spin":
            self.painted, self.until = 0, time.monotonic() + int(arg) / 1000
            self.spin.start()
        elif word == "squares":
            self.hits = self.misses = 0
            self.next_square()
            QtCore.QTimer.singleShot(int(arg), self.end_squares)
        elif word == "wizard":
            self.names, self.page, self.wrong, self.box = arg.split("|"), 0, 0, None
            self.next_page()
        elif word == "popup":
            self.pop_up()
        elif word == "surprise":
            self.surprise(json.loads(arg))
        elif word == "clear" and self.shown is not None:
            self.shown.accept()
            self.shown = None
        elif word == "quit":
            QtWidgets.QApplication.quit()

    def next_square(self):
        s = 70
        self.square = QtCore.QRect(random.randint(0, self.width() - s), random.randint(0, self.height() - s), s, s)
        self.update()

    def next_page(self):
        """The right button and five others, each time at other places."""
        if self.box is not None:
            self.box.deleteLater()
            self.box = None
        if self.page >= len(self.names):
            return
        self.box = QtWidgets.QWidget(self)
        self.box.setStyleSheet("background: #eff0f1; color: #232629")
        self.box.setGeometry(self.rect())
        wanted = self.names[self.page]
        others = random.sample([n for n in DECOYS if n not in self.names], 5)
        places = random.sample([(c, r) for c in range(4) for r in range(5)], 6)
        for name, (c, r) in zip([wanted, *others], places):
            b = QtWidgets.QPushButton(name, self.box)
            w, h = self.width() // 4, self.height() // 6
            b.setGeometry(c * w + random.randint(10, w // 3), r * h + random.randint(10, h // 3), random.randint(130, 240), random.randint(32, 60))
            b.pressed.connect(lambda name=name: self.chosen(name))
        self.box.show()

    def chosen(self, name):
        ok = name == self.names[self.page]
        say(step=self.page if ok else -1, button=name, at=time.monotonic())
        if ok:
            self.page += 1
            QtCore.QTimer.singleShot(0, self.next_page)

    def pop_up(self):
        box = QtWidgets.QDialog(self)
        box.setWindowTitle("Update")
        rows = QtWidgets.QVBoxLayout(box)
        rows.addWidget(QtWidgets.QLabel("An update is available. You can do it now or later."))
        line = QtWidgets.QHBoxLayout()
        rows.addLayout(line)
        shown = time.monotonic()
        for name in random.sample(["Update now", "Later"], 2):
            b = QtWidgets.QPushButton(name)
            b.setMinimumSize(random.randint(110, 240), random.randint(34, 60))
            b.pressed.connect(lambda name=name: say(popup=shown, button=name, pressed=time.monotonic()))
            b.clicked.connect(box.close)
            line.addWidget(b)
        box.show()
        QtCore.QTimer.singleShot(8000, box.close)

    def surprise(self, p):
        box = self.shown = QtWidgets.QDialog(self)
        box.setWindowTitle(p["title"])
        rows = QtWidgets.QVBoxLayout(box)
        text = QtWidgets.QLabel(p["text"], wordWrap=True)
        text.setMinimumWidth(random.randint(360, 560))
        rows.addWidget(text)
        line = QtWidgets.QHBoxLayout()
        rows.addLayout(line)
        shown = time.monotonic()
        for name in random.sample(p["buttons"], len(p["buttons"])):
            b = QtWidgets.QPushButton(name.replace("&", "&&"))
            b.setMinimumHeight(random.randint(30, 48))
            b.pressed.connect(lambda name=name: say(popup=shown, button=name, pressed=time.monotonic()))
            b.clicked.connect(box.accept)  # no second message
            line.addWidget(b)
        box.rejected.connect(lambda: say(popup=shown, button="X", pressed=time.monotonic()))  # the X of the window
        box.show()
        box.move(random.randint(0, max(1, self.width() - 700)), random.randint(0, max(1, self.height() - 300)))
        QtCore.QTimer.singleShot(9000, box.accept)

    def end_squares(self):
        self.square = None
        self.update()
        say(squares=self.hits, misses=self.misses)

    def flip(self):
        self.on = not self.on
        say(flip=time.monotonic())
        self.update()

    def step(self):
        self.shade = (self.shade + 40) % 256
        self.update()
        if time.monotonic() > self.until:
            self.spin.stop()
            say(painted=self.painted)

    def paintEvent(self, _ev):
        self.painted += 1
        p = QtGui.QPainter(self)
        if self.square is not None:
            p.fillRect(self.rect(), QtGui.QColor("#202020"))
            p.fillRect(self.square, QtGui.QColor("#2f80ed"))
            return
        p.fillRect(self.rect(), QtGui.QColor("#1f9d55" if self.on else "#b3261e"))
        p.fillRect(0, 0, self.width(), self.height() // 8, QtGui.QColor(self.shade, self.shade, self.shade))
        p.setPen(QtGui.QColor("white"))
        p.setFont(QtGui.QFont("Sans", 22))
        p.drawText(self.rect().adjusted(0, self.height() * 3 // 4, 0, 0), QtCore.Qt.AlignmentFlag.AlignCenter,
                   "SkyClaude speed test. Please do not touch the mouse. Esc twice stops it.")

    def mousePressEvent(self, ev):
        if self.square is not None:
            if self.square.contains(ev.position().toPoint()):
                self.hits += 1
                self.next_square()
            else:
                self.misses += 1
            return
        say(press=time.monotonic())


app = QtWidgets.QApplication([])
w = Target()
w.showFullScreen()
QtCore.QTimer.singleShot(700, lambda: say(ready=time.monotonic()))


def read():
    for line in sys.stdin:
        w.order.emit(line.strip())
    w.order.emit("quit")


threading.Thread(target=read, daemon=True).start()
app.exec()
