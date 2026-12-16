"""`skyclaude app`: open the window. `skyclaude app --install`: icon on the desktop and in the app menu."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
SYSTEM_PYTHON = "/usr/bin/python3"


def entry(command: str) -> str:
    return f"""[Desktop Entry]
Type=Application
Name=SkyClaude
Comment=Claude uses your computer for you
Exec="{command}" app
Icon={HERE / "skyclaude.svg"}
Terminal=false
Categories=Utility;
StartupNotify=true
StartupWMClass=skyclaude
"""


def install(command: str) -> list[Path]:
    made = []
    desktop = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True).stdout.strip()
    folders = [Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "applications"]
    if desktop and Path(desktop) != Path.home():
        folders.append(Path(desktop))
    for folder in folders:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "skyclaude.desktop"
        path.write_text(entry(command))
        path.chmod(0o755)  # KDE starts a desktop icon without a question only if it is executable
        made.append(path)
    return made


def main(argv: list[str]) -> int:
    command = str(Path(sys.executable).with_name("skyclaude"))
    if argv == ["--install"]:
        for path in install(command):
            print(f"    icon: {path}")
        return 0
    os.execv(SYSTEM_PYTHON, [SYSTEM_PYTHON, "-I", str(HERE / "app.py"), command, *argv])
