"""Claude through the installed Claude Code CLI, signed in with your own plan.

    claude-code:sonnet    claude-code:haiku    claude-code:claude-opus-5-5

No API key. SkyClaude runs the official `claude` command in print mode and
never reads its login. Each request gets its own process, with no tools, MCP
servers, plugins, hooks, CLAUDE.md or saved session, so text on the screen
cannot make Claude Code do anything except answer. One spare process waits
for the next request, which hides most of the start-up time.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, AsyncIterator, Sequence

from ..proc import end
from ._http import on_close
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec

KEEP_ENV = {"CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_GIT_BASH_PATH"}
PLAN_SOURCES = {None, "none", "oauth"}  # anything else is a billed API key
REPLY_TIMEOUT_S = 60.0
LINE_LIMIT = 16 * 1024 * 1024
# Haiku and Sonnet both think silently on complex/image turns, which added 1-4 s of dead wait
# (measured with real desktop screenshot: Sonnet dropped 224 -> 17 output tokens, 1776 -> 772 ms TTFT).
# CLAUDE_CODE_EXTRA_BODY is a setting of Claude Code; the empty edits list removes a field the API
# accepts only with thinking. NotAccepted falls back automatically if a model or CLI rejects it.
AT_ONCE = {"haiku", "claude-haiku-5-5", "sonnet", "claude-sonnet-4-6", "claude-sonnet-5-5"}


class NotAccepted(ProviderError):
    """This Claude Code or model does not know the setting above."""


def at_once(model: str) -> dict[str, str]:
    body = {"thinking": {"type": "disabled"}, "context_management": {"edits": []}}
    fast = model in AT_ONCE or model.startswith(("haiku", "sonnet", "claude-haiku-", "claude-sonnet-"))
    return {"CLAUDE_CODE_EXTRA_BODY": json.dumps(body)} if fast else {}


def command(binary: str, model: str, system: str) -> list[str]:
    return [
        binary, "-p", "--model", model, "--effort", "low", "--system-prompt", system or "Answer briefly.",
        "--input-format", "stream-json", "--output-format", "stream-json", "--include-partial-messages", "--verbose",
        "--safe-mode", "--strict-mcp-config", "--tools", "", "--disable-slash-commands", "--no-chrome",
        "--permission-prompts", "none", "--no-session-persistence",
    ]


def find_claude() -> str | None:
    """The program itself. On Windows, npm makes a claude.cmd; cmd.exe would break our long arguments."""
    found = shutil.which("claude")
    if found and Path(found).suffix.lower() in {".cmd", ".bat", ".ps1"}:
        package = Path(found).parent / "node_modules/@anthropic-ai/claude-code"
        real = next((p for p in (package / "bin/claude.exe", Path.home() / ".local/bin/claude.exe") if p.exists()), None)
        return str(real) if real else None
    return found


def child_env(env: dict[str, str]) -> dict[str, str]:
    """Drop API keys (they would be billed instead of the plan) and the
    settings of a Claude Code session SkyClaude may have been started from."""
    return {k: v for k, v in env.items()
            if k in KEEP_ENV or not k.startswith(("ANTHROPIC_", "CLAUDE"))}


def user_message(messages: list[Message], images: Sequence[Frame]) -> dict[str, Any]:
    turns = [m for m in messages if m.role != "system"]
    text = turns[0].content if len(turns) == 1 else "\n\n".join(f"[{m.role}]\n{m.content}" for m in turns)
    content: list[dict] = [
        {"type": "image", "source": {"type": "base64", "media_type": f.mime, "data": f.b64()}} for f in images
    ]
    content.append({"type": "text", "text": text})
    return {"type": "user", "message": {"role": "user", "content": content}}


class ClaudeCodeProvider:
    supports_images = True
    supports_audio_in = False

    def __init__(self, model: str, binary: str | None = None, spares: int = 1):
        self.model = model
        self.name = f"claude-code:{model}"
        self.binary = binary or find_claude()
        self.timing = StreamTiming()
        self.spares = spares  # warm processes to keep (about 165 MB each)
        self._pool: list[tuple[str, asyncio.subprocess.Process]] = []
        self._warming: set[asyncio.Task] = set()
        self._closed = False
        self._talks: list[Conversation] = []
        self.extra_env = at_once(model)

    async def _spawn(self, system: str) -> asyncio.subprocess.Process:
        if not self.binary:
            raise ProviderError("the `claude` command is missing. Install Claude Code, then run: claude auth login")
        return await asyncio.create_subprocess_exec(
            *command(self.binary, self.model, system), env=child_env(dict(os.environ)) | self.extra_env, cwd=tempfile.gettempdir(),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            limit=LINE_LIMIT)

    async def _take(self, system: str) -> asyncio.subprocess.Process:
        while self._pool:
            prompt, proc = self._pool.pop(0)
            if prompt == system and proc.returncode is None:
                return proc
            await end(proc)
        return await self._spawn(system)

    async def _warm(self, system: str) -> None:
        proc = await self._spawn(system)
        if self._closed:
            await end(proc)
        else:
            self._pool.append((system, proc))

    def _refill(self, system: str) -> None:
        on_close(self.aclose)
        while not self._closed and len(self._pool) + len(self._warming) < self.spares:
            task = asyncio.create_task(self._warm(system))
            self._warming.add(task)
            task.add_done_callback(self._warming.discard)

    async def warm(self, system: str) -> None:
        """Start the spare processes before the first request."""
        self._refill(system)
        await asyncio.gather(*self._warming, return_exceptions=True)

    async def converse(self, system: str) -> "Conversation":
        """One conversation that stays open, for live video (sky_live.py)."""
        on_close(self.aclose)
        talk = Conversation(self, await self._spawn(system), system)
        self._talks.append(talk)
        return talk

    async def aclose(self) -> None:
        self._closed = True
        while self._talks:
            await self._talks.pop().close()
        await asyncio.gather(*self._warming, return_exceptions=True)
        while self._pool:
            await end(self._pool.pop()[1])
        self._closed = False

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        try:
            async for text in self._stream(messages, images):
                yield text
        except NotAccepted:  # it comes before the first word
            while self._pool:
                await end(self._pool.pop()[1])
            async for text in self._stream(messages, images):
                yield text

    async def _stream(self, messages: list[Message], images: Sequence[Frame]) -> AsyncIterator[str]:
        timing = self.timing = StreamTiming()
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        proc = await self._take(system)
        try:
            self._refill(system)
            try:
                proc.stdin.write(json.dumps(user_message(messages, images)).encode() + b"\n")
                await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass  # it exited: the reason is on stdout
            async for text in self._read(proc, timing):
                yield text
        finally:
            await end(proc)
        timing.mark_done()

    async def _read(self, proc, timing: StreamTiming) -> AsyncIterator[str]:
        while True:
            try:
                line = await asyncio.wait_for(proc.stdout.readline(), REPLY_TIMEOUT_S)
            except asyncio.TimeoutError as exc:
                raise ProviderError("Claude Code did not answer in time") from exc
            if not line:
                raise ProviderError("Claude Code stopped without an answer. Check it with: claude auth status")
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            kind = ev.get("type")
            if kind == "system" and ev.get("subtype") == "init":
                if ev.get("apiKeySource") not in PLAN_SOURCES:
                    raise ProviderError("Claude Code is using an API key, not your plan. Run: claude auth login")
            elif kind == "stream_event":
                event = ev.get("event", {})
                timing.mark_headers()
                delta = event.get("delta", {})
                if event.get("type") == "content_block_delta" and delta.get("type") == "text_delta" and delta.get("text"):
                    timing.mark_token()
                    yield delta["text"]
            elif kind == "result":
                usage = ev.get("usage") or {}
                timing.input_tokens = sum(usage.get(k) or 0 for k in (
                    "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
                timing.output_tokens = usage.get("output_tokens")
                if ev.get("is_error"):
                    # For example: not signed in, or the plan's usage limit is reached.
                    if "not logged in" in str(ev.get("result")).lower():
                        raise ProviderError("Claude Code is not logged in. Open a terminal and run: claude auth login")
                    why = str(ev.get("result") or ev.get("subtype"))[:300]
                    if self.extra_env and "400" in why and "think" in why.lower():
                        self.extra_env = {}  # from now on as Claude Code does it by itself
                        raise NotAccepted(f"Claude Code: {why}")
                    raise ProviderError(f"Claude Code: {why}")
                return


class Conversation:
    """A Claude Code process that keeps its context, so that it remembers
    the earlier pictures. One turn at a time."""

    def __init__(self, provider: ClaudeCodeProvider, proc, system: str = ""):
        self.provider, self.proc, self.system = provider, proc, system
        self.images = 0  # pictures in the context so far
        self.turns = 0
        self.busy = self.cut = False

    async def say(self, text: str, images: Sequence[Frame] = ()) -> AsyncIterator[str]:
        if self.busy:
            raise ProviderError("the conversation is still answering")
        timing = self.provider.timing = StreamTiming()
        self.busy, self.cut, finished = True, False, False
        self.images += len(images)
        self.turns += 1
        try:
            try:
                async for part in self._turn(text, images, timing):
                    yield part
            except ProviderError as exc:
                if self.cut and self.alive and "did not answer" not in str(exc):
                    finished = True
                    return  # the answer that you took back
                if not isinstance(exc, NotAccepted):
                    raise
                # it comes before the first word of the first answer
                await end(self.proc)
                self.proc = await self.provider._spawn(self.system)
                async for part in self._turn(text, images, timing):
                    yield part
            finished = True
        finally:
            self.busy = False
            if not finished:
                await self.close()  # half an answer is still in the pipe: do not use it again
        timing.mark_done()

    async def _turn(self, text: str, images: Sequence[Frame], timing: StreamTiming) -> AsyncIterator[str]:
        try:
            self.proc.stdin.write(json.dumps(user_message([Message("user", text)], images)).encode() + b"\n")
            await self.proc.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            pass
        async for part in self.provider._read(self.proc, timing):
            yield part

    def interrupt(self) -> bool:
        """End the running answer now. The conversation stays usable, as after Esc in Claude Code."""
        if not self.busy or self.cut or self.proc.returncode is not None:
            return False
        self.cut = True
        try:
            self.proc.stdin.write(json.dumps({"type": "control_request", "request_id": f"cut{self.turns}", "request": {"subtype": "interrupt"}}).encode() + b"\n")
        except (OSError, RuntimeError):
            return False
        return True

    @property
    def alive(self) -> bool:
        return self.proc.returncode is None

    async def close(self) -> None:
        if self in self.provider._talks:
            self.provider._talks.remove(self)
        await end(self.proc)


def create(model: str, config) -> ClaudeCodeProvider:
    return ClaudeCodeProvider(model)
