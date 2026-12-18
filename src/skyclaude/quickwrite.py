"""Quick write: hold a key alone, talk, let go.

- Right Ctrl: your words go into the text field that has the keyboard. Speech
  recognition runs on this computer, so the text is there about 0.2 s after you
  let go. Nothing goes to Claude.
- Right Alt: Claude changes the selected text as you say ("make it shorter",
  "translate to German"). With nothing selected, Claude writes new text from
  your words and the screen ("answer that I come on Friday").

A key counts only if you press no other key while you hold it, so Right Ctrl+C
stays Copy. The text is pasted in one step: a new line in it never presses Enter.
"""
from __future__ import annotations

import asyncio
import re
import subprocess
import time
from collections import deque

from .desktop import IS_WINDOWS, kwin

SHORTEST_S = 0.3  # a shorter press is a tap, not a hold
TAIL_S = 0.12  # people let go a moment before the last word ends
PRE_S = 0.4  # sound from just before the key, if the microphone was on
FILLERS = re.compile(r"(?i)(?:^|(?<=[\s,.]))(?:u+m+|u+h+|e+r+m+|hm+|mhm)[,.]?(?=\s|$)\s*")

TERMINAL = re.compile(r"(?i)konsole|yakuake|terminal|kitty|alacritty|wezterm|ghostty|xterm|foot|tilix|terminator|cmd\.exe|powershell|conhost|cascadia")

WRITER = """You write text that goes straight into the user's text field.
Reply with that text only: no quotes, no title, no note before or after it, no Markdown.
Keep the language of the selected text, or else the language that the user speaks.
If text is selected, change it as the user says and reply with the complete new version.
If nothing is selected, write what the user asks for. The picture shows the screen, for context.
Never add facts that the user did not give."""


def tidy(text: str) -> str:
    """Speech recognition output -> text for the field."""
    text = FILLERS.sub("", text.strip())
    text = re.sub(r"\s+([,.!?;:])", r"\1", re.sub(r"[ \t]+", " ", text)).strip()
    return text[:1].upper() + text[1:] if text else ""


class QuickWrite:
    def __init__(self, session, stt, cfg) -> None:
        """stt: async function that returns the speech recognition, loaded."""
        self.s, self.stt, self.cfg = session, stt, cfg
        self.keys = {k: v for k, v in ((cfg.quick_write_key, "write"), (cfg.quick_ask_key, "ask")) if k}
        self.held: tuple[str, float] | None = None  # (key, since)
        self.spoiled = False
        self.pcm = bytearray()
        self.rate = 16000
        self.recent: deque = deque(maxlen=12)  # (time, pcm) from the microphone that listens anyway
        self.tapping = False  # that microphone is on: no second one
        self.rec: asyncio.Task | None = None
        self.jobs: set[asyncio.Task] = set()
        self.talk = None  # a Claude conversation that is ready
        self.warming: asyncio.Task | None = None

    # -------------------------------------------------------------- keys
    def key(self, name: str, down: bool) -> None:
        """From the keyboard watch, on the event loop."""
        if name == "ignore":
            return
        if self.held is None:
            if down and name in self.keys:
                self.held, self.spoiled = (name, time.monotonic()), False
                self._start()
            return
        if name != self.held[0]:
            self.spoiled = self.spoiled or down  # a shortcut such as Right Ctrl+C
            return
        if down:
            return  # the key repeats
        key, since = self.held
        self.held = None
        took = time.monotonic() - since
        job = asyncio.ensure_future(self._finish(self.keys[key], took >= SHORTEST_S and not self.spoiled))
        self.jobs.add(job)
        job.add_done_callback(self._done)

    def _done(self, job: asyncio.Task) -> None:
        self.jobs.discard(job)
        if not job.cancelled() and job.exception() is not None:
            self.s.out(f"quick write failed: {str(job.exception())[:160]}")
            self._tell("")

    def heard(self, pcm: bytes, rate: int) -> bool:
        """Sound from the microphone that listens for requests. True: it is for quick write, not a request."""
        now = time.monotonic()
        self.recent.append((now, pcm))
        if self.held is None and self.rec is None:
            return False
        if self.tapping:
            self.rate = rate
            self.pcm += pcm
        return True

    def _start(self) -> None:
        self._tell("hearing")
        self.pcm = bytearray()
        self.tapping = bool(self.recent) and time.monotonic() - self.recent[-1][0] < 0.3
        if self.tapping:
            since = self.held[1] - PRE_S
            for t, pcm in self.recent:
                if t >= since:
                    self.pcm += pcm
            self.rec = asyncio.ensure_future(asyncio.sleep(3600))  # marks the time while the key is down
        else:
            self.rec = asyncio.ensure_future(self._record())
        asyncio.ensure_future(self.stt())  # the model loads while you talk
        if self.keys[self.held[0]] == "ask":
            self._warm()

    async def _record(self) -> None:
        from .audio import mic_chunks
        from .audio.speech import CHUNK_MS

        async for pcm, rate in mic_chunks(chunk_ms=CHUNK_MS):
            self.rate = rate
            self.pcm += pcm

    async def _stop(self) -> bytes:
        await asyncio.sleep(TAIL_S)
        if self.rec is not None:
            self.rec.cancel()
            await asyncio.gather(self.rec, return_exceptions=True)
            self.rec = None
        return bytes(self.pcm)

    # -------------------------------------------------------------- result
    async def _finish(self, kind: str, wanted: bool) -> None:
        pcm = await self._stop()
        if not wanted or len(pcm) < self.rate * 2 * 0.25:
            self._tell("")
            return
        began = time.monotonic()
        text = await (await self.stt()).transcribe(pcm, self.rate)
        from .sky import invented

        text = tidy(text)
        if not re.search(r"\w", text) or invented(text, len(pcm) / 2 / self.rate):
            self._tell("")
            self.s.out("quick write: no words heard")
            return
        heard = time.monotonic() - began
        if TERMINAL.search(" ".join(await asyncio.to_thread(kwin.active_window))):
            await asyncio.to_thread(copy, text)  # Ctrl+C stops a program there, Ctrl+V does not paste
            self.s.out('say: "Quick write does not type into a terminal. The text is on the clipboard."')
            self._tell("")
            return
        if kind == "write":
            await self._put(text + " ")
            self.s.out(f'quick write: "{text}" ({heard * 1000:.0f} ms to text)')
        else:
            await self._ask(text, began)
        self._tell("")

    async def _ask(self, said: str, began: float) -> None:
        selected = await asyncio.to_thread(self._selection)
        self._tell("words", f"Claude: {said}")
        talk = await self._conversation()
        frame = None if selected else self.s.ring.newest()
        question = f"The user says: {said}\n" + (f"Selected text:\n{selected}" if selected else "Nothing is selected.")
        answer = ""
        async for part in talk.say(question, [frame] if frame is not None else []):
            answer += part
        answer = answer.strip().strip("`").strip()
        if not answer:
            raise RuntimeError("Claude gave no text")
        await self._put(answer)
        self.s.out(f'quick write: Claude wrote {len(answer.split())} words in {time.monotonic() - began:.1f} s for "{said}"')
        self.talk = None
        self._warm()

    def _warm(self) -> None:
        if self.talk is None and (self.warming is None or self.warming.done()):
            self.warming = asyncio.ensure_future(self._open())
            self.warming.add_done_callback(lambda t: t.cancelled() or t.exception())

    async def _open(self) -> None:
        from .providers import get_provider

        self.talk = await get_provider(self.cfg.quick_model, self.cfg).converse(WRITER)

    async def _conversation(self):
        if self.talk is None or not getattr(self.talk, "alive", True):
            self.talk = None
            self._warm()
            await self.warming
        return self.talk

    # -------------------------------------------------------------- screen
    async def _put(self, text: str) -> None:
        """Paste into the field that has the keyboard. Without a field: only the clipboard."""
        if not self.s.live or self.s.backend is None:
            self.s.out(f"quick write (dry run): {text!r}")
            return
        field = await self.s.in_text_field()
        if not field and not IS_WINDOWS:  # no text field: keys could be shortcuts in that window
            await asyncio.to_thread(copy, text)
            self.s.out('say: "No text field has the keyboard. The text is on the clipboard: press Ctrl+V."')
            return
        await asyncio.to_thread(self.s.backend.paste_text, text)

    def _selection(self) -> str:
        """The selected text: Ctrl+C, then the old clipboard comes back."""
        if not self.s.live or self.s.backend is None:
            return ""
        return self.s.backend.selected_text()

    def _tell(self, what: str, text: str = "") -> None:
        from .sky import tell

        tell(what or "nothing", text)


def copy(text: str) -> None:
    if IS_WINDOWS:
        from .windows.clipboard import _Open, _write

        with _Open():
            _write([(13, (text + "\0").encode("utf-16-le"))])
        return
    subprocess.run(["wl-copy"], input=text.encode(), timeout=2)
