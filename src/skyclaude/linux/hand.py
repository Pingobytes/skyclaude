"""The fast hand: Claude says once what to click, this computer then clicks it in the video, again and again.

Claude needs about one second for each look. If Claude points at one example, this computer looks for things with the same
color and shape (`Keep._find`, some milliseconds, no model). For all other things there is a small model that aims.
Dexter-1 0.8B (Steelman Labs, Apache-2.0) needs 0.07 s for a look. It guesses the place, looks closer there, and corrects
itself; after two or three looks it says "click now". The idea of a large model that plans and a small one that aims comes from Dexter, Freefall and the other open projects.

The model is optional: `skyclaude hand install` gets it (12 GB on the disk, an NVIDIA card with 4 GB free). It loads only when
Claude uses `keep`, and it goes away after some minutes without work.
"""
from __future__ import annotations

import hashlib
import json
import os
import select
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

WORKER = Path(__file__).with_name("hand_worker.py")
HOME = Path("~/.skyclaude/hand").expanduser()
CODE, COMMIT = "https://github.com/Steelman-Labs/dexter", "4ae13201211fb2ac680aef82701916a2ed51f4e5"
MODEL, REVISION = "SteelmanLabs/Dexter-1-0.8B", "145b45ae6225c1623f0da38c93705b7cb0a6a4c6"
WEIGHTS_SHA256 = "55ba0e092d13f1369c4c2966d5d9c35be05011b38d0451a3bd19b5839fa13639"
MAX_PIXELS = 518_400  # the model sees at most 960x540
NEED_RAM_GB, NEED_VRAM_GB = 6.0, 3.6
IDLE_S = 300.0
LOOKS = 7  # for one target
SURE, GONE = 0.5, 0.5
_SAME = [255 if v < 24 else 0 for v in range(256)]
NO_EFFECT = 4  # clicks in a row that change nothing


def free_ram_gb() -> float:
    with open("/proc/meminfo") as f:
        return next(int(line.split()[1]) for line in f if line.startswith("MemAvailable")) / 1048576


def free_vram_gb() -> float:
    r = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5)
    return max((int(v) for v in r.stdout.split() if v.isdigit()), default=0) / 1024


def why_not() -> str:
    """Empty: it can start."""
    if not python().exists() or not (HOME / "model/pretrained_model/model.safetensors").exists():
        return "the fast hand is not installed (skyclaude hand install)"
    try:
        if (ram := free_ram_gb()) < NEED_RAM_GB:
            return f"the fast hand needs {NEED_RAM_GB:.0f} GB of free memory, {ram:.1f} GB is free"
        if (card := free_vram_gb()) < NEED_VRAM_GB:
            return f"the fast hand needs {NEED_VRAM_GB} GB on the graphics card, {card:.1f} GB is free"
    except (OSError, subprocess.SubprocessError):
        return "the fast hand needs an NVIDIA card"
    return ""


def python() -> Path:
    return HOME / "dexter/src/server/.venv/bin/python"


def command(w: int, h: int) -> list[str]:
    """In a box: no network, no files of yours, no input devices. The first thing that Linux ends if memory is short."""
    here = str(HOME)
    links = {python().resolve().parents[1], python().readlink().parent.parent} if python().is_symlink() else set()
    base = [a for p in sorted(links) if p.is_absolute() and not p.is_relative_to("/usr") for a in ("--ro-bind", str(p), str(p))]
    run = [str(python()), str(WORKER), str(HOME / "model"), str(w), str(h)]
    if not shutil.which("bwrap"):
        return run
    cache = HOME / "cache"  # compiled parts of PyTorch, or each start takes half a minute
    cache.mkdir(exist_ok=True)
    cards = [a for d in sorted(Path("/dev").glob("nvidia*")) for a in ("--dev-bind", str(d), str(d))]
    return ["bwrap", "--ro-bind", "/usr", "/usr", "--ro-bind", "/etc", "/etc", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
            "--symlink", "usr/bin", "/bin", "--symlink", "usr/sbin", "/sbin", "--ro-bind", "/sys", "/sys", "--proc", "/proc", "--dev", "/dev", *cards,
            "--tmpfs", "/tmp", "--ro-bind", here, here, *base, "--ro-bind", str(WORKER), str(WORKER), "--unshare-net", "--unshare-pid",
            "--die-with-parent", "--clearenv", "--setenv", "HOME", "/tmp", "--setenv", "PATH", "/usr/bin", "--setenv", "HF_HUB_OFFLINE", "1", "--bind", str(cache), str(cache),
            "--setenv", "TRITON_CACHE_DIR", str(cache), *run]


class Hand:
    """One worker process. Only one thread at a time uses it."""

    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.size = (0, 0)
        self.lock = threading.Lock()
        self._sleep: threading.Timer | None = None

    def start(self, screen: tuple[int, int], stop: Callable[[], bool] = lambda: False, timeout: float = 60.0) -> None:
        if self._sleep is not None:
            self._sleep.cancel()
        scale = min(1.0, (MAX_PIXELS / (screen[0] * screen[1])) ** 0.5)
        size = (int(screen[0] * scale), int(screen[1] * scale))
        if self.proc is not None and self.proc.poll() is None and size == self.size:
            return
        self.stop()
        if why := why_not():
            raise RuntimeError(why)
        self.size = size
        limit = ["systemd-run", "--user", "--scope", "-q", "-p", "MemoryMax=6G", "-p", "MemorySwapMax=0"] if Path(os.environ.get("XDG_RUNTIME_DIR", "/nowhere"), "systemd/private").exists() else []
        self.proc = subprocess.Popen([*limit, *command(*size)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     preexec_fn=_first_to_go)
        end = time.monotonic() + timeout
        while not select.select([self.proc.stdout], [], [], 0.1)[0]:
            if stop() or time.monotonic() > end:
                self.stop()
                raise RuntimeError("stopped" if stop() else "the fast hand did not start")
        self._line()

    def _line(self) -> dict:
        line = self.proc.stdout.readline()
        if not line:
            self.stop()
            raise RuntimeError("the fast hand stopped")
        return json.loads(line)

    def look(self, rgb: bytes, path: list, goal: str) -> dict:
        try:
            self.proc.stdin.write(json.dumps({"path": path, "goal": goal}).encode() + b"\n" + rgb)
            self.proc.stdin.flush()
        except OSError:
            self.stop()
            raise RuntimeError("the fast hand stopped") from None
        return self._line()

    def rest(self) -> None:
        """Nothing to do now: give the memory back after some minutes."""
        self._sleep = threading.Timer(IDLE_S, self._idle)
        self._sleep.daemon = True
        self._sleep.start()

    def _idle(self) -> None:
        if self.lock.acquire(blocking=False):
            try:
                self.stop()
            finally:
                self.lock.release()

    def stop(self) -> None:
        proc, self.proc = self.proc, None
        if proc is not None:
            proc.kill()
            proc.wait()


def _first_to_go() -> None:
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("1000")
    except OSError:
        pass


def something(picture: Image.Image, x: float, y: float) -> bool:
    """The model can also point at an empty background. There is something if the small area around the place is not one color."""
    r = max(picture.size) // 24
    crop = picture.crop((max(0, int(x - r)), max(0, int(y - r)), min(picture.width, int(x + r)), min(picture.height, int(y + r))))
    return max(b - a for a, b in ImageStat.Stat(crop).extrema) >= 24


class Keep:
    """Click what `goal` describes, then the next one, until nothing is left or the time is over."""

    AGAIN_S = 0.25  # the same place again only after this time
    LOST_S = 3.0  # nothing to click for this long: finished

    def __init__(self, hand, video, goal: str, seconds: float, click: Callable[[float, float], None], stop: Callable[[], bool],
                 allowed: Callable[[float, float], str] = lambda x, y: "", example: tuple[Image.Image, float, float] | None = None):
        self.hand, self.video, self.goal, self.seconds = hand, video, goal, seconds
        self.click, self.stop, self.allowed = click, stop, allowed
        self.clicks, self.looks, self.why = 0, 0, ""
        self.known = self._thing(*example) if example is not None else None
        self.sure = self.known is not None  # Claude showed it: click nothing else

    def _find(self, picture: Image.Image) -> tuple[float, float] | None:
        """The largest thing with the color and the shape of the example; it can have another size."""
        import cv2
        import numpy as np

        (color, w, h, part) = self.known
        far = np.abs(np.asarray(picture, np.int16) - np.array([round(v) for v in color], np.int16)).max(axis=2)
        _, marks, stats, _ = cv2.connectedComponentsWithStats((far < 40).astype(np.uint8), connectivity=4)
        best = None
        for n, (x, y, w2, h2, area) in enumerate(stats.tolist()):
            if (n and 0.4 * w < w2 < 2.5 * w and abs(w2 / h2 - w / h) < 0.15 * w / h and abs(area / (w2 * h2) - part) < 0.1
                    and (best is None or area > best[0])):
                ys, xs = np.nonzero(marks[y:y + h2, x:x + w2] == n)
                best = area, x + float(xs.mean()), y + float(ys.mean())  # its middle; a ring has nothing there
                if marks[int(best[2]), int(best[1])] != n:
                    best = area, x + float(xs[0]), y + float(ys[0])
        return best and best[1:]

    known: tuple | None = None  # (color, width, height, filled part) of a target that was right

    def _thing(self, picture: Image.Image, x: float, y: float) -> tuple | None:
        """The thing of one color at this place: its color, size and how much of its box it fills (a circle 0.79, a triangle 0.5)."""
        x, y, r = int(x), int(y), max(picture.size) // 8
        spot = ImageStat.Stat(picture.crop((max(0, x - 3), max(0, y - 3), min(picture.width, x + 4), min(picture.height, y + 4))))
        if max(b - a for a, b in spot.extrema) >= 24:
            return None
        color = tuple(spot.mean)
        area = picture.crop((max(0, x - r), max(0, y - r), min(picture.width, x + r), min(picture.height, y + r)))
        red, green, blue = ImageChops.difference(area, Image.new("RGB", area.size, tuple(round(v) for v in color))).split()
        mask = ImageChops.lighter(ImageChops.lighter(red, green), blue).point(_SAME)
        box = mask.getbbox()
        if box is None or box[2] - box[0] >= area.width or box[3] - box[1] >= area.height:
            return None  # the background, or too large to compare
        w, h = box[2] - box[0], box[3] - box[1]
        return color, w, h, mask.histogram()[255] / (w * h)

    def _like(self, picture: Image.Image, x: float, y: float) -> bool:
        there = self._thing(picture, x, y)
        if there is None:
            return False
        (color, w, h, part), (color2, w2, h2, part2) = there, self.known
        return (max(abs(a - b) for a, b in zip(color, color2)) < 16 and abs(w - w2) <= 2 + 0.12 * w2 and abs(h - h2) <= 2 + 0.12 * h2
                and abs(part - part2) < 0.1)

    def _learn(self, picture: Image.Image, x: float, y: float) -> None:
        """After a click that worked."""
        self.known = self._thing(picture, x, y)

    def _newest(self) -> tuple[Image.Image, float]:
        if self.video.error:
            raise RuntimeError(self.video.error)
        data, t = self.video.raw()
        return Image.frombuffer("RGB", self.video.size, data, "raw", "RGB", 0, 1), t

    def aim(self, start) -> tuple[list[float], Image.Image] | None:
        """The place of the next click, or None: it is not there."""
        if self.sure:
            picture, _ = self._newest()
            self.looks += 1
            there = self._find(picture)
            return there and ([there[0] / picture.width, there[1] / picture.height], picture)
        path, shown, rgb, picture = [list(start)], None, b"", None
        for _ in range(LOOKS):
            if self.stop():
                raise RuntimeError("stopped")
            fresh, t = self._newest()
            if t != shown:
                picture, shown, rgb = fresh, t, fresh.resize(self.hand.size, Image.Resampling.BOX).tobytes()
            got = self.hand.look(rgb, path, self.goal)
            self.looks += 1
            path.append([got["x"], got["y"]])
            if got["gone"] > GONE and len(path) > 2:
                return None
            x, y = got["x"] * picture.width, got["y"] * picture.height
            if self.known is not None and self._like(picture, x, y):
                return path[-1], picture  # it looks like the last one: no second look
            if got["click"] > SURE:
                return (path[-1], picture) if something(picture, x, y) else None
        return None

    def run(self) -> "Keep":
        end = seen = time.monotonic()
        end += self.seconds
        at, dead, missed, last = [0.5, 0.5], 0, 0, None
        while (now := time.monotonic()) < end:
            if self.stop():
                raise RuntimeError("stopped")
            _, before = self._newest()
            found = self.aim(at)
            if found is None:
                if now - seen > self.LOST_S:
                    self.why = "nothing more to click"
                    break
                # From the same start it makes the same mistake again.
                at, missed = [(0.5, 0.5), (0.2, 0.25), (0.8, 0.75), (0.8, 0.25), (0.2, 0.75)][missed % 5], missed + 1
                if missed > 2 or self.sure:
                    self._change(before, 0.1)
                continue
            (at, picture), missed = found, 0
            x, y = at[0] * picture.width, at[1] * picture.height
            if last is not None and abs(x - last[0]) < 3 and abs(y - last[1]) < 3 and time.monotonic() - last[2] < self.AGAIN_S:
                time.sleep(0.004)  # the picture does not show the effect of the last click yet
                continue
            if why := self.allowed(x, y):
                self.why = why
                break
            if time.monotonic() >= end:
                break
            pressed = time.monotonic()
            self.click(x, y)
            last = x, y, pressed
            self.clicks, seen = self.clicks + 1, pressed
            if self._change(pressed, 0.3):
                dead = 0
                if not self.sure:
                    self._learn(picture, x, y)
            else:
                dead, self.known = dead + 1, self.known if self.sure else None
            if dead >= NO_EFFECT:
                self.why = f"{dead} clicks changed nothing"
                break
        return self

    def _change(self, since: float, limit_s: float) -> bool:
        """Wait for a picture that is really different."""
        end = time.monotonic() + limit_s
        while time.monotonic() < end:
            if self.video.changed_at > since:
                return True
            time.sleep(0.002)
        return False


# ------------------------------------------------------------------ installation
def install(ask: Callable[[str], str] = input) -> int:
    for tool in ("git", "uv", "nvidia-smi"):
        if not shutil.which(tool):
            print(f"{tool} is missing." + (" See https://docs.astral.sh/uv" if tool == "uv" else ""))
            return 1
    print(f"The fast hand: Dexter-1 0.8B (Steelman Labs, Apache-2.0). It runs only on this computer.\n"
          f"  code     {CODE} at {COMMIT[:8]}\n  model    https://huggingface.co/{MODEL} (4.4 GB)\n  PyTorch  from pypi.org (about 3 GB to download, 8 GB on the disk)\n"
          f"  folder   {HOME}")
    if ask("Download and install? [y/N] ").strip().lower() not in {"y", "yes"}:
        return 1
    HOME.mkdir(parents=True, exist_ok=True)
    code, model = HOME / "dexter", HOME / "model"
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if not (code / ".git").exists():
        subprocess.run(["git", "clone", "--quiet", "--no-checkout", CODE, str(code)], check=True, env=env)
    subprocess.run(["git", "-C", str(code), "checkout", "--quiet", "--detach", COMMIT], check=True, env=env)
    subprocess.run(["uv", "sync", "--frozen", "--no-dev", "--no-editable"], check=True, cwd=code / "src/server")
    get = "import sys; from huggingface_hub import snapshot_download as d; d(sys.argv[1], revision=sys.argv[2], local_dir=sys.argv[3])"
    subprocess.run([str(python()), "-I", "-c", get, MODEL, REVISION, str(model)], check=True)
    with open(model / "pretrained_model/model.safetensors", "rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != WEIGHTS_SHA256:
            print("The model file is not the expected one. Nothing uses it. Run this again.")
            (model / "pretrained_model/model.safetensors").unlink()
            return 1
    print("Ready. " + (why_not() or "Claude uses it by itself for fast clicks."))
    return 0


def main(argv: list[str]) -> int:
    if argv == ["install"]:
        return install()
    if argv == ["remove"]:
        shutil.rmtree(HOME, ignore_errors=True)
        print(f"{HOME} is deleted.")
        return 0
    print(why_not() or "The fast hand is ready.")
    print("usage: skyclaude hand [install|remove]")
    return 0
