"""Tells a voice from noise (hiss, fans, keys), however loud the noise is, and
the voice of a person from the sound of a video that the speakers play."""
from __future__ import annotations

import asyncio
import struct
import sys
from collections import deque
from pathlib import Path

from ..desktop import IS_WINDOWS
from ..proc import end
from .sources import at_once
from .whisper_local import whisper_python

WORKER = Path(__file__).with_name("speech_worker.py")
BLOCK = 1024  # bytes: 32 ms at 16 kHz
CHUNK_MS = 32
START, STAY = 0.5, 0.3
QUIET_DB = -58.0  # the speakers are silent
SAME = 0.6  # correlation of the loudness curves: the microphone hears the speakers
LAGS = range(-3, 16)  # blocks: the sound needs up to half a second to the speakers and back


def correlation(a: list[float], b: list[float]) -> float:
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    va, vb = sum((x - ma) ** 2 for x in a), sum((x - mb) ** 2 for x in b)
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (va * vb) ** 0.5 if va > 1 and vb > 1 else 0.0


def from_speakers(mic: list[float], played: list[float], n: int) -> bool | None:
    """Is the sound of the last n blocks what the speakers play? None: too short to know."""
    n = min(n, len(mic) - max(LAGS))
    if n <= 0 or max(played[-n - max(LAGS):], default=-99.0) < QUIET_DB:
        return False
    if n * CHUNK_MS < 800:
        return None
    end = len(mic)
    floor = sorted(mic)[len(mic) // 10]
    heard = [max(x, floor) for x in mic[end - n:]]
    best = 0.0
    for lag in LAGS:
        stop = end - lag
        part = [max(x, QUIET_DB) for x in played[max(0, stop - n):min(stop, end)]]
        best = max(best, correlation(heard[:len(part)], part) if len(part) > n * 0.8 else 0.0)
    return best >= SAME


class SpeechDetector:
    def __init__(self) -> None:
        self._proc: asyncio.subprocess.Process | None = None
        self._speakers: asyncio.Task | None = None
        self._played = bytearray()
        self.talking = False
        self.mic: deque[float] = deque(maxlen=800)  # 25 s
        self.played: deque[float] = deque(maxlen=800)

    async def start(self) -> "SpeechDetector":
        python = whisper_python()
        if python is None:
            raise RuntimeError("faster-whisper is not installed")
        self._proc = await asyncio.create_subprocess_exec(
            python, "-I", str(WORKER), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            await asyncio.wait_for(self._proc.stdout.readexactly(12), 30)
        except BaseException:
            await self.aclose()
            raise
        return self

    def watch_speakers(self, on: bool) -> None:
        if self._speakers is not None:
            self._speakers.cancel()
            self._speakers = None
        self._played.clear()
        if on:
            self._speakers = asyncio.create_task(self._listen_to_speakers())

    async def _listen_to_speakers(self) -> None:
        """What this computer plays now. Only its loudness is used."""
        command = [sys.executable, "-I", str(Path(__file__).parents[1] / "windows" / "loopback.py")] if IS_WINDOWS else \
            at_once("pw-record", "--latency=10ms", "-P", "{ stream.capture.sink=true }", "--raw", "--rate", "16000", "--channels", "1", "--format", "s16", "-")
        proc = await asyncio.create_subprocess_exec(
            *command, stdin=asyncio.subprocess.PIPE if IS_WINDOWS else None, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            while data := await proc.stdout.read(BLOCK):
                self._played += data
                del self._played[:-4 * BLOCK]
        finally:
            await end(proc)

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def voiced(self, pcm: bytes) -> bool:
        """One block of 32 ms."""
        played = bytes(self._played[:BLOCK]).ljust(BLOCK, b"\0")
        del self._played[:BLOCK]
        self._proc.stdin.write(pcm[:BLOCK].ljust(BLOCK, b"\0") + played)
        await self._proc.stdin.drain()
        p, mic, speakers = struct.unpack("<3f", await asyncio.wait_for(self._proc.stdout.readexactly(12), 5))
        self.mic.append(mic)
        self.played.append(speakers)
        self.talking = p >= (STAY if self.talking else START)
        return self.talking

    def from_speakers(self, seconds: float, final: bool = False) -> bool | None:
        """final: the sentence is over, so a short one is judged together with the moment before it."""
        n = round(seconds * 1000 / CHUNK_MS)
        return from_speakers(list(self.mic), list(self.played), max(n, 26) if final else n)

    async def aclose(self) -> None:
        self.watch_speakers(False)
        proc, self._proc = self._proc, None
        if proc is not None:
            await end(proc)
