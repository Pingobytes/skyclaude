"""Audio sources yielding mono PCM16 chunks: WAV files (real-time paced or
fast) and the live microphone (optional `voice` extra)."""
from __future__ import annotations

import array
import asyncio
import shutil
import time
import wave
from pathlib import Path
from typing import AsyncIterator

from ..linux import IS_LINUX
from ..proc import end

CHUNK_MS = 30


def read_wav(path: str | Path) -> tuple[bytes, int]:
    """Return (mono PCM16LE bytes, sample_rate)."""
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError("only 16-bit PCM WAV is supported")
        rate = w.getframerate()
        ch = w.getnchannels()
        data = w.readframes(w.getnframes())
    if ch == 1:
        return data, rate
    samples = array.array("h")
    samples.frombytes(data)
    mono = array.array("h", (sum(samples[i : i + ch]) // ch for i in range(0, len(samples), ch)))
    return mono.tobytes(), rate


def write_wav(path: str | Path, pcm: bytes, rate: int) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)


def resample(pcm: bytes, src: int, dst: int) -> bytes:
    """Linear resampling of mono PCM16, good enough for speech."""
    if src == dst:
        return pcm
    s = array.array("h")
    s.frombytes(pcm)
    n = int(len(s) * dst / src)
    out = array.array("h", [0] * n)
    for i in range(n):
        pos = i * src / dst
        j = int(pos)
        frac = pos - j
        a = s[j] if j < len(s) else 0
        b = s[j + 1] if j + 1 < len(s) else a
        out[i] = int(a + (b - a) * frac)
    return out.tobytes()


async def wav_chunks(path: str | Path, realtime: bool = True, chunk_ms: int = CHUNK_MS) -> AsyncIterator[tuple[bytes, int]]:
    pcm, rate = read_wav(path)
    step = rate * chunk_ms // 1000 * 2
    for i in range(0, len(pcm), step):
        if realtime:
            await asyncio.sleep(chunk_ms / 1000)
        yield pcm[i : i + step], rate


def at_once(*command: str) -> tuple[str, ...]:
    """pw-record writes to a pipe in lumps of 4096 bytes: 128 ms of sound, so each word came up to 128 ms late.
    Without the buffer of the C library it writes every 21 ms."""
    return ("stdbuf", "-o0", *command) if shutil.which("stdbuf") else command


async def _pipewire_chunks(rate: int, chunk_ms: int) -> AsyncIterator[bytes]:
    """Default PipeWire microphone through pw-record (package pipewire-bin)."""
    tries, began = 0, 0.0
    while True:
        if time.monotonic() - began > 30:
            tries = 0
        tries, began = tries + 1, time.monotonic()
        proc = await asyncio.create_subprocess_exec(
            *at_once("pw-record", "--latency=10ms", "--raw", "--rate", str(rate), "--channels", "1", "--format", "s16", "-"),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            while True:
                yield await proc.stdout.readexactly(rate * chunk_ms // 1000 * 2)
        except asyncio.IncompleteReadError as exc:
            if tries >= 4:  # PipeWire can restart, or the headset went away: then another microphone is the default
                raise RuntimeError("the microphone stream stopped (pw-record)") from exc
        finally:
            await end(proc)
        await asyncio.sleep(0.4 * tries)


async def pump(chunks: AsyncIterator) -> AsyncIterator:
    """Reads on while a request runs, so that no word is lost in a full pipe."""
    queue: asyncio.Queue = asyncio.Queue(maxsize=2000)

    async def read() -> None:
        try:
            async for chunk in chunks:
                await queue.put((chunk, None))
            await queue.put((None, None))
        except Exception as exc:
            await queue.put((None, exc))

    job = asyncio.create_task(read())
    try:
        while True:
            chunk, error = await queue.get()
            if error is not None:
                raise error
            if chunk is None:
                return
            yield chunk
    finally:
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)


async def mic_chunks(rate: int = 16000, chunk_ms: int = CHUNK_MS) -> AsyncIterator[tuple[bytes, int]]:
    """Live microphone: PipeWire on Linux, else sounddevice (pip install 'skyclaude[voice]')."""
    if IS_LINUX:
        async for chunk in _pipewire_chunks(rate, chunk_ms):
            yield chunk, rate
        return
    try:
        import sounddevice as sd
    except ImportError as exc:  # pragma: no cover - optional
        raise RuntimeError("live mic needs the voice extra: pip install 'skyclaude[voice]'") from exc
    loop = asyncio.get_running_loop()
    q: asyncio.Queue[bytes] = asyncio.Queue()

    def cb(indata, frames, t, status):  # pragma: no cover - needs hardware
        loop.call_soon_threadsafe(q.put_nowait, bytes(indata))

    blocksize = rate * chunk_ms // 1000
    with sd.RawInputStream(samplerate=rate, channels=1, dtype="int16", blocksize=blocksize, callback=cb):
        while True:
            try:
                yield await asyncio.wait_for(q.get(), 5), rate
            except asyncio.TimeoutError as exc:
                raise RuntimeError("the microphone sends no sound any more") from exc
