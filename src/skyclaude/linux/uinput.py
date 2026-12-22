"""Live mouse and keyboard output through /dev/uinput. Only used with --live.

Both virtual devices carry DEVICE_PREFIX in their name, so the input monitor
can tell agent input from user input.
"""
from __future__ import annotations

import glob
import re
import subprocess
import threading
import time
from pathlib import Path

from ..act.events import SCROLL_PX_PER_LINE, OSEvent
from .kwin import desktop_bounds, screen_locked

DEVICE_PREFIX = "skyclaude-virtual"
LOCK_CHECK_S = 0.25
PX_PER_NOTCH = 100  # what one wheel notch scrolls in most Linux apps, roughly

# skyclaude key name -> evdev KEY_ name ("delete" is Backspace, as in act/keys.py)
KEYS = {
    "=": "EQUAL", "-": "MINUS", "]": "RIGHTBRACE", "[": "LEFTBRACE", "'": "APOSTROPHE", ";": "SEMICOLON",
    "\\": "BACKSLASH", ",": "COMMA", "/": "SLASH", ".": "DOT", "`": "GRAVE",
    "return": "ENTER", "tab": "TAB", "space": "SPACE", "delete": "BACKSPACE", "escape": "ESC",
    "forwarddelete": "DELETE", "home": "HOME", "end": "END", "pageup": "PAGEUP", "pagedown": "PAGEDOWN",
    "left": "LEFT", "right": "RIGHT", "down": "DOWN", "up": "UP", "help": "HELP", "capslock": "CAPSLOCK",
    "volumeup": "VOLUMEUP", "volumedown": "VOLUMEDOWN", "mute": "MUTE",
    "cmd": "LEFTMETA", "shift": "LEFTSHIFT", "option": "LEFTALT", "control": "LEFTCTRL",
    "rightcmd": "RIGHTMETA", "rightshift": "RIGHTSHIFT", "rightoption": "RIGHTALT", "rightcontrol": "RIGHTCTRL",
}
SHIFTED = dict(zip('!@#$%^&*()_+{}|:"~<>?', "1234567890-=[]\\;'`,./"))
PLAIN_NAMED = {" ": "space", "\n": "return", "\t": "tab"}


def key_name(key: str) -> str:
    """evdev constant name for a skyclaude key name."""
    if key in KEYS:
        return "KEY_" + KEYS[key]
    if (len(key) == 1 and key.isascii() and key.isalnum()) or (key[:1] == "f" and key[1:].isdigit()):
        return "KEY_" + key.upper()
    raise ValueError(f"key {key!r} is not available on Linux")


def char_key(ch: str) -> tuple[str, bool] | None:
    """(key name, shift) that types `ch` on a US-style layout, or None."""
    if ch in PLAIN_NAMED:
        return PLAIN_NAMED[ch], False
    if ch in SHIFTED:
        return SHIFTED[ch], True
    if ch.isascii() and ch.isalpha():
        return ch.lower(), ch.isupper()
    if (ch.isascii() and ch.isdigit()) or (len(ch) == 1 and ch in KEYS):
        return ch, False
    return None


def text_runs(text: str) -> list[tuple[bool, str]]:
    """Split into (typable, run) so only odd characters go through the clipboard."""
    runs: list[tuple[bool, str]] = []
    for ch in text:
        ok = char_key(ch) is not None
        if runs and runs[-1][0] == ok:
            runs[-1] = (ok, runs[-1][1] + ch)
        else:
            runs.append((ok, ch))
    return runs


def notches(lines: int) -> int:
    """Scroll lines from act/events.py -> wheel notches, at least one."""
    if not lines:
        return 0
    n = max(1, round(abs(lines) * SCROLL_PX_PER_LINE / PX_PER_NOTCH))
    return n if lines > 0 else -n


def _clipboard(*cmd: str, data: bytes | None = None, read: bool = False) -> bytes | None:
    """Run a wl-clipboard tool. None if it failed (for example: nothing copied)."""
    out = subprocess.run(cmd, input=data, stdout=subprocess.PIPE if read else subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, timeout=5, check=False)
    return out.stdout if read and out.returncode == 0 else None


def clipboard_type(types: list[str]) -> str | None:
    """The one type worth saving: plain text, else a picture, else the first."""
    for want in ("text/plain;charset=utf-8", "text/plain", "image/png"):
        if want in types:
            return want
    return types[0] if types else None


def _read_clipboard() -> tuple[str, bytes] | None:
    mime = clipboard_type((_clipboard("wl-paste", "--list-types", read=True) or b"").decode().split("\n")[:-1])
    data = _clipboard("wl-paste", "--no-newline", "--type", mime, read=True) if mime else None
    return (mime, data) if mime and data is not None else None


SAME_KEY_S = 0.13  # between two equal keys in a calculation


class UInputBackend:
    name = "uinput"

    def __init__(self) -> None:
        from evdev import AbsInfo, UInput
        from evdev import ecodes as e

        self.e = e
        self._unlocked_at = float("-inf")
        self.x0, self.y0, w, h = desktop_bounds()
        self.w, self.h = int(w), int(h)
        self.buttons = {"left": e.BTN_LEFT, "right": e.BTN_RIGHT, "middle": e.BTN_MIDDLE}
        try:
            self.mouse = UInput(
                {
                    e.EV_KEY: list(self.buttons.values()),
                    e.EV_ABS: [(e.ABS_X, AbsInfo(0, 0, self.w - 1, 0, 0, 0)), (e.ABS_Y, AbsInfo(0, 0, self.h - 1, 0, 0, 0))],
                    e.EV_REL: [e.REL_WHEEL, e.REL_HWHEEL],
                },
                name=f"{DEVICE_PREFIX}-pointer",
            )
            self.keyboard = UInput({e.EV_KEY: list(range(1, 249))}, name=f"{DEVICE_PREFIX}-keyboard")
        except Exception as exc:
            raise RuntimeError("cannot open /dev/uinput. Add yourself to the input group "
                               "(sudo usermod -aG input $USER), then log out and in") from exc
        self._tapped: dict[str, float] = {}
        time.sleep(0.6)  # KWin needs a moment to pick up new devices

    def close(self) -> None:
        self.mouse.close()
        self.keyboard.close()

    def _move(self, x: float, y: float, pause: float = 0.002) -> None:
        e = self.e
        px = min(max(int(x - self.x0), 0), self.w - 1)
        py = min(max(int(y - self.y0), 0), self.h - 1)
        # The kernel drops absolute values equal to the last ones we sent, but
        # the user may have moved the pointer since. Step one pixel off first.
        for ax, ay in ((px - 1 if px else 1, py - 1 if py else 1), (px, py)):
            self.mouse.write(e.EV_ABS, e.ABS_X, ax)
            self.mouse.write(e.EV_ABS, e.ABS_Y, ay)
            self.mouse.syn()
        if pause > 0:
            time.sleep(pause)

    def _key(self, name: str, down: bool) -> None:
        self.keyboard.write(self.e.EV_KEY, self.e.ecodes[key_name(name)], int(down))
        self.keyboard.syn()
        time.sleep(0.001)

    def _tap(self, name: str, shift: bool = False) -> None:
        if shift:
            self._key("shift", True)
        self._key(name, True)
        self._key(name, False)
        if shift:
            self._key("shift", False)

    def _caps_lock(self) -> bool:
        """Caps Lock light on any keyboard (0.1 ms; opening each device took 400 ms)."""
        for path in glob.glob("/sys/class/leds/*capslock/brightness"):
            try:
                if Path(path).read_text().strip() != "0":
                    return True
            except OSError:
                pass
        return False

    in_field = False  # the keyboard is in a text field: no calculator

    def _type(self, text: str) -> None:
        caps = self._caps_lock()
        # A calculator shows each key as a button press of 0.1 s and loses the
        # second 7 of "77" if it comes sooner. Normal text has no such limit.
        sums, last = not self.in_field and bool(re.fullmatch(r"[\d+\-*/().,=%^\s]+", text)), self._tapped
        for typable, run in text_runs(text):
            if not typable:
                self._paste(run)
                continue
            for ch in run:
                self._refuse_when_locked()
                name, shift = char_key(ch)  # type: ignore[misc]
                if sums:
                    time.sleep(max(0.0, last.get(ch, 0.0) + SAME_KEY_S - time.monotonic()))
                    last[ch] = time.monotonic()
                self._tap(name, shift != (caps and ch.isalpha()))

    def _restore_clipboard_later(self, saved: tuple[str, bytes] | None, delay: float = 0.18) -> None:
        """Restore the previous clipboard in the background so paste returns immediately."""
        def _run() -> None:
            time.sleep(delay)
            if saved is None:
                _clipboard("wl-copy", "--clear")
            else:
                _clipboard("wl-copy", "--type", saved[0], data=saved[1])
        threading.Thread(target=_run, daemon=True).start()

    def _paste(self, text: str) -> None:
        """Characters a US-style layout cannot type. Puts the old clipboard back."""
        saved = _read_clipboard()
        _clipboard("wl-copy", data=text.encode())
        time.sleep(0.025)
        self._key("control", True)
        self._tap("v")
        self._key("control", False)
        self._restore_clipboard_later(saved)

    def paste_text(self, text: str) -> None:
        """Quick write: the whole text in one Ctrl+V, so that a new line never presses Enter."""
        self._refuse_when_locked()
        self._paste(text)

    PICTURE_S = 20.0

    def paste_picture(self, png: bytes) -> None:
        """A drawing of Claude. It waits on the clipboard for a second Ctrl+V, for example after a click into the right place."""
        self._refuse_when_locked()
        saved = _read_clipboard()
        if saved is not None and saved == getattr(self, "_drawing", None):
            saved = self._before_drawing  # the drawing before this one
        self._drawing, self._before_drawing = ("image/png", png), saved
        _clipboard("wl-copy", "--type", "image/png", data=png)
        time.sleep(0.15)
        self._key("control", True)
        self._tap("v")
        self._key("control", False)

        def later() -> None:
            time.sleep(self.PICTURE_S)
            if _read_clipboard() == ("image/png", png):  # you copied nothing in the meantime
                self._restore_clipboard_later(saved, 0.0)
        threading.Thread(target=later, daemon=True).start()

    _staged: tuple | None = None  # the clipboard before stage_paste

    def stage_paste(self, text: str) -> None:
        """Quick write: the text waits on the clipboard, so that paste_staged() only presses Ctrl+V."""
        if self._staged is None:
            self._staged = (_read_clipboard(),)
        _clipboard("wl-copy", data=text.encode())

    def paste_staged(self) -> None:
        self._refuse_when_locked()
        self._key("control", True)
        self._tap("v")
        self._key("control", False)
        if self._staged is not None:
            saved, self._staged = self._staged[0], None
            self._restore_clipboard_later(saved)

    def unstage(self) -> None:
        if self._staged is None:
            return
        saved, self._staged = self._staged[0], None
        if saved is None:
            _clipboard("wl-copy", "--clear")
        else:
            _clipboard("wl-copy", "--type", saved[0], data=saved[1])

    def fix_tail(self, back: int, text: str) -> None:
        """Quick write: take back the last characters (Backspace), then add text."""
        for _ in range(back):
            self._tap("delete")  # the name of Backspace here
        if text:
            self._paste(text)

    def selected_text(self) -> str:
        """Ctrl+C with a mark on the clipboard: if the mark stays, nothing is selected. The old clipboard comes back."""
        self._refuse_when_locked()
        saved, mark = _read_clipboard(), "\u2063skyclaude-mark\u2063"
        _clipboard("wl-copy", data=mark.encode())
        time.sleep(0.05)
        self._key("control", True)
        self._tap("c")
        self._key("control", False)
        text = ""
        for _ in range(10):
            time.sleep(0.03)
            got = (_clipboard("wl-paste", "--no-newline", "--type", "text/plain", read=True) or b"").decode(errors="replace")
            if got and got != mark:
                text = got
                break
        if saved is None:
            _clipboard("wl-copy", "--clear")
        else:
            _clipboard("wl-copy", "--type", saved[0], data=saved[1])
        return text

    def press_now(self, button: str = "left") -> float:
        """Click where the pointer is, with no pauses before it. Time of the press."""
        self._refuse_when_locked()
        self.mouse.write(self.e.EV_KEY, self.buttons[button], 1)
        self.mouse.syn()
        pressed = time.monotonic()
        time.sleep(0.02)
        self.mouse.write(self.e.EV_KEY, self.buttons[button], 0)
        self.mouse.syn()
        return pressed

    def click_at(self, x: float, y: float, pause: float = 0.002) -> None:
        """One fast left click: about 6 ms."""
        self._refuse_when_locked()
        self._move(x, y, pause=pause)
        for down in (1, 0):
            self.mouse.write(self.e.EV_KEY, self.buttons["left"], down)
            self.mouse.syn()
            time.sleep(0.002)

    def move_to(self, x: float, y: float) -> None:
        self._move(x, y, pause=0.0)

    def _refuse_when_locked(self) -> None:
        """Never type or click into the lock screen's password field."""
        if time.monotonic() - self._unlocked_at < LOCK_CHECK_S:
            return
        if screen_locked():
            raise RuntimeError("the screen is locked")
        self._unlocked_at = time.monotonic()

    def post(self, ev: OSEvent) -> None:
        e = self.e
        if ev.kind not in {"sleep", "key_up", "mouse_up"}:  # releasing is always allowed
            self._refuse_when_locked()
        if ev.kind == "sleep":
            time.sleep(ev.ms / 1000.0)
        elif ev.kind in {"mouse_move", "mouse_drag", "mouse_down", "mouse_up"}:
            if ev.x is not None and ev.y is not None:
                self._move(ev.x, ev.y)
            if ev.kind in {"mouse_down", "mouse_up"}:
                self.mouse.write(e.EV_KEY, self.buttons[ev.button], int(ev.kind == "mouse_down"))
                self.mouse.syn()
                time.sleep(0.004)
        elif ev.kind in {"key_down", "key_up"}:
            self._key(ev.key, ev.kind == "key_down")  # type: ignore[arg-type]
        elif ev.kind == "unicode":
            self._type(ev.text or "")
        elif ev.kind == "scroll":
            # events.py: negative dy = down and negative dx = right. evdev: positive HWHEEL = right.
            for code, n in ((e.REL_WHEEL, notches(ev.dy)), (e.REL_HWHEEL, -notches(ev.dx))):
                for _ in range(abs(n)):
                    self.mouse.write(e.EV_REL, code, 1 if n > 0 else -1)
                    self.mouse.syn()
                    time.sleep(0.004)
        else:
            raise ValueError(f"unknown event kind {ev.kind}")
