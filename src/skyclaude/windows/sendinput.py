"""Live mouse and keyboard output through SendInput. Only used with --live.

Each event carries desk.TAG, so that the input monitor can tell it from yours.
Windows does not let a normal program send input to a window that runs as
administrator. SkyClaude then says so; it never asks for more rights.
"""
from __future__ import annotations

import ctypes as C
import re
import time
from ctypes import wintypes as W

from ..act.events import OSEvent
from ..linux.uinput import LOCK_CHECK_S, SAME_KEY_S, notches
from . import desk
from .clipboard import paste, settled

VK = {
    "return": 0x0D, "tab": 0x09, "space": 0x20, "delete": 0x08, "escape": 0x1B, "forwarddelete": 0x2E, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "help": 0x2F, "capslock": 0x14,
    "volumeup": 0xAF, "volumedown": 0xAE, "mute": 0xAD, "cmd": 0x5B, "shift": 0xA0, "option": 0xA4, "control": 0xA2,
    "rightcmd": 0x5C, "rightshift": 0xA1, "rightoption": 0xA5, "rightcontrol": 0xA3,
    "=": 0xBB, "-": 0xBD, "]": 0xDD, "[": 0xDB, "'": 0xDE, ";": 0xBA, "\\": 0xDC, ",": 0xBC, "/": 0xBF, ".": 0xBE, "`": 0xC0,
    **{f"f{n}": 0x6F + n for n in range(1, 13)},
}
EXTENDED = {"forwarddelete", "home", "end", "pageup", "pagedown", "left", "up", "right", "down", "cmd", "rightcmd", "rightoption", "rightcontrol",
            "volumeup", "volumedown", "mute"}
KEY_UP, UNICODE = 0x2, 0x4
MOVE, WHEEL, HWHEEL, VIRTUAL, ABSOLUTE = 0x1, 0x800, 0x1000, 0x4000, 0x8000
KEY_S, SHIFT_S, CHARACTER_S = 0.008, 0.02, 0.03  # for programs that lose fast keys
SUMS = re.compile(r"[\d+\-*/().,=%^\s]+")
BUTTONS = {"left": (0x2, 0x4), "right": (0x8, 0x10), "middle": (0x20, 0x40)}


class MOUSEINPUT(C.Structure):
    _fields_ = [("dx", W.LONG), ("dy", W.LONG), ("data", W.DWORD), ("flags", W.DWORD), ("time", W.DWORD), ("extra", C.c_size_t)]


class KEYBDINPUT(C.Structure):
    _fields_ = [("vk", W.WORD), ("scan", W.WORD), ("flags", W.DWORD), ("time", W.DWORD), ("extra", C.c_size_t)]


class _U(C.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(C.Structure):
    _fields_ = [("type", W.DWORD), ("u", _U)]


def vk(key: str) -> int:
    """Virtual key code for a skyclaude key name."""
    if key in VK:
        return VK[key]
    if len(key) == 1 and key.isascii() and key.isalnum():
        return ord(key.upper())
    raise ValueError(f"key {key!r} is not available on Windows")


def _send(*events: INPUT) -> None:
    desk.user.SendInput.argtypes = [W.UINT, C.c_void_p, C.c_int]
    if desk.user.SendInput(len(events), (INPUT * len(events))(*events), C.sizeof(INPUT)) != len(events):
        raise RuntimeError("Windows refused the input")


def _mouse(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
    return INPUT(0, _U(mi=MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, desk.TAG)))


def _key(code: int, down: bool, extended: bool = False) -> INPUT:
    return INPUT(1, _U(ki=KEYBDINPUT(code, desk.user.MapVirtualKeyW(code, 0), (0 if down else KEY_UP) | int(extended), 0, desk.TAG)))


def tap(key: str) -> None:
    _send(_key(vk(key), True, key in EXTENDED), _key(vk(key), False, key in EXTENDED))


def tap_nothing() -> None:
    """A key code that no program uses."""
    _send(_key(0xE8, True), _key(0xE8, False))


def utf16(text: str) -> list[int]:
    data = text.encode("utf-16-le", "surrogatepass")
    return [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]


def grid(at: float, start: int, size: int) -> int:
    """Pixel -> the 0..65535 grid of SendInput. The middle of a pixel, so that rounding never hits its neighbor."""
    px = min(max(int(at - start), 0), size - 1)
    return int((px + 0.5) * 65536 / size)


def layout_key(ch: str, layout) -> tuple[int, bool] | None:
    """(virtual key, with shift) if one key of this layout gives the character. Not for AltGr and dead keys."""
    if ord(ch) > 0xFFFF:
        return None
    code = desk.user.VkKeyScanExW(W.WCHAR(ch), layout) & 0xFFFF
    if code == 0xFFFF or code >> 8 not in (0, 1) or desk.user.MapVirtualKeyExW(code & 0xFF, 2, layout) & 0x80000000:
        return None
    return code & 0xFF, bool(code >> 8)


class SendInputBackend:
    name = "sendinput"

    def __init__(self) -> None:
        self._unlocked_at = float("-inf")
        self._tapped: dict[str, float] = {}
        self._asked_at, self._blocked = float("-inf"), False
        self.bounds = desk.desktop_bounds()
        self.swapped = bool(desk.user.GetSystemMetrics(23))  # left and right are changed for a left-handed user

    def close(self) -> None:
        pass

    def _move(self, x: float, y: float, pause: float = 0.008) -> None:
        x0, y0, w, h = self.bounds = desk.desktop_bounds()
        _send(_mouse(MOVE | ABSOLUTE | VIRTUAL, grid(x, x0, w), grid(y, y0, h)))
        time.sleep(pause)

    def _button(self, button: str, down: bool) -> None:
        if self.swapped:
            button = {"left": "right", "right": "left"}.get(button, button)
        _send(_mouse(BUTTONS[button][0 if down else 1]))

    def _key(self, name: str, down: bool) -> None:
        _send(_key(vk(name), down, name in EXTENDED))
        time.sleep(0.004)

    def _tap(self, name: str, shift: bool = False) -> None:
        for key, down in ([("shift", True)] if shift else []) + [(name, True), (name, False)] + ([("shift", False)] if shift else []):
            self._key(key, down)

    def _type(self, text: str) -> None:
        """As characters: the keyboard layout does not matter. But the new kind of Windows program (Notepad of
        Windows 11) mixes up characters and loses fast keys, so there the text goes through the clipboard."""
        if desk.slow_with_keys() and not SUMS.fullmatch(text):
            for part in re.split(r"([\n\t])", text.replace("\r\n", "\n")):
                self._refuse()
                if len(part) < 4 or not paste(part, lambda: self._combo("control", "v")):
                    self._type_keys(part)
        else:
            self._type_keys(text)

    def paste_text(self, text: str) -> None:
        """Quick write: the whole text in one Ctrl+V, so that a new line never presses Enter."""
        self._refuse()
        if not paste(text, lambda: self._combo("control", "v")):
            self._type_keys(text)

    def fix_tail(self, back: int, text: str) -> None:
        """Quick write: take back the last characters (Backspace), then add text."""
        for _ in range(back):
            self._tap("delete")  # the name of Backspace here
        if text:
            self.paste_text(text)

    def selected_text(self) -> str:
        """Ctrl+C, read the text, put the old clipboard back. "" if nothing is selected."""
        from .clipboard import _Open, _read, _write

        self._refuse()
        settled()
        try:
            with _Open():
                old = _read()
        except OSError:
            return ""
        mine = desk.user.GetClipboardSequenceNumber()
        self._combo("control", "c")
        text = ""
        for _ in range(10):
            time.sleep(0.03)
            if desk.user.GetClipboardSequenceNumber() != mine:
                time.sleep(0.02)
                try:
                    with _Open():
                        got = dict(_read())
                        _write(old)
                except OSError:
                    break
                text = got.get(13, b"").decode("utf-16-le", errors="replace").split("\0")[0]
                break
        return text

    def _combo(self, held: str, key: str) -> None:
        self._key(held, True)
        time.sleep(0.01)
        self._tap(key)
        self._key(held, False)

    def _type_keys(self, text: str) -> None:
        """A calculator knows only keys of the keyboard, not characters."""
        sums, last = not getattr(self, "in_field", False) and bool(SUMS.fullmatch(text)), self._tapped  # in a text field there is no calculator
        slow, layout = desk.slow_with_keys(), desk.keyboard_layout()
        held = False  # Shift
        caps = bool(desk.user.GetKeyState(0x14) & 1)
        for ch in text.replace("\r\n", "\n"):
            self._refuse()
            if ch in "\n\t":
                if held:
                    self._shift(False)
                    held = False
                self._tap({"\n": "return", "\t": "tab"}[ch])
                continue
            if sums:  # it shows each key as a button press and loses the second 7 of "77" if it comes too soon
                time.sleep(max(0.0, last.get(ch, 0.0) + SAME_KEY_S - time.monotonic()))
                last[ch] = time.monotonic()
            code = layout_key(ch, layout) if (slow or sums) and not (caps and ch.isalpha()) else None
            if code is not None:
                key, shift = code
                if shift != held:
                    self._shift(shift)
                    held = shift
                _send(_key(key, True))
                if slow:
                    time.sleep(KEY_S)
                _send(_key(key, False))
                time.sleep(KEY_S if slow else 0.004)
                continue
            if held:
                self._shift(False)
                held = False
            units = utf16(ch)
            if slow:
                time.sleep(CHARACTER_S)  # the keys before it must be through
            _send(*[INPUT(1, _U(ki=KEYBDINPUT(0, u, UNICODE | up, 0, desk.TAG))) for up in (0, KEY_UP) for u in units])
            time.sleep(CHARACTER_S if slow else 0.004)
        if held:
            self._shift(False)

    def _shift(self, down: bool) -> None:
        """Programs ask for the state of Shift when they come to the key, not when we sent it. Give them time."""
        time.sleep(SHIFT_S)
        _send(_key(0xA0, down))
        time.sleep(SHIFT_S)

    def press_now(self, button: str = "left") -> float:
        self._refuse()
        self._button(button, True)
        pressed = time.monotonic()
        time.sleep(0.02)
        self._button(button, False)
        return pressed

    def click_at(self, x: float, y: float, pause: float = 0.002) -> None:
        self._refuse()
        self._move(x, y, pause=pause)
        for down in (True, False):
            self._button("left", down)
            time.sleep(0.005)

    def move_to(self, x: float, y: float) -> None:
        self._move(x, y, pause=0.0)

    def _refuse(self) -> None:
        """Never type or click into the lock screen. Say it if the window in front ignores us."""
        if time.monotonic() - self._unlocked_at < LOCK_CHECK_S:
            return
        if desk.screen_locked():
            raise RuntimeError("the screen is locked, or Windows asks for administrator rights")
        self._unlocked_at = time.monotonic()

    def _refuse_admin(self) -> None:
        if time.monotonic() - self._asked_at > LOCK_CHECK_S:
            self._asked_at, self._blocked = time.monotonic(), front_is_admin()
        if self._blocked:
            raise RuntimeError("the window in front runs as administrator, so Windows does not let SkyClaude type there")

    def post(self, ev: OSEvent) -> None:
        if ev.kind not in {"sleep", "key_up", "mouse_up"}:  # releasing is always allowed
            self._refuse()
        if ev.kind in {"key_down", "unicode"}:
            self._refuse_admin()
        if ev.kind == "key_down" and ev.key in {"c", "x", "v", "insert"}:
            settled()
        if ev.kind == "sleep":
            time.sleep(ev.ms / 1000.0)
        elif ev.kind in {"mouse_move", "mouse_drag", "mouse_down", "mouse_up"}:
            if ev.x is not None and ev.y is not None:
                self._move(ev.x, ev.y)
            if ev.kind in {"mouse_down", "mouse_up"}:
                self._button(ev.button, ev.kind == "mouse_down")
                time.sleep(0.03)
        elif ev.kind in {"key_down", "key_up"}:
            self._key(ev.key, ev.kind == "key_down")  # type: ignore[arg-type]
        elif ev.kind == "unicode":
            self._type(ev.text or "")
        elif ev.kind == "scroll":
            # events.py: negative dy = down and negative dx = right. Windows: positive wheel = up, positive hwheel = right.
            for flag, n in ((WHEEL, notches(ev.dy)), (HWHEEL, -notches(ev.dx))):
                for _ in range(abs(n)):
                    _send(_mouse(flag, data=120 if n > 0 else -120))
                    time.sleep(0.015)
        else:
            raise ValueError(f"unknown event kind {ev.kind}")


def _elevated(pid: int | None) -> bool | None:
    """Does this process run as administrator? None: Windows does not tell."""
    k, a = desk.kernel, C.WinDLL("advapi32")
    a.OpenProcessToken.argtypes = [W.HANDLE, W.DWORD, C.POINTER(W.HANDLE)]
    a.GetTokenInformation.argtypes = [W.HANDLE, C.c_int, C.c_void_p, W.DWORD, C.POINTER(W.DWORD)]
    k.GetCurrentProcess.restype = W.HANDLE
    proc = k.GetCurrentProcess() if pid is None else k.OpenProcess(0x1000, False, pid)
    if not proc:
        return None
    token, value, n = W.HANDLE(), W.DWORD(), W.DWORD()
    try:
        if not a.OpenProcessToken(proc, 8, C.byref(token)):
            return None
        try:
            return bool(value.value) if a.GetTokenInformation(token, 20, C.byref(value), 4, C.byref(n)) else None
        finally:
            k.CloseHandle(token)
    finally:
        if pid is not None:
            k.CloseHandle(proc)


def front_is_admin() -> bool:
    h = desk.user.GetForegroundWindow()
    return bool(h) and not _elevated(None) and _elevated(desk._pid(h)) is True
