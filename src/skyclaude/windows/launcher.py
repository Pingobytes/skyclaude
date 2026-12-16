"""`skyclaude app`: open the window. `skyclaude app --install`: icon on the desktop and in the Start menu."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from .apps import folder

APP = Path(__file__).parents[1] / "linux" / "app.py"
ICON = Path(__file__).with_name("skyclaude.ico")


def programs() -> tuple[str, str]:
    """(Python without a console window, the command skyclaude)"""
    here = Path(sys.executable)
    return str(here.with_name("pythonw.exe")), str(here.with_name("skyclaude.exe"))


def install() -> list[Path]:
    import comtypes
    import comtypes.client

    comtypes.CoInitialize()
    python, command = programs()
    shell, made = comtypes.client.CreateObject("WScript.Shell", dynamic=True), []
    for place in (Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs", Path(folder("desktop") or Path.home() / "Desktop")):
        path = place / "SkyClaude.lnk"
        link = shell.CreateShortcut(str(path))
        link.TargetPath, link.Arguments = python, f'-I "{APP}" "{command}"'
        link.IconLocation, link.Description, link.WorkingDirectory = str(ICON), "Claude uses your computer for you", str(Path.home())
        link.Save()
        made.append(path)
    return made


def main(argv: list[str]) -> int:
    if argv == ["--install"]:
        for path in install():
            print(f"    icon: {path}")
        return 0
    python, command = programs()
    subprocess.Popen([python, "-I", str(APP), command, *argv], creationflags=0x00000008)  # it stays open without this terminal
    return 0
