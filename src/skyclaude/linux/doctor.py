"""Setup checks for `skyclaude doctor` on Linux."""
from __future__ import annotations

import os
import shutil
import subprocess

US_LIKE = {"us", "au", "nz"}  # letters and punctuation sit where `type` expects them


def checks() -> list[tuple[str, str, str, str]]:
    """(name, status, why, fix). The fix is empty when the status is ok."""
    rows = []

    def add(name: str, ok: bool, why: str, fix: str, bad: str = "MISSING") -> None:
        rows.append((name, "ok" if ok else bad, why, "" if ok else fix))

    group = "run: sudo usermod -aG input $USER, then log out and in"
    try:
        from .kwin import desktop_bounds

        desktop_bounds()
        add("KDE Plasma", True, "monitors and pointer", "")
    except Exception as exc:
        add("KDE Plasma", False, "monitors and pointer", f"KWin is not reachable: {exc}")
    add("Screenshots", shutil.which("spectacle") is not None, "capture (Spectacle)",
        "Spectacle is missing, so SkyClaude cannot see the screen: sudo apt install kde-spectacle")
    add("Post events", os.access("/dev/uinput", os.W_OK), "--live mouse and keyboard",
        f"/dev/uinput is not writable, so live mode cannot click or type: {group}")
    try:
        from .monitor import can_see_keyboard, user_devices

        devices = user_devices()
        seen = can_see_keyboard(devices)
        for d in devices.values():
            d.close()
    except Exception:
        seen = False
    add("Input monitor", seen, "user-input interrupt, Esc x2",
        f"the keyboard is not readable, so Esc twice (the stop key) does not work: {group}")
    try:
        from .kwin import keyboard_layouts

        layouts = keyboard_layouts()
        ok = not layouts or all(name in US_LIKE and not variant for name, variant in layouts)
        add("Keyboard layout", ok, "type",
            f"layout {layouts} is not US-style, so live mode can type wrong characters; switch to a US layout", "CHECK")
    except Exception:
        add("Keyboard layout", False, "type", "could not read the layout; live mode types as on a US keyboard", "UNKNOWN")
    add("Confirm dialog", shutil.which("kdialog") is not None, "asks before risky actions",
        "kdialog is missing, so every risky action is refused: sudo apt install kdialog")
    add("Clipboard", shutil.which("wl-copy") is not None, "typing accents and emoji",
        "wl-clipboard is missing: sudo apt install wl-clipboard")
    add("Microphone", shutil.which("pw-record") is not None, "--voice",
        "pw-record is missing: sudo apt install pipewire-bin")
    try:
        import ctypes

        import cv2  # noqa: F401

        ctypes.CDLL("libtesseract.so.5")
        add("Text reader", True, "SkyClaude rules and voice clicks", "")
    except (ImportError, OSError) as exc:
        add("Text reader", False, "SkyClaude rules and voice clicks",
            f"{exc}: run sudo apt install tesseract-ocr, then scripts/install.sh")
    found = subprocess.run(["/usr/bin/python3", "-c", "import gi; gi.require_version('Atspi', '2.0'); import PySide6.QtCore"], capture_output=True)
    add("Button names", found.returncode == 0, "SkyClaude's first step for new requests",
        "run: sudo apt install python3-gi gir1.2-atspi-2.0 python3-pyside6.qtcore")
    from ..config import load_config
    from ..guess import folder

    add("First-step model", any(folder(load_config(None).data_dir).glob("*.safetensors")), "SkyClaude's first step for new requests",
        "run: .venv/bin/python -m skyclaude.guess (about 125 MB, once)")
    return rows
