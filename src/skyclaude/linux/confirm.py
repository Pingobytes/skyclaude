"""Ask before a risky action with a KDE dialog.

A terminal prompt would leave the terminal focused, so the next `type` would
go there. The dialog gives focus back to the app when it closes.
"""
from __future__ import annotations

import asyncio
import html
import time

ANSWER_S = 60.0
RUN = 1  # exit code of the "No" button, labelled "Do it" below


def accepted(returncode: int | None, elapsed: float) -> bool:
    """Only a deliberate press on "Do it". Esc, close, errors and crashes mean no.

    Enter presses the default button, "Don't do it". An exit faster than a
    person can answer is a kdialog failure, which can share exit code 1.
    """
    return returncode == RUN and elapsed > 0.4


def make_confirm(monitor=None):
    async def confirm(cmd, verdict, hint="") -> bool:
        text = f"<b>{html.escape(verdict.reason)}</b><br><br>SkyClaude stopped before this step: {html.escape(cmd.raw[:300])}<br><br>{html.escape(hint)}"
        if monitor is not None:
            monitor.paused = True  # answering is not an interruption; Esc twice still counts
        start = time.monotonic()
        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                "kdialog", "--title", "SkyClaude: is this OK?", "--yes-label", "Don't do it", "--no-label", "Do it",
                "--cancel-label", "Cancel", "--warningyesnocancel", text,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            code = await asyncio.wait_for(proc.wait(), ANSWER_S)
            ok = accepted(code, time.monotonic() - start)
            if ok:
                await asyncio.sleep(0.4)  # focus returns to the app
            return ok
        except (asyncio.TimeoutError, OSError):
            return False
        finally:
            if proc is not None and proc.returncode is None:
                proc.kill()
            if monitor is not None:
                monitor.paused = False

    return confirm
