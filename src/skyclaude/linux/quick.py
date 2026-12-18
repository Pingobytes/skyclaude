"""The quick mind: a small model on this computer that reacts to new things on the screen in some hundredths of a second.

Claude needs two to four seconds for a look. So Claude thinks once, before: it writes lines like `expect "Nadia is calling"
press "answer the call"`. When something new appears, the small model only has to recognise which line fits and which button
means that. It writes no text: it gives a probability for each possible answer (a "decision model"). It is good at this and
bad at thinking for itself: without the lines of Claude about one click in ten was wrong in our tests. If it is not sure,
or if the text is about money, passwords or the like and the line does not say so, it does nothing and Claude looks.

The model is qev-0.8b (Labqoat, Apache-2.0, 0.8 GB), llama.cpp (MIT) runs it on the graphics card through Vulkan.
Optional: `skyclaude quick install`. It loads only when it is needed, in a box without network and without your files.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import tarfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..commands import DISMISS
from .eyes import says

HOME = Path("~/.skyclaude/quick").expanduser()
BUILD = "b13413"
MODEL = "qev-0.8b-Q8_0.gguf"
FILES = {  # name: (address, size in MB, SHA-256)
    MODEL: ("https://huggingface.co/labqoat/qev-0.8b-GGUF/resolve/9550cc0d3f0e8f651cced8469ddfb89acc58c26d/qev-0.8b-Q8_0.gguf", 812,
            "5868295fabf7b987253b0a9bb548fcbefed9a0a2e382394f32afbe8132678756"),
    "llama.tar.gz": (f"https://github.com/ggml-org/llama.cpp/releases/download/{BUILD}/llama-{BUILD}-bin-ubuntu-vulkan-x64.tar.gz", 29,
                     "122e45419e8c7bd04f3bb5491df1ef05fb400bcc5a644277f069437d3304641e"),
}
SERVER = HOME / f"llama-{BUILD}/llama-server"
NEED_RAM_GB = 4.0
IDLE_S = 600.0
SURE, BUTTON = 0.7, 0.6  # fixed on 160 test cases, then tried once on 120 new ones
MAX_BUTTONS, MAX_TEXT = 12, 600

# The text is about something where a wrong click hurts.
SERIOUS = re.compile(
    r"\b(?:buy|purchas\w*|pay\w*|checkout|place order|order now|transfer|donat\w*|subscri\w*|delet\w*|eras\w*|format|wipe|uninstall|password|passcode|pin|"
    r"overwrit\w*|replac\w*|drop|empty|discard\w*|reset|send|submit|publish|post|share|book|bid|allow|grant|permi\w*|trust|agree\w*|terms|accept all|remove|"
    r"unlock|refund|upgrade|trial|factory|force|sign in|log in|verify)\b|[£$€]\s?\d|\d\s?(?:usd|eur|gbp|dollars|pounds)\b", re.I)
HARMLESS = re.compile(r"^(?:no\b.*|not now|later|cancel|decline|dismiss|ignore|skip.*|close|deny|reject|keep.*|don'?t.*|never.*|block|leave.*|stay.*|maybe later)", re.I)
REFUSE = re.compile(r"^(?:close|decline|dismiss|refuse|skip|no|not|don'?t|do not|never|postpone|delay|snooze|deny|block|ignore|reject|cancel|hide|later|get rid of|turn down)\b", re.I)


@dataclass(frozen=True)
class Line:
    """One line of Claude. press: what the button means, or "nothing" or "ask"."""
    when: str
    press: str


@dataclass(frozen=True)
class Choice:
    do: str  # "press", "nothing", "ask" or "unsure"
    button: int = -1
    line: Line | None = None
    sure: float = 0.0
    ms: float = 0.0


def serious(line: Line, button: str, title: str, text: str) -> bool:
    """About money, passwords and the like, and Claude's line does not name it."""
    if HARMLESS.match(button):
        return False
    said = {w[:5] for w in re.findall(r"[a-z£$€]{3,}", f"{line.when} {line.press}".lower())}
    return any(m.lower()[:5] not in said for m in SERIOUS.findall(f"{button} . {title} . {text}"))


def exception(lines: list[Line], chosen: Line, seen: str) -> Line | None:
    """"Mute each tab", but nothing for "the recording studio tab": if these special words are on the screen, the click waits for Claude."""
    words = lambda t: {w.rstrip("s") for w in re.findall(r"[a-z]{4,}", t.lower())}  # noqa: E731
    there = words(seen)
    for line in lines:
        if line.press in {"nothing", "ask"} and len(special := words(line.when) - words(f"{chosen.when} {chosen.press}")) and len(special & there) >= min(2, len(special)):
            return line
    return None


def decide(yes: Callable, pick: Callable, lines: list[Line], title: str, text: str, buttons: list[str]) -> Choice:
    """yes(state, question) -> probability; pick(state, question, options) -> probabilities in the same order."""
    t0 = time.perf_counter()
    took = lambda: (time.perf_counter() - t0) * 1000  # noqa: E731
    seen = {"new on the screen": {"title": title, "text": text[:MAX_TEXT], "buttons": buttons}}
    fits = pick(seen, "What happened on the screen?", [*(n.when for n in lines), "something else: none of these situations"])
    top = sorted(zip(fits, lines), key=lambda x: -x[0])[:2]
    fit, line = top[0][0] * yes(seen, f"Is this true: {top[0][1].when}?"), top[0][1]
    if len(top) > 1 and top[1][0] > fit:  # the second line cannot win with a chance that is not above the score of the first
        if (second := top[1][0] * yes(seen, f"Is this true: {top[1][1].when}?")) > fit:
            fit, line = second, top[1][1]
    if line.press in {"nothing", "ask"}:
        return Choice(line.press if fit ** 0.5 >= SURE else "unsure", -1, line, fit ** 0.5, took())
    if not buttons or fit ** (1 / 3) < SURE:
        return Choice("unsure", -1, line, fit ** 0.5, took())
    able = list(range(len(buttons)))
    if REFUSE.match(line.press):  # a "no" is never a button like "Rate now"
        able = [i for i in able if says(buttons[i], DISMISS) or says(buttons[i], line.press)] or able
    at, means = able[0], 1.0
    if len(able) > 1:
        chances = pick(seen, f"The assistant must do this: {line.press}. Which button does that?", [buttons[i] for i in able])
        means = max(chances)
        at = able[chances.index(means)]
    if means < BUTTON or serious(line, buttons[at], title, text):  # it ends here in any case: no question about the button (sure is then the best it could be)
        return Choice("unsure", at, line, fit ** (1 / 3), took())
    sure = (fit * yes(seen, f'Does pressing "{buttons[at]}" mean: {line.press}?')) ** (1 / 3)
    if sure < SURE:
        return Choice("unsure", at, line, sure, took())
    if other := exception(lines, line, f"{title} {text}"):
        return Choice("unsure", at, other, sure, took())
    return Choice("press", at, line, sure, took())


def installed() -> bool:
    return SERVER.exists() and (HOME / MODEL).exists()


def free_ram_gb() -> float:
    with open("/proc/meminfo") as f:
        return next(int(line.split()[1]) for line in f if line.startswith("MemAvailable")) / 1048576


def why_not() -> str:
    """Empty: it can start."""
    if not installed():
        return "the quick mind is not installed (skyclaude quick install)"
    if (ram := free_ram_gb()) < NEED_RAM_GB:
        return f"the quick mind needs {NEED_RAM_GB:.0f} GB of free memory, {ram:.1f} GB is free"
    return ""


def command(sock: Path) -> list[str]:
    """No network, no files of yours. The first thing that Linux ends if memory is short."""
    cache = HOME / "cache"  # compiled parts for the graphics card: the first start takes some seconds longer
    cache.mkdir(parents=True, exist_ok=True)
    run = [str(SERVER), "-m", str(HOME / MODEL), "--host", str(sock), "-ngl", "99", "-c", "2048", "--parallel", "1", "--no-webui", "--cache-ram", "0", "-fa", "on"]
    if not shutil.which("bwrap"):
        return run
    here = str(HOME)
    cards = [a for d in [Path("/dev/dri"), *sorted(Path("/dev").glob("nvidia*"))] if d.exists() for a in ("--dev-bind", str(d), str(d))]
    return ["bwrap", "--ro-bind", "/usr", "/usr", "--ro-bind", "/etc", "/etc", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
            "--symlink", "usr/bin", "/bin", "--ro-bind", "/sys", "/sys", "--proc", "/proc", "--dev", "/dev", *cards, "--tmpfs", "/tmp",
            "--ro-bind", here, here, "--bind", str(cache), str(cache), "--bind", str(sock.parent), str(sock.parent), "--unshare-net", "--unshare-pid",
            "--die-with-parent", "--clearenv", "--setenv", "HOME", "/tmp", "--setenv", "PATH", "/usr/bin", "--setenv", "XDG_CACHE_HOME", str(cache),
            "--setenv", "__GL_SHADER_DISK_CACHE_PATH", str(cache), *run]


class _Socket(http.client.HTTPConnection):
    def __init__(self, path: Path, timeout: float):
        super().__init__("quick", timeout=timeout)
        self.path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self.path))


class Quick:
    """The server process and one connection to it."""

    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.line: _Socket | None = None
        self.lock = threading.RLock()
        self._sleep: threading.Timer | None = None

    def ready(self) -> bool:
        return self.line is not None and self.proc is not None and self.proc.poll() is None

    def start(self, stop: Callable[[], bool] = lambda: False, timeout: float = 40.0) -> "Quick":
        with self.lock:
            self.rest()
            if self.ready():
                return self
            self.stop()
            if why := why_not():
                raise RuntimeError(why)
            folder = Path(os.environ.get("XDG_RUNTIME_DIR") or HOME) / "skyclaude-quick"
            folder.mkdir(mode=0o700, exist_ok=True)
            sock = folder / f"{os.getpid()}.sock"
            sock.unlink(missing_ok=True)
            limit = ["systemd-run", "--user", "--scope", "-q", "-p", "MemoryMax=3G", "-p", "MemorySwapMax=0"] if Path(os.environ.get("XDG_RUNTIME_DIR", "/nowhere"), "systemd/private").exists() else []
            from .hand import _first_to_go

            self.proc = subprocess.Popen([*limit, *command(sock)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, preexec_fn=_first_to_go)
            end = time.monotonic() + timeout
            while True:
                if stop() or time.monotonic() > end or self.proc.poll() is not None:
                    self.stop()
                    raise RuntimeError("stopped" if stop() else "the quick mind did not start")
                line = _Socket(sock, timeout)
                try:
                    line.request("GET", "/health")
                    r = line.getresponse()
                    r.read()
                    if r.status == 200:
                        break
                except OSError:
                    pass
                line.close()
                time.sleep(0.05)
            self.line = line
            for n in (1, 10, 25, 50, 100, 100, 200, 400):  # the graphics card compiles a part for each length, once; the result stays on the disk
                self.yes("word " * n, "Is this a test?")
            self.decide([Line("a test", "ok"), Line("a storm", "run")], "Test", "This is a test.", ["OK", "Run", "Later"])
            line.sock.settimeout(5.0)
            line.timeout = 5.0
            return self

    def rest(self) -> None:
        """Give the memory back after some minutes without a question."""
        if self._sleep is not None:
            self._sleep.cancel()
        self._sleep = threading.Timer(IDLE_S, self.stop)
        self._sleep.daemon = True
        self._sleep.start()

    def stop(self) -> None:
        with self.lock:
            proc, self.proc = self.proc, None
            if self.line is not None:
                self.line.close()
                self.line = None
            if proc is not None:
                proc.kill()
                proc.wait()

    def _ask(self, state, question: dict) -> dict:
        body = json.dumps({"state": state, "questions": {"a": question}})
        for last in (False, True):
            try:
                self.line.request("POST", "/v1/systemone", body, {"Content-Type": "application/json"})
                return json.loads(self.line.getresponse().read())["answers"]["a"]
            except (ConnectionError, http.client.HTTPException) as exc:  # the server closes a line that was silent for some seconds
                if not last and self.ready():
                    self.line.close()  # the next request opens it again
                    continue
                why = exc
            except (OSError, ValueError, KeyError, AttributeError) as exc:
                why = exc
            self.stop()
            raise RuntimeError(f"the quick mind stopped ({type(why).__name__})") from why

    def yes(self, state, text: str) -> float:
        return self._ask(state, {"type": "noul", "instructions": text})["noul"]

    def pick(self, state, text: str, options: list[str]) -> list[float]:
        names = {f"{o.split(':')[0]}" if o.startswith("something else") else o: (o.split(": ", 1)[1] if o.startswith("something else") else "") for o in options}
        got = self._ask(state, {"type": "choice", "instructions": text, "criteria": names})["probabilities"]
        return [got[n] for n in names]

    def decide(self, lines: list[Line], title: str, text: str, buttons: list[str]) -> Choice:
        buttons = list(dict.fromkeys(b[:60] for b in buttons))[:MAX_BUTTONS]  # the caller gives each name once
        with self.lock:
            return decide(self.yes, self.pick, lines, title[:100], text, buttons)


# ------------------------------------------------------------------ installation
def install(ask: Callable[[str], str] = input) -> int:
    print("The quick mind: qev-0.8b (Labqoat, Apache-2.0), run by llama.cpp (MIT). It runs only on this computer.")
    for name, (address, size, _) in FILES.items():
        print(f"  {size:4} MB  {address}")
    print(f"  folder   {HOME}")
    if ask("Download and install? [y/N] ").strip().lower() not in {"y", "yes"}:
        return 1
    HOME.mkdir(parents=True, exist_ok=True)
    for name, (address, _, digest) in FILES.items():
        path = HOME / name
        if not path.exists():
            subprocess.run(["curl", "-fL", "--progress-bar", "-o", f"{path}.part", address], check=True)
            os.replace(f"{path}.part", path)
        with open(path, "rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                path.unlink()
                print(f"{name} is not the expected file. Nothing uses it. Run this again.")
                return 1
    with tarfile.open(HOME / "llama.tar.gz") as t:
        t.extractall(HOME, filter="data")
    print("Ready. " + (why_not() or "Claude uses it by itself."))
    return 0


def main(argv: list[str]) -> int:
    if argv == ["install"]:
        return install()
    if argv == ["remove"]:
        shutil.rmtree(HOME, ignore_errors=True)
        print(f"{HOME} is deleted.")
        return 0
    print(why_not() or "The quick mind is ready.")
    print("usage: skyclaude quick [install|remove]")
    return 0
