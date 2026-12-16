"""Linux support: KDE Plasma 6 on Wayland.

- kwin.py       monitors and pointer position (KWin scripting over D-Bus)
- screen.py     screenshots (Spectacle)
- uinput.py     mouse and keyboard output (/dev/uinput)
- monitor.py    listen-only user input: Esc twice, pause on touch (/dev/input)
- confirm.py    confirmation dialog (kdialog)
- doctor.py     setup checks
"""
import sys

IS_LINUX = sys.platform.startswith("linux")
