"""Live screen video for the agent, with reflexes that run per video frame.

`video_worker.py` reads the PipeWire stream in the system Python. This side
keeps the newest picture, feeds the planner's frame ring, and checks armed
reflexes on every frame, before anything else, so a reaction never waits for
a model, JPEG encoding or the event loop.
"""
from __future__ import annotations

import json
import mmap
import os
import subprocess
import tempfile
import threading
from collections import deque
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Callable

from PIL import Image, ImageChops, ImageFilter, ImageStat

from ..capture.gate import THUMB, encode_jpeg
from ..capture.ring import FrameRing
from ..clock import SessionClock
from ..types import DisplayGeometry, Frame
from .kwin import screen_locked

WORKER = Path(__file__).with_name("video_worker.py")
SYSTEM_PYTHON = "/usr/bin/python3"
RING_FPS = 30.0  # how often a changed picture is encoded for the planner
CHANGE = 6  # gray difference (0..255) of one thumbnail cell that counts as a real screen change
REGION_CHANGE = 12.0  # the same for a small watched region
COLOR_TOLERANCE = 60  # per channel
_CHANGED = [255 if v >= CHANGE else 0 for v in range(256)]
_NEAR = [255 if v <= 40 else 0 for v in range(256)]


class Reflex:
    """Fire once when a screen region changes or reaches a color."""

    def __init__(self, box: tuple[int, int, int, int], color: tuple[int, int, int] | None, fire: Callable[[], None] | None):
        self.box, self.color, self.fire = box, color, fire
        self.base: Image.Image | None = None
        self.done: Future = Future()  # -> (time of the frame, time after firing)

    def matches(self, picture: Image.Image) -> bool:
        crop = picture.crop(self.box)
        if self.color is not None:
            mean = ImageStat.Stat(crop).mean
            return all(abs(m - c) <= COLOR_TOLERANCE for m, c in zip(mean, self.color))
        if self.base is None:
            self.base = crop
            return False
        return max(ImageStat.Stat(ImageChops.difference(crop, self.base)).mean) >= REGION_CHANGE

    def check(self, picture: Image.Image, t: float) -> bool:
        if self.done.done():
            return True
        try:
            if not self.matches(picture):
                return False
            if self.fire is not None:
                self.fire()
            self.done.set_result((t, time.monotonic()))
        except Exception as exc:
            self.done.set_exception(exc)
        return True


class Chase(Reflex):
    """Keep clicking the thing of one color, wherever it goes in the region."""

    RETRY_S = 0.25  # click again at the same place only after this time

    def __init__(self, box, color, fire_at: Callable[[float, float], None]):
        super().__init__(box, color, None)
        self.fire_at, self.clicks, self.seen_at = fire_at, 0, time.monotonic()
        self._last: tuple[float, float, float] | None = None

    def find(self, picture: Image.Image) -> tuple[float, float] | None:
        crop = picture.crop(self.box)
        r, g, b = ImageChops.difference(crop, Image.new("RGB", crop.size, self.color)).split()
        worst = ImageChops.lighter(ImageChops.lighter(r, g), b)
        found = worst.point(_NEAR).getbbox()
        if found is None or min(found[2] - found[0], found[3] - found[1]) < 4:
            return None
        return self.box[0] + (found[0] + found[2]) / 2, self.box[1] + (found[1] + found[3]) / 2

    def check(self, picture: Image.Image, t: float) -> bool:
        if self.done.done():
            return True
        try:
            at = self.find(picture)
            if at is None:
                self._last = None
                return False
            self.seen_at = t
            last = self._last
            if last and abs(at[0] - last[0]) < 3 and abs(at[1] - last[1]) < 3 and t - last[2] < self.RETRY_S:
                return False
            self.fire_at(*at)
            self.clicks += 1
            self._last = (*at, time.monotonic())
            return False
        except Exception as exc:
            self.done.set_exception(exc)
            return True


class Still:
    """When did the screen change after an action, apart from what moved before it already (a film, an advert)?"""

    def __init__(self, video: "LiveVideo", began: float):
        self.video, self.n, self.at = video, 0, float("-inf")
        moving = [m for _n, t, m in list(video.changes) if began - 1.0 <= t < began]
        self.keep = None
        if len(moving) >= 4:  # one change is no film
            both = moving[0]
            for m in moving[1:]:
                both = ImageChops.lighter(both, m)
            self.keep = ImageChops.invert(both.filter(ImageFilter.MaxFilter(3)))
        self.began = began

    def last(self) -> float:
        """Monotonic time of the last such change, or -inf."""
        if self.keep is None:
            return self.video.changed_at if self.video.changed_at >= self.began else float("-inf")
        for n, t, mask in list(self.video.changes):
            if n > self.n:
                self.n = n
                if t >= self.began and ImageChops.darker(mask, self.keep).getextrema()[1]:
                    self.at = t
        return self.at


class LiveVideo:
    name = "live video"

    def __init__(self, clock: SessionClock, ring: FrameRing | None = None, *, max_edge: int = 1280,
                 quality: int = 70, data_dir: str = "~/.skyclaude"):
        self.clock, self.ring, self.quality = clock, ring or FrameRing(), quality
        self.max_edge = max_edge
        self.token = Path(data_dir).expanduser() / "screen-share.token"
        self.display: DisplayGeometry | None = None
        self.error: str | None = None
        self.frames = 0
        self.frame_ms = 0.0  # our own time per frame, last value
        self.changed_at = 0.0  # monotonic time of the last real change
        self._thumb: Image.Image | None = None
        self._raw: tuple[bytes, float] | None = None
        self._reflexes: list[Reflex] = []
        self._lock = threading.Lock()
        self._new = threading.Event()
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self.eyes = None  # local text reader (eyes.py), gets the full-size pictures
        self._gray: dict | None = None
        self._threads: list[threading.Thread] = []
        self.changes: deque[tuple[int, float, Image.Image]] = deque(maxlen=200)  # number, time, and which parts of the thumbnail changed

    def start(self, timeout: float = 120.0) -> "LiveVideo":
        """Start the stream. The first time, KDE asks which screen to share."""
        self.token.parent.mkdir(parents=True, exist_ok=True)
        self._proc = self._spawn()
        self._threads = [threading.Thread(target=self._read, name="skyclaude-video", daemon=True),
                         threading.Thread(target=self._encode, name="skyclaude-encode", daemon=True)]
        for t in self._threads:
            t.start()
        if not self._ready.wait(timeout):
            self.error = self.error or "no answer to the screen-share question"
        if self.error:
            self.stop()
            raise RuntimeError(self.error)
        return self

    def attach(self, eyes) -> None:
        self.eyes = eyes
        if eyes is not None and self._gray is not None:
            eyes.stream(self._gray)

    def restart(self, timeout: float = 20.0) -> "LiveVideo":
        """After the stream ended, for example because KWin started again or a monitor went away."""
        self.stop()
        for t in self._threads:
            t.join(3)
        self._new, self._ready, self._stop = threading.Event(), threading.Event(), threading.Event()
        self.error = self._raw = self._thumb = self._gray = None
        return self.start(timeout)

    def still(self, began: float) -> Still:
        return Still(self, began)

    asks = True  # the system asks which screen to share

    def _spawn(self) -> subprocess.Popen:
        self._fd, self._shm = tempfile.mkstemp(prefix="skyclaude-", dir=os.environ.get("XDG_RUNTIME_DIR"))
        return subprocess.Popen(
            [SYSTEM_PYTHON, "-I", str(WORKER), str(self.token), str(self.max_edge), self._shm],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def _map(self, size: int):
        return mmap.mmap(self._fd, size, access=mmap.ACCESS_READ)

    def _clean(self) -> None:
        os.close(self._fd)
        os.unlink(self._shm)

    def stop(self) -> None:
        self._stop.set()
        self._new.set()
        if self._proc is not None:
            if self._proc.stdin:
                self._proc.stdin.close()
            try:
                self._proc.wait(2)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait()
            self._proc = None
            self._clean()

    # ----------------------------------------------------------------- frames
    def _read(self) -> None:
        view, size, n = None, (0, 0), 0
        for line in self._proc.stdout:
            msg = json.loads(line)
            if "error" in msg:
                self.error = msg["error"]
                break
            if "stream" in msg:
                s = msg["stream"]
                self.display = DisplayGeometry(1, s["x"], s["y"], s["width"], s["height"], 1.0)
                size, n = (s["w"], s["h"]), s["w"] * s["h"] * 3
                view = memoryview(self._map(n * s["slots"]))
                self._gray = {"path": self._shm, **s["gray"]}
                if self.eyes is not None:
                    self.eyes.stream(self._gray)
                continue
            if "g" in msg:
                if self.eyes is not None:
                    self.eyes.picture(msg["g"])
                continue
            t0 = time.monotonic()
            _seq, slot, _w, _h, t = msg["f"]
            data = view[slot * n:(slot + 1) * n]
            picture = Image.frombuffer("RGB", size, data, "raw", "RGB", 0, 1)
            with self._lock:
                self._raw = None  # the encoder must not use an older picture
                self._reflexes = [r for r in self._reflexes if not r.check(picture, t)]
                self._raw = (bytes(data), t)
            self.frames += 1
            thumb = picture.resize(THUMB, Image.Resampling.BOX, reducing_gap=1.0).convert("L")
            change = ImageChops.difference(thumb, self._thumb) if self._thumb is not None else Image.new("L", THUMB, 255)
            if change.getextrema()[1] >= CHANGE:
                self.changes.append((self.frames, t, change.point(_CHANGED)))
                self._thumb, self.changed_at = thumb, t
            self.size = size
            self.frame_ms = (time.monotonic() - t0) * 1000
            self._new.set()
        if not self._stop.is_set():
            self.error = self.error or "the screen video stopped"
        with self._lock:
            for r in self._reflexes:
                if not r.done.done():
                    r.done.set_exception(RuntimeError(self.error or "stopped"))
            self._reflexes = []
        self._ready.set()
        self._new.set()

    def _encode(self) -> None:
        """Newest picture -> JPEG for the planner, only when it changed."""
        sent_change = -1.0
        while not self._stop.is_set():
            fresh = self._new.wait(0.05)
            self._new.clear()
            raw = self._raw
            if fresh and raw is not None:
                jpeg = encode_jpeg(Image.frombytes("RGB", self.size, raw[0]), self.quality)
                changed = self.changed_at > sent_change
                sent_change = self.changed_at if changed else sent_change
                self.ring.push(Frame(jpeg=jpeg, width=self.size[0], height=self.size[1], t=self.clock.from_mono(raw[1]),
                                     display=self.display, changed=changed, meta={"backend": self.name}))
                self._ready.set()
                self._stop.wait(1 / RING_FPS)
            newest = self.ring.newest()
            if newest is not None and not self._new.is_set() and self.error is None:
                # KWin sends a frame on every change, so no frame means no change.
                newest.meta["verified_t"] = self.clock.now()

    # --------------------------------------------------------------- reflexes
    def arm(self, box: tuple[int, int, int, int], color: tuple[int, int, int] | None = None,
            fire: Callable[[], None] | None = None) -> Reflex:
        """Check `box` (frame pixels) on every frame from now on."""
        return self.add(Reflex(box, color, fire))

    def add(self, reflex: Reflex) -> Reflex:
        with self._lock:
            if self.error:
                raise RuntimeError(self.error)
            raw = self._raw
            if raw is None or not reflex.check(Image.frombuffer("RGB", self.size, raw[0], "raw", "RGB", 0, 1), raw[1]):
                self._reflexes.append(reflex)
        return reflex

    def raw(self) -> tuple[bytes, float]:
        """The newest picture (RGB, `size`) and its time. Never waits long: the reader sets it again at once."""
        while (raw := self._raw) is None:
            if self.error:
                raise RuntimeError(self.error)
            time.sleep(0.0005)
        return raw

    def disarm(self, reflex: Reflex) -> None:
        with self._lock:
            self._reflexes = [r for r in self._reflexes if r is not reflex]

    def quiet_for(self) -> float:
        """Seconds since the last real change."""
        return time.monotonic() - self.changed_at


__all__ = ["LiveVideo", "Reflex", "screen_locked"]
