"""The parts for this system: linux/ (KDE Plasma) or windows/. Both have the same functions."""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"
SETTINGS_APP = "Windows Settings" if IS_WINDOWS else "KDE System Settings"


def part(name: str):
    return importlib.import_module(f".{'windows' if IS_WINDOWS else 'linux'}.{name}", __package__)


apps, settings, kwin = part("apps"), part("settings"), part("desk" if IS_WINDOWS else "kwin")


def input_backend():
    return part("sendinput").SendInputBackend() if IS_WINDOWS else part("uinput").UInputBackend()


def parent_of(pid: int) -> int:
    if IS_WINDOWS:
        return kwin.parent_of(pid)
    try:
        return int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1])
    except (OSError, ValueError, IndexError):
        return 0


def language() -> str:
    """Two letters, for the speech recognition."""
    return kwin.language() if IS_WINDOWS else (os.environ.get("LANG") or "")[:2].lower()
