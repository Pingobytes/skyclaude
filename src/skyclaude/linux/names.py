"""This side of names_worker.py: which named buttons does the active window have?"""
from __future__ import annotations

import json
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import kwin

WORKER = Path(__file__).with_name("names_worker.py")
PYTHON = "/usr/bin/python3"


@dataclass(frozen=True)
class Item:
    role: str
    name: str
    x: float  # desktop coordinates
    y: float
    w: float
    h: float
    window: str = ""
    state: str = ""  # "on" or "off"

    @property
    def center(self) -> tuple[float, float]:
        return self.x + self.w / 2, self.y + self.h / 2


@dataclass(frozen=True)
class Text:
    """Fixed text of a window, in desktop coordinates."""
    text: str
    x: float
    y: float
    w: float
    h: float


@dataclass(frozen=True)
class Seen:
    """One reading of one window."""
    window: str
    t: float  # when the reading began
    items: tuple[Item, ...]
    texts: tuple[Text, ...] = ()
    dialogs: int = 0
    fields: int = 0
    typed: tuple[bool, ...] = ()  # for each text of the question: does it stand in a field?
    place: str = ""
    far: tuple[str, ...] | None = None  # texts of a web page outside the picture; None: not read
    shown: tuple = ()  # its rows in the picture, if there are others: like hidden, id 0
    hidden: tuple = ()  # rows of a web page outside the picture: ((text,), (name, id, role, state), ...)


class Names:
    command = [PYTHON, "-I", str(WORKER)]
    missing = "button names are not available (needs python3-gi and gir1.2-atspi-2.0)"
    desk = kwin

    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._n = 0
        self.items: list[Item] = []  # the newest answer
        self.window = ""
        self.t = 0.0
        self.ms = 0
        self.focus = ""  # "text": a text field of that window has the keyboard
        self.place = ""  # program and title of that window
        self.seen: Seen | None = None  # the newest answer with the texts of the window

    def start(self, timeout: float = 3.0) -> "Names":
        self.proc = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        if not self._line(timeout):
            self.stop()
            raise RuntimeError(self.missing)
        return self

    def _line(self, timeout: float) -> dict | None:
        timer = threading.Timer(timeout, self.proc.kill)
        timer.start()
        try:
            line = self.proc.stdout.readline()
            return json.loads(line) if line else None
        except ValueError:
            return None
        finally:
            timer.cancel()

    def look(self, typed: tuple[str, ...] = (), far: bool = False) -> Seen | None:
        """A new reading with everything that the window shows."""
        with self._lock:
            self._read(typed, far)
            return self.seen

    def read(self) -> list[Item]:
        """Blocking, 10 to 150 ms. Empty if the application has no tree."""
        with self._lock:
            return self._read(far=True)

    def _read(self, typed: tuple[str, ...] = (), far: bool = False) -> list[Item]:
        if not self._alive():
            self.items, self.window, self.seen = [], "", None
            return []
        win = self.desk.active_place()
        if win is None:
            self.items, self.window, self.seen = [], "", None
            return []
        self._n += 1
        self.focus = ""
        began = time.monotonic()
        try:
            self.proc.stdin.write(json.dumps({"n": self._n, **{k: win[k] for k in ("id", "pid", "title", "client", "buffer")}, **({"typed": typed} if typed else {}), **({"far": True} if far else {})}).encode() + b"\n")
            self.proc.stdin.flush()
            msg = self._line(3.0)
        except OSError:
            msg = None
        after = self.desk.active_place()
        if msg is None or after is None or any(after[k] != win[k] for k in ("id", "client")):
            self.items, self.window, self.seen = [], "", None  # old names must not be used for a safety decision
            return []  # the window moved or changed while we read it
        self.items = [Item(*i[:6], window=win["id"], state=i[6] if len(i) > 6 else "") for i in msg["items"]]
        self.focus = msg.get("focus", "")
        self.window, self.t, self.ms, self.place = win["id"], began, msg.get("ms", 0), f"{win.get('app', '')} {win['title']}"
        self.seen = Seen(win["id"], began, tuple(self.items), tuple(Text(*t) for t in msg.get("texts", ())), msg.get("dialogs", 0),
                         msg.get("fields", 0), tuple(msg.get("typed", ())), self.place,
                         tuple(t[0] for t in msg["far"]) if msg.get("far") is not None else None, *(tuple(tuple(tuple(p) for p in row) for row in msg.get(k, ())) for k in ("shown", "hidden")))
        return self.items

    def ready_list(self, x: float, y: float, option: str) -> tuple[str, str] | None:
        """(option, the key that chooses it) after the drop-down list at this place got the keyboard, or None: open it with a click."""
        with self._lock:
            win = self.desk.active_place() if self._alive() else None
            if win is None:
                return None
            self._n += 1
            try:
                self.proc.stdin.write(json.dumps({"n": self._n, "list": [x, y], "option": option, **{k: win[k] for k in ("id", "pid", "title", "client", "buffer")}}).encode() + b"\n")
                self.proc.stdin.flush()
                msg = self._line(3.0)
            except OSError:
                msg = None
            return (msg["option"], msg["key"]) if msg and "key" in msg else None

    def press(self, window: str, number: int, name: str) -> str:
        """Press a button outside the picture. Empty, or why not."""
        with self._lock:
            if self.proc is None or self.proc.poll() is not None or self.desk.active_id() != window:
                return "another window is active now"
            self._n += 1
            try:
                self.proc.stdin.write(json.dumps({"n": self._n, "press": number, "name": name}).encode() + b"\n")
                self.proc.stdin.flush()
                msg = self._line(3.0)
            except OSError:
                msg = None
            return "the program did not answer" if msg is None else msg.get("error", "")

    started = 0.0

    def _alive(self) -> bool:
        """A program that does not answer ends the worker (3 s). The next question starts a new one."""
        if self.proc is None:
            return False
        if self.proc.poll() is None:
            return True
        if time.monotonic() - self.started < 20:
            return False
        self.started = time.monotonic()
        self.proc = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        return self._line(3.0) is not None

    def stop(self) -> None:
        if self.proc is not None:
            try:
                self.proc.stdin.close()  # it puts the accessibility switch back
                self.proc.wait(1.5)
            except (OSError, subprocess.TimeoutExpired):
                self.proc.kill()
                self.proc.wait()


def same_name(a: str, b: str) -> bool:
    def plain(s: str) -> str:
        return " ".join(s.lower().replace("&", " and ").replace("_", "").rstrip(" .…:").split())

    return plain(a) == plain(b)


def close_name(a: str, b: str) -> bool:
    """Prefix/substring match for truncated browser tabs and long labels (never short words)."""
    def plain(s: str) -> str:
        return " ".join(s.lower().replace("&", " and ").replace("_", "").rstrip(" .…:").split())

    pa, pb = plain(a), plain(b)
    if not pa or not pb:
        return False
    if pa == pb:
        return True
    short, long = (pa, pb) if len(pa) <= len(pb) else (pb, pa)
    if len(short) < 6 or (len(short) < 8 and len(short.split()) < 2):
        return False
    return long.startswith(short) or (len(short) >= 10 and short in long)
