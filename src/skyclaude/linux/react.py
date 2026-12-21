"""React to new things on the screen with the lines that Claude wrote before (`expect`), without Claude.

The text reader says what is new, the program says which buttons it has (a game does not: then each short text can be one), the
quick mind (quick.py) recognises the line that fits, and the button is clicked. Whatever is not clear stays there for Claude.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from ..desktop import kwin
from ..safety.plain import SYSTEM_WINDOWS
from .names import same_name
from .quick import Choice, Line

ROLES = {"button", "link", "list item", "radio button", "toggle button", "check box", "menu item", "page tab", "icon", "switch", "table cell"}
SAME_S = 1.5  # the same thing with the same buttons: only once in this time
GHOST_S = 0.6
WINDOW_TRIES = 25  # times 3 ms
FAST_MOST = 6  # buttons: a dialog. More: a part of a program, where the larger local model guesses too much
WINDOW_MOST = 25  # more names than this: a whole program, not a message


@dataclass
class News:
    """What is new, in pixels of the video. lines, labels: [(text, (x, y, w, h)), ...]"""
    lines: list
    labels: list
    box: tuple | None  # None: a whole window that just got the keyboard
    t: float
    window: dict | None = None  # from kwin.WindowWatch: read its names, there is no picture yet


@dataclass
class Pressed:
    """Looks like a rule of eyes.py for the one who writes the report."""
    text: str
    count: int = 0
    once: bool = False


@dataclass
class Reactor:
    quick: object
    names: object  # linux/names.py or None
    place: Callable[[float, float], tuple[float, float]]  # pixels of the video -> desktop
    click: Callable[[float, float], None]
    stopped: Callable[[], bool]
    idle: Callable[[], float]  # seconds since your last key or mouse movement
    report: Callable[..., None]
    own: set = field(default_factory=set)
    last: dict = field(default_factory=lambda: {"id": None, "below": [], "t": float("-inf"), "at": (0.0, 0.0), "checks": 0})
    lines: dict[str, Line] = field(default_factory=dict)
    count: int = 0
    decided_at: float = float("-inf")  # the quick mind answered (Claude's next look waits for it)
    answer: tuple = ("", "")  # what it did then, and the title of the window
    log: Callable[..., None] = lambda **_: None
    fast: object = None  # optional Tier-2 local reasoner (linux/fast_brain.py)
    goal: str = ""  # full user goal for Tier-2 reasoning

    def __post_init__(self) -> None:
        self._wake, self._new, self._thread, self._done, self._left = threading.Event(), None, None, {}, (None, 0.0)

    @property
    def active(self) -> bool:
        """Only while lines that Claude wrote wait. Without them the local model once pressed 14 buttons in one session
        that nobody had asked for: it read the whole page of a program and guessed from the task."""
        return bool(self.lines)

    def _ensure_thread(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="skyclaude-react", daemon=True)
            self._thread.start()

    def add(self, line: Line) -> None:
        self.lines[line.when.lower()] = line
        self._ensure_thread()

    def clear(self) -> None:
        self.lines = {}
        self.goal = ""
        self._wake.set()

    def see(self, news: News) -> None:
        """Only the newest matters."""
        self._new = news
        self._wake.set()

    def window(self, info: dict) -> None:
        """A window got the keyboard: its names come long before a picture of it is read (kwin.WindowWatch)."""
        if self.active and not self.stopped() and info.get("pid") not in self.own:
            self.see(News([], [], None, info["t"], info))

    def _run(self) -> None:
        while self.active:
            self._wake.wait(1.0)
            self._wake.clear()
            news, self._new = self._new, None
            if news is None or not self.active or self.stopped():
                continue
            try:
                self.handle(news)
            except Exception as exc:  # Claude still looks
                self.log(error=str(exc)[:200])

    def things(self, news: News) -> tuple[str, str, list[tuple[str, float, float]], str]:
        """(title, text, [(button, x, y on the desktop)], id of the window if the program itself named them)"""
        if news.window is not None:
            return self._window_things(news.window)
        x, y, w, h = news.box
        (x1, y1), (x2, y2) = self.place(x, y), self.place(x + w, y + h)
        inside = lambda i: x1 - 8 <= i.x + i.w / 2 <= x2 + 8 and y1 - 8 <= i.y + i.h / 2 <= y2 + 8  # noqa: E731
        seen = self.names.look() if self.names is not None else None
        if seen is not None and (items := [i for i in seen.items if i.role in ROLES and i.name.strip() and inside(i)]):
            texts = " ".join(t.text for t in seen.texts if inside(t)) or " ".join(t for t, _ in news.lines if not any(same_name(t, i.name) for i in items))
            title = next((t for t in [seen.place.split(" ", 1)[-1]] if seen.dialogs or len(seen.items) <= 8), "")
            return title, texts, [(i.name, i.x + i.w / 2, i.y + i.h / 2) for i in items], seen.window
        # A game, or a window that has no names yet: each short text can be a button, but not the title bar.
        over = kwin.title_at((x1 + x2) / 2, (y1 + y2) / 2)
        if over is None:  # it closed again
            return "", "", [], ""
        below = lambda b: self.place(0, b[1] + b[3] / 2)[1] >= over["top"]  # noqa: E731
        title, rows = over["title"], [(t, b) for t, b in news.lines if below(b)]
        labels = sorted(((t, b) for t, b in news.labels if below(b) and len(t) > 1), key=lambda i: (round(i[1][1] / 12), i[1][0]))
        if y1 > over["top"] + 60 or not title:
            title = ""  # something inside a larger window
            if len(labels) > 1 and rows and labels[0][0] == rows[0][0]:
                title, rows, labels = rows[0][0], rows[1:], labels[1:]
        text = " ".join(t for t, b in rows if not any(same_name(t, name) or b[1] <= at[1] + at[3] / 2 <= b[1] + b[3] for name, at in labels))
        return title, text, [(t, *self.place(bx + bw / 2, by + bh / 2)) for t, (bx, by, bw, bh) in labels], ""

    def _window_things(self, info: dict) -> tuple[str, str, list[tuple[str, float, float]], str]:
        """A small window or a dialog with named buttons; anything else waits for the text reader."""
        for _ in range(WINDOW_TRIES):
            seen = self.names.look() if self.names is not None else None
            if seen is not None and seen.window == info["id"] and seen.items:
                break
            time.sleep(0.003)  # the program names its buttons a moment after the window shows
        else:
            return "", "", [], ""
        items = [i for i in seen.items if i.role in ROLES and i.name.strip()]
        if not items or len(seen.items) > WINDOW_MOST and not (seen.dialogs or info.get("dialog")):
            return "", "", [], ""
        title = seen.place.split(" ", 1)[-1]
        return title, " ".join(t.text for t in seen.texts), [(i.name, i.x + i.w / 2, i.y + i.h / 2) for i in items], seen.window

    def handle(self, news: News) -> None:
        if news.t < self.last["t"]:  # the picture is older than the last click: that can be gone
            return
        title, text, buttons, window = self.things(news)
        buttons = list({b[0].lower(): b for b in reversed(buttons)}.values())[::-1]
        key, now = (text[:80], tuple(b[0] for b in buttons)), time.monotonic()
        if not buttons or now - self._done.get(key, float("-inf")) < SAME_S or SYSTEM_WINDOWS.search(title):
            return
        if self._left[0] == (*key, *self.lines, self.goal) and now - self._left[1] < 5:  # the same again: the answer would be the same
            return
        if not self.active:  # cleared a moment ago
            return
        rules = list(self.lines.values())
        if rules and self.quick is not None:
            got, tier = self.quick.decide(rules, title, text, [b[0] for b in buttons]), 1
        else:
            got, tier = Choice("unsure"), 0
        if got.do == "unsure" and len(buttons) <= FAST_MOST and self.fast is not None and self.fast.ready() and self.goal and (window or time.monotonic() - news.t < 0.5):
            try:
                got, tier = self.fast.decide(self.goal, title, text, [b[0] for b in buttons]), 2
            except Exception as exc:
                self.log(fast_error=str(exc)[:200])
        self.decided_at, self.answer = time.monotonic(), (got.do, title)
        self.log(do=got.do, tier=tier, text=text[:120], sure=round(got.sure, 2), ms=round(got.ms), line=got.line.when if got.line else "", title=title[:60], buttons=[b[0][:30] for b in buttons[:8]],
                 named=bool(window), read_ms=round((now - news.t) * 1000))
        if got.do != "press":
            self._left = (*key, *self.lines, self.goal), now
            return
        name, x, y = buttons[got.button]
        while self.idle() < 0.3:  # your hands come first
            if self.stopped() or time.monotonic() - news.t > 3 or self._new is not None:
                return
            time.sleep(0.05)
        over = kwin.window_at(x, y) or {}
        top, now = over.get("id"), time.monotonic()
        behind = top != self.last["id"] and top in self.last["below"]
        if (self.stopped() or not self.active or over.get("pid") in self.own or over.get("closing") or (window and top != window)
                or (top == self.last["id"] and now - self.last["t"] < 0.3 and abs(x - self.last["at"][0]) < 125 and abs(y - self.last["at"][1]) < 60)
                or (not window and behind and news.t - self.last["t"] < GHOST_S)):
            return
        self.click(x, y)
        self.last.update(id=top, below=over.get("below", []), t=now, at=(x, y), checks=0)
        self._done = {k: t for k, t in self._done.items() if now - t < SAME_S} | {key: now}
        self.count += 1
        self.report(Pressed(got.line.when, self.count), {"do": "click", "text": f"{got.line.when}: {name}"}, (time.monotonic() - news.t) * 1000)
