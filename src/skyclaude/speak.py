"""SkyClaude says its answers aloud, on this computer. Nothing is sent anywhere.

Linux: the Kokoro voice of the claude-voice service (a sentence in about 0.1 s), else speech-dispatcher (`spd-say`).
Windows: the voice of Windows. It is quiet the moment you speak, and it does not take its own voice for yours.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections import deque

from .desktop import IS_WINDOWS
from .proc import end

VOICE, SPEED = "af_heart", 1.12
MOST = 600  # characters; nobody listens to a whole page
ECHO_S = 1.5  # so long after its last word a microphone can still bring it
SYMBOLS = {"→": " to ", "&": " and ", "%": " percent", "°C": " degrees", "°": " degrees", "✓": "", "…": ".", "*": "", "`": "", "#": "", "|": ", ", "_": " "}
# Reads one line at a time; an empty line makes it quiet.
WINDOWS_VOICE = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.Rate = 1; "
                 "[Console]::InputEncoding = [Text.Encoding]::UTF8; "
                 "while (($l = [Console]::In.ReadLine()) -ne $null) { if ($l) { $s.SpeakAsync($l) | Out-Null } else { $s.SpeakAsyncCancelAll() } }")


def spoken(text: str) -> str:
    """The text as a person would say it: no addresses, no signs."""
    text = re.sub(r"https?://(?:www\.)?([\w.-]+)\S*", r"\1", text)
    for sign, word in SYMBOLS.items():
        text = text.replace(sign, word)
    text = re.sub(r"\s+([.,!?])", r"\1", " ".join(text.split())).strip(" ,;:-")
    if len(text) > MOST:
        text = text[:MOST].rsplit(".", 1)[0] + ". The rest is on the screen."
    return text


def sentences(text: str) -> list[str]:
    """Short pieces, so that the first one is heard at once."""
    out: list[str] = []
    for part in re.split(r"(?<=[.!?;:])\s+", text):
        if out and len(out[-1]) < 12:
            out[-1] += " " + part
        elif part:
            out.append(part)
    return out


def _plain(text: str) -> list[str]:
    return re.sub(r"[^\w\s]", "", text.lower()).split()


class Kokoro:
    """The text-to-speech half of the claude-voice service."""

    def __init__(self, sock: str, voice: str = VOICE, speed: float = SPEED):
        self.sock, self.voice, self.speed, self.folder = sock, voice, speed, os.path.dirname(sock)

    async def make(self, text: str) -> str:
        fd, path = tempfile.mkstemp(suffix=".wav", prefix="skyclaude-say-", dir=self.folder)
        os.close(fd)
        try:
            reader, writer = await asyncio.open_unix_connection(self.sock)
            try:
                writer.write(json.dumps({"op": "tts", "text": text, "out": path, "voice": self.voice, "speed": self.speed}).encode() + b"\n")
                await writer.drain()
                answer = json.loads(await asyncio.wait_for(reader.readline(), 20.0) or b"{}")
            finally:
                writer.close()
            if not answer.get("ok"):
                raise OSError(str(answer.get("error", "no sound")))
            return path
        except BaseException:
            forget(path)
            raise


def forget(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def kokoro_socket() -> str | None:
    if IS_WINDOWS:
        return None
    sock = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "claude-voice-tts.sock")
    return sock if os.path.exists(sock) and player() else None


def player() -> str | None:
    """pw-play waits 2.5 s after the last sound, which would be a hole after each sentence."""
    return shutil.which("paplay") or shutil.which("pw-play")


async def headset() -> bool:
    """You hear it in your ears: the microphone cannot hear it. Then your first sound may stop it."""
    if IS_WINDOWS or not shutil.which("pactl"):
        return False
    try:
        proc = await asyncio.create_subprocess_exec("pactl", "--format=json", "list", "sinks", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        sinks = json.loads((await asyncio.wait_for(proc.communicate(), 2))[0])
        proc = await asyncio.create_subprocess_exec("pactl", "get-default-sink", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        name = (await asyncio.wait_for(proc.communicate(), 2))[0].decode().strip()
    except (OSError, ValueError, asyncio.TimeoutError):
        return False
    return in_ears(next((s for s in sinks if s.get("name") == name), {}))


def in_ears(sink: dict) -> bool:
    about = " ".join(str(x) for x in (sink.get("active_port"), sink.get("description"), (sink.get("properties") or {}).get("device.form_factor"))).lower()
    return bool(re.search(r"head(?:set|phone)|earbud|airpod|buds|hands-?free", about))


class Speaker:
    """One voice. `say` returns at once; `hush` makes it quiet at once."""

    def __init__(self, on: bool = True, voice: str = VOICE, speed: float = SPEED, out=lambda _m: None):
        self.on, self.voice, self.speed, self.out = on, voice, speed, out
        self.queue: deque[str] = deque()
        self.job: asyncio.Task | None = None
        self.player: asyncio.subprocess.Process | None = None
        self.windows_voice: asyncio.subprocess.Process | None = None
        self.private = False  # in a headset
        self.said: deque[tuple[float, list[str]]] = deque(maxlen=8)  # (when it ended or will end, words)
        self.failed = False
        self.system = False  # it speaks through speech-dispatcher

    @property
    def talking(self) -> bool:
        return self.job is not None and not self.job.done()

    def say(self, text: str, *, now: bool = False) -> None:
        """now: this is more important than what it says at the moment."""
        text = spoken(text)
        if not self.on or self.failed or not re.search(r"\w", text):
            return
        if now:
            self.hush()
        elif any(" ".join(_plain(text)) == " ".join(_plain(q)) for q in self.queue):
            return
        self.queue.extend(sentences(text))
        if not self.talking:
            self.job = asyncio.ensure_future(self._run())
            self.job.add_done_callback(lambda t: t.cancelled() or t.exception())

    REST_S = 45.0
    used = float("-inf")

    def warm(self) -> None:
        """You begin to speak: the voice model needs 2 s after a long rest, so wake it up now."""
        sock = kokoro_socket() if self.on and time.monotonic() - self.used > self.REST_S else None
        if sock is None:
            return
        self.used = time.monotonic()
        made = asyncio.ensure_future(Kokoro(sock, self.voice, self.speed).make("Okay."))
        made.add_done_callback(lambda t: None if t.cancelled() or t.exception() else forget(t.result()))

    def hush(self) -> bool:
        """True if it was talking."""
        was = self.talking
        self.queue.clear()
        if self.job is not None:
            self.job.cancel()
            self.job = None
        if was and self.said:
            self.said[-1] = (time.monotonic(), self.said[-1][1])
        if self.player is not None and self.player.returncode is None:
            try:
                self.player.kill()
            except ProcessLookupError:
                pass
            if self.system:
                subprocess.Popen(["spd-say", "--stop"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if was and self.windows_voice is not None and self.windows_voice.returncode is None:
            self.windows_voice.stdin.write(b"\n")
        return was

    def user_talks(self) -> bool:
        """The microphone hears a voice. In a headset this is you; from loudspeakers it can be this voice itself (see `echo`)."""
        return self.talking and self.private and self.hush()

    def echo(self, words: str) -> bool:
        """These words are what this voice said a moment ago, not a request of yours."""
        if self.private:
            return False
        heard, now = _plain(words), time.monotonic()
        if not self.said or now > self.said[-1][0] + ECHO_S:
            return False
        own = {w for until, said in self.said if now < until + 20 for w in said}  # one long sentence of the microphone can hold several of these
        return bool(heard) and bool(own) and sum(w in own for w in heard) >= 0.8 * len(heard)

    async def _run(self) -> None:
        ears, sock = asyncio.ensure_future(headset()), kokoro_socket()
        ears.add_done_callback(lambda t: t.cancelled() or setattr(self, "private", t.result()))
        try:
            if sock is not None:
                await self._kokoro(Kokoro(sock, self.voice, self.speed))
            else:
                await self._system()
        except (OSError, ValueError, asyncio.TimeoutError) as exc:
            if sock is not None:  # the service stopped in the middle
                try:
                    return await self._system()
                except OSError as other:
                    exc = other
            self.failed = True
            self.out(f"no voice output: {str(exc)[:120]}")

    async def _kokoro(self, kokoro: Kokoro) -> None:
        ahead: tuple[str, asyncio.Task] | None = None  # the next sentence is made while this one plays
        path = ""
        try:
            while ahead is not None or self.queue:
                if ahead is None:
                    text = self.queue.popleft()
                    ahead = text, asyncio.create_task(kokoro.make(text))
                path = await asyncio.shield(ahead[1])
                self.said.append((time.monotonic() + 60, _plain(ahead[0])))
                ahead = None
                self.player = await asyncio.create_subprocess_exec(player(), path, stdin=asyncio.subprocess.DEVNULL,
                                                                   stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
                if self.queue:
                    text = self.queue.popleft()
                    ahead = text, asyncio.create_task(kokoro.make(text))
                await self.player.wait()
                self.used = time.monotonic()
                self.said[-1] = (time.monotonic(), self.said[-1][1])
                forget(path)
                path = ""
        finally:
            if path:
                forget(path)
            if ahead is not None:  # you interrupted: nobody plays it
                ahead[1].add_done_callback(lambda t: None if t.cancelled() or t.exception() else forget(t.result()))

    async def _system(self) -> None:
        """Without the service."""
        self.system = not IS_WINDOWS
        while self.queue:
            text = self.queue.popleft()
            self.said.append((time.monotonic() + 60, _plain(text)))
            if IS_WINDOWS:
                if self.windows_voice is None or self.windows_voice.returncode is not None:
                    self.windows_voice = await asyncio.create_subprocess_exec(
                        "powershell", "-NoProfile", "-Command", WINDOWS_VOICE, stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL, creationflags=0x08000000)
                self.windows_voice.stdin.write(text.encode() + b"\n")
                await self.windows_voice.stdin.drain()
                await asyncio.sleep(0.4 + 0.065 * len(text))  # about its length
            else:
                tool = shutil.which("spd-say")
                if tool is None:
                    raise OSError("neither the claude-voice service nor spd-say is there")
                self.player = await asyncio.create_subprocess_exec(tool, "--wait", "--", text, stdin=asyncio.subprocess.DEVNULL,
                                                                   stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
                await self.player.wait()
            self.said[-1] = (time.monotonic(), self.said[-1][1])

    async def aclose(self) -> None:
        self.hush()
        if self.windows_voice is not None:
            await end(self.windows_voice)
