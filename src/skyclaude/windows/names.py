"""Named buttons of the active window, from UI Automation (names_worker.py)."""
from __future__ import annotations

import sys
from pathlib import Path

from ..linux import names as base
from ..linux.names import Item, same_name
from . import desk


class Names(base.Names):
    command = [sys.executable, "-I", str(Path(__file__).with_name("names_worker.py"))]
    missing = "button names are not available (UI Automation did not start)"
    desk = desk


__all__ = ["Item", "Names", "same_name"]
