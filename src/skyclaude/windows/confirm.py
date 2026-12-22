"""Ask before a serious action with a Windows message box. The default button is No."""
from __future__ import annotations

import asyncio
import os
import threading
import time

from . import desk

TITLE = "SkyClaude: is this OK?"
YES, NO, ANSWER_S = 6, 7, 60
FLAGS = 0x4 | 0x30 | 0x100 | 0x10000 | 0x40000  # yes/no, warning, No is the default, in front, on top


def accepted(answer: int, elapsed: float) -> bool:
    """Only a deliberate Yes. No, Esc, a timeout and errors mean no."""
    return answer == YES and elapsed > 0.4


def _box() -> int | None:
    h = desk.user.FindWindowW("#32770", TITLE)
    return h if h and desk._pid(h) == os.getpid() else None


def _on_top() -> None:
    """The flags alone do not do it if another window came to the front in the same moment."""
    end = time.monotonic() + 3
    while time.monotonic() < end and not (box := _box()):
        time.sleep(0.02)
    for _ in range(3):
        if box and desk.user.IsWindow(box):
            desk.user.SetWindowPos(box, desk.W.HWND(-1), 0, 0, 0, 0, 0x0043)  # topmost, same place and size, show
            desk._focus(box)
            time.sleep(0.4)


def ask(text: str) -> int:
    threading.Thread(target=_on_top, name="skyclaude-question", daemon=True).start()
    f = desk.user.MessageBoxTimeoutW
    f.argtypes = [desk.W.HWND, desk.W.LPCWSTR, desk.W.LPCWSTR, desk.W.UINT, desk.W.WORD, desk.W.DWORD]
    return f(None, text, TITLE, FLAGS, 0, ANSWER_S * 1000)


def dismiss() -> None:
    """Answer No for the user: the request was stopped, or SkyClaude quits."""
    if box := _box():
        desk.user.PostMessageW(desk.W.HWND(box), 0x0111, NO, 0)  # WM_COMMAND


def make_confirm(monitor=None):
    async def confirm(cmd, verdict, hint="") -> bool:
        text = f"{verdict.reason}\n\nSkyClaude stopped before this step: {cmd.raw[:300]}\n\nMust SkyClaude do it? {hint}"
        if monitor is not None:
            monitor.paused = True  # answering is not an interruption; Esc twice still counts
        start = time.monotonic()
        try:
            ok = accepted(await asyncio.to_thread(ask, text), time.monotonic() - start)
            if ok:
                await asyncio.sleep(0.4)  # focus returns to the app
            return ok
        except OSError:
            return False
        except asyncio.CancelledError:
            dismiss()
            raise
        finally:
            if monitor is not None:
                monitor.paused = False

    return confirm
