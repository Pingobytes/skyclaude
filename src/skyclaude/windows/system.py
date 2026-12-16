"""Volume, media and lock on Windows, with the keys that every keyboard has.
The rest raises an error, and then Claude does it by hand."""
from __future__ import annotations

import ctypes

from . import desk
from .sendinput import _key, _send

NEXT, PREVIOUS, PLAY_PAUSE, VOLUME_UP, VOLUME_DOWN = 0xB0, 0xB1, 0xB3, 0xAF, 0xAE


def _press(code: int, times: int = 1) -> None:
    for _ in range(times):
        _send(_key(code, True), _key(code, False))


def volume(value: str) -> None:
    if value in {"up", "down"}:
        _press(VOLUME_UP if value == "up" else VOLUME_DOWN, 4)  # one press is 2 %
    else:
        _press(VOLUME_DOWN, 50)
        _press(VOLUME_UP, round(min(100, int(value)) / 2))


def media(value: str, seconds: int = 0) -> None:
    if value not in {"next", "previous"}:
        raise RuntimeError("Windows has one key for play and pause; look at the player first")
    _press(NEXT if value == "next" else PREVIOUS)


def lock(_value: str) -> None:
    ctypes.windll.user32.LockWorkStation()


def desktop(_value: str) -> None:
    for w in desk.windows():
        if not w["minimized"]:
            desk.window_action(w["id"], "minimize")


def remind(seconds: int, text: str) -> bool:
    return False


def _no(*_a) -> None:
    raise RuntimeError("not possible without a click on Windows")


playing = sound = microphone = brightness = theme = nightlight = screenshot = private_window = _no
