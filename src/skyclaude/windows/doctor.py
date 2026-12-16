"""Setup checks for `skyclaude doctor` on Windows."""
from __future__ import annotations

import sys


def checks() -> list[tuple[str, str, str, str]]:
    """(name, status, why, fix). The fix is empty when the status is ok."""
    rows = []

    def add(name: str, why: str, fix: str, test) -> None:
        try:
            test()
            rows.append((name, "ok", why, ""))
        except Exception as exc:
            rows.append((name, "MISSING", why, f"{fix} ({type(exc).__name__}: {str(exc)[:150]})"))

    from . import desk

    def unlocked():
        if desk.screen_locked():
            raise RuntimeError("the screen is locked")

    def picture():
        import mss

        d = desk.list_displays()[0]
        with mss.MSS() as camera:
            camera.grab({"left": int(d.x), "top": int(d.y), "width": 64, "height": 64})

    def reader():
        from ..linux.eyes_worker import Reader

        Reader()

    def names():
        from .names import Names

        Names().start(15).stop()

    def microphone():
        import sounddevice

        sounddevice.query_devices(kind="input")

    def speech():
        from ..audio.whisper_local import whisper_python

        if whisper_python() is None:
            raise RuntimeError("faster-whisper is not installed")

    def window():
        import PySide6.QtWidgets  # noqa: F401

    def model():
        from ..config import load_config
        from ..guess import folder

        if not any(folder(load_config(None).data_dir).glob("*.safetensors")):
            raise RuntimeError("not downloaded")

    again = r"run scripts\install.ps1 again"
    add("Desktop", "mouse and keyboard", "unlock the screen", unlocked)
    add("Screenshots", "live video", again, picture)
    add("Text reader", "clicks on words, rules", "add English in Settings > Language & region (with optical character recognition)", reader)
    add("Button names", "quick first steps", again, names)
    add("Microphone", "voice", "connect a microphone and allow desktop apps in Settings > Privacy > Microphone", microphone)
    add("Speech", "voice", again, speech)
    add("First-step model", "quick first steps", f"run: {sys.executable} -m skyclaude.guess", model)
    add("Window", "the round button", again, window)
    return rows
