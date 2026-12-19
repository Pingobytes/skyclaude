"""`whisper:<model>`: speech-to-text on this computer with faster-whisper.

Uses an existing install: the uv tool `whisper-ctranslate2`, or the Python in
SKYCLAUDE_WHISPER_PYTHON. The model stays loaded while SkyClaude runs.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

from ..desktop import IS_WINDOWS, language
from ..proc import end
from ..providers._http import on_close
from .sources import resample

RATE = 16000
LOAD_TIMEOUT_S = 90.0
WORKER = Path(__file__).with_name("whisper_worker.py")


def whisper_python() -> str | None:
    env = os.environ.get("SKYCLAUDE_WHISPER_PYTHON")
    if env:
        path = Path(env)
    elif IS_WINDOWS:
        path = Path(os.environ.get("APPDATA", "")) / "uv/tools/whisper-ctranslate2/Scripts/python.exe"
    else:
        path = Path.home() / ".local/share/uv/tools/whisper-ctranslate2/bin/python"
    return str(path) if path.exists() else None


def _environment(python: str) -> dict[str, str]:
    env = {**os.environ}
    env.setdefault("SKYCLAUDE_WHISPER_LANGUAGE", language())
    if IS_WINDOWS:
        libs = sorted(Path(python).parent.parent.glob("Lib/site-packages/nvidia/*/bin"))
        env["PATH"] = os.pathsep.join([*map(str, libs), env.get("PATH", "")])
    else:
        env["LD_LIBRARY_PATH"] = _cuda_path(python)
    return env


def _cuda_path(python: str) -> str:
    """CUDA libraries that pip installed next to faster-whisper."""
    libs = sorted(Path(python).parent.parent.glob("lib/python3*/site-packages/nvidia/*/lib"))
    return ":".join([*map(str, libs), *filter(None, [os.environ.get("LD_LIBRARY_PATH")])])


class LocalWhisper:
    def __init__(self, model: str):
        self.model = model or "small"
        self.name = f"whisper:{self.model} (this computer)"
        self.last_ms = 0.0
        self._proc: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()

    async def _reply(self, timeout: float) -> dict:
        line = await asyncio.wait_for(self._proc.stdout.readline(), timeout)
        if not line:
            raise RuntimeError("the local whisper worker stopped")
        data = json.loads(line)
        if "error" in data:
            raise RuntimeError(f"local whisper: {data['error']}")
        return data

    async def start(self) -> None:
        """Load the model now, so the first words are not delayed."""
        async with self._lock:
            await self._start()

    async def _start(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            return
        python = whisper_python()
        if python is None:
            raise RuntimeError("faster-whisper is not installed: uv tool install whisper-ctranslate2")
        self._proc = await asyncio.create_subprocess_exec(
            python, "-I", str(WORKER), self.model, env=_environment(python),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        on_close(self.aclose)
        try:
            await self._reply(LOAD_TIMEOUT_S)
        except BaseException:
            await self.aclose()
            raise

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        t0 = time.perf_counter()
        async with self._lock:
            try:
                await self._start()
                audio = resample(pcm, rate, RATE)
                self._proc.stdin.write(json.dumps({"bytes": len(audio)}).encode() + b"\n" + audio)
                await self._proc.stdin.drain()
                text = (await self._reply(30.0))["text"]
            except (asyncio.CancelledError, asyncio.TimeoutError):
                await self.aclose()  # a late reply must not answer the next question
                raise
        self.last_ms = (time.perf_counter() - t0) * 1000
        return text

    async def aclose(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            await end(proc)


class VoicedWhisper:
    """The speech model of the claude-voice service (large-v3-turbo, float16, beam 5), already loaded on the GPU.

    It understands better than our int8 copy and needs no second copy in the graphics memory."""

    def __init__(self, sock: str, backup: LocalWhisper):
        self.sock, self.backup = sock, backup
        self.name = "whisper:large-v3-turbo (claude-voice service)"
        self.last_ms = 0.0
        self.lang = os.environ.get("SKYCLAUDE_WHISPER_LANGUAGE") or language() or "en"

    async def start(self) -> None:
        pass

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        import tempfile
        import wave

        t0 = time.perf_counter()
        audio = resample(pcm, rate, RATE)
        fd, path = tempfile.mkstemp(suffix=".wav", prefix="skyclaude-", dir=os.path.dirname(self.sock))
        try:
            with os.fdopen(fd, "wb") as f, wave.open(f, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(RATE)
                w.writeframes(audio)
            reader, writer = await asyncio.open_unix_connection(self.sock)
            writer.write(json.dumps({"op": "stt", "wav": path, "lang": self.lang[:2]}).encode() + b"\n")
            await writer.drain()
            data = json.loads(await asyncio.wait_for(reader.readline(), 30.0))
            writer.close()
        except (OSError, ValueError, asyncio.TimeoutError):
            return await self.backup.transcribe(pcm, rate)  # the service stopped: our own copy answers
        finally:
            os.unlink(path)
        if "error" in data:
            return await self.backup.transcribe(pcm, rate)
        self.last_ms = (time.perf_counter() - t0) * 1000
        return data.get("text", "")

    async def aclose(self) -> None:
        await self.backup.aclose()


def voiced_socket() -> str | None:
    if IS_WINDOWS or os.environ.get("SKYCLAUDE_OWN_WHISPER"):
        return None
    sock = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "claude-voice-stt.sock")
    import socket

    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(1.0)
            s.connect(sock)
            s.sendall(b'{"op": "ping"}\n')
            return sock if b"ok" in s.recv(100) else None
    except OSError:
        return None


_shared: dict[str, LocalWhisper] = {}


def create(model: str) -> LocalWhisper:
    """One loaded model per process."""
    own = _shared.setdefault(model, LocalWhisper(model))
    if "large-v3-turbo" in model and (sock := voiced_socket()):
        return VoicedWhisper(sock, own)
    return own
