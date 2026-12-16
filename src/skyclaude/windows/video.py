"""Live screen video on Windows: the same reflexes and frames, another source."""
from __future__ import annotations

import mmap
import subprocess
import sys
import uuid
from pathlib import Path

from ..linux import video as base
from ..linux.video import Chase, Reflex
from . import desk
from .desk import screen_locked


class LiveVideo(base.LiveVideo):
    asks = False  # Windows does not ask which screen to share
    monitor = 0  # 0: the main one, 1..N: as `skyclaude doctor` lists them

    def _spawn(self) -> subprocess.Popen:
        screens = desk.list_displays()
        if not screens:
            raise RuntimeError("no active screen")
        d = screens[max(0, min(self.monitor, len(screens)) - 1)]
        self._shm = f"skyclaude-{uuid.uuid4().hex}"
        return subprocess.Popen(
            [sys.executable, "-I", str(Path(__file__).with_name("video_worker.py")), *(str(int(v)) for v in (d.x, d.y, d.width_pt, d.height_pt)),
             str(self.max_edge), self._shm], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def _map(self, size: int):
        return mmap.mmap(-1, size, tagname=self._shm, access=mmap.ACCESS_READ)

    def _clean(self) -> None:
        pass  # the memory goes away with the last process that uses it


__all__ = ["Chase", "LiveVideo", "Reflex", "screen_locked"]
