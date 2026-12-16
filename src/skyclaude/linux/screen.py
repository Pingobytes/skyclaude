"""Screenshots on KDE Wayland through Spectacle, KDE's own screenshot tool.

KWin lets Spectacle capture without a dialog. One capture takes about 0.4 s,
so the frame rate is capped. The picture exists only as a private file in
XDG_RUNTIME_DIR (RAM) until it is read.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile

from PIL import Image

from ..capture.gate import downscale
from ..types import DisplayGeometry
from .kwin import desktop_bounds, screen_locked


class SpectacleBackend:
    name = "spectacle"
    max_fps = 2.0

    def __init__(self, exclude_apps: list[str] | None = None):
        if exclude_apps:
            # Never capture an app the user asked to hide.
            raise RuntimeError("hiding apps (--exclude-app) is not supported on Linux; "
                               "minimize the app or remove the option")
        if shutil.which("spectacle") is None:
            raise RuntimeError("spectacle is missing: sudo apt install kde-spectacle")
        if screen_locked():
            raise RuntimeError("the screen is locked; unlock it and try again")
        self._bounds = desktop_bounds()

    def grab(self, display: DisplayGeometry, max_edge: int) -> Image.Image:
        with tempfile.TemporaryDirectory(prefix="skyclaude-", dir=os.environ.get("XDG_RUNTIME_DIR")) as tmp:
            path = os.path.join(tmp, "screen.bmp")
            try:
                subprocess.run(["spectacle", "-i", "-b", "-n", "-f", "-p", "-o", path], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8, check=False)
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("spectacle timed out") from exc
            if not os.path.exists(path):
                raise RuntimeError("spectacle made no screenshot (is the screen locked?)")
            with Image.open(path) as full:
                return downscale(crop_display(full, display, self._bounds), max_edge)


def crop_display(full: Image.Image, display: DisplayGeometry, bounds: tuple[float, float, float, float]) -> Image.Image:
    """One monitor out of a picture of the whole desktop."""
    bx, by, bw, bh = bounds
    sx, sy = full.width / bw, full.height / bh
    box = (round((display.x - bx) * sx), round((display.y - by) * sy),
           round((display.x - bx + display.width_pt) * sx), round((display.y - by + display.height_pt) * sy))
    return full.crop(box).convert("RGB")
