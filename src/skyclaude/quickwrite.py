"""Quick write: hold a key alone, talk, let go.

- Right Ctrl: your words go into the text field that has the keyboard. Speech
  recognition runs on this computer, and nothing goes to Claude. It works while
  you still hold the key: when you stop talking, the words are recognized and
  wait on the clipboard, so letting go only presses Ctrl+V (a few ms).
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
TAIL_S = 0.12  # people let go a moment before the last word ends ...
QUIET_S = 0.2  # ... unless they were quiet for this long: then nothing is missing, and the words are recognized at once
LOUDER_DB = 10  # speech is this much louder than the quietest sound (the microphone hums) ...
SOFT_DB = 4  # ... and a quiet last word ("to thirty percent") at least this much: then the early text is checked
FIX_MOST = 40  # characters that a correction may take back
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
        self.floor = 0.0  # loudness of the quietest sound
        self.voiced = 0  # chunks with speech in this hold
        self.last_voice = 0.0
        self.last_sound = 0.0  # also quiet words
        self.guess_at = 0.0
        self.guess: tuple[int, asyncio.Task] | None = None  # (voiced chunks then, recognition) while you are quiet
        self.staged = ""  # this text waits on the clipboard
        self.where: asyncio.Task | None = None  # (window, text field) when the key went down
        self.primary: asyncio.Task | None = None  # the selected text when Right Alt went down (Linux)
        self.early: tuple | None = None  # ((words, selection), Claude's answer) begun while you hold the key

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
            self._add(pcm)
        return True

    def _add(self, pcm: bytes) -> None:
        from .audio.vad import rms_dbfs

        level = rms_dbfs(pcm)
        self.floor = min(level, self.floor + 0.05) if self.pcm else level
        self.pcm += pcm
        if level > self.floor + SOFT_DB:
            self.last_sound = time.monotonic()
        if level > self.floor + LOUDER_DB:
            self.voiced += 1
            self.last_voice = time.monotonic()
        elif self.held and self.voiced and time.monotonic() - self.last_voice >= QUIET_S \
                and (self.guess is None or self.guess[0] != self.voiced):
            self._guess()

    def _guess(self) -> None:
        """You stopped talking but still hold the key: recognize the words now."""
        pcm, rate, kind = bytes(self.pcm), self.rate, self.keys[self.held[0]]

        async def go() -> str:
            text = tidy(await (await self.stt()).transcribe(pcm, rate))
            if text and self.guess and self.guess[1] is asyncio.current_task():
                if kind == "write":
                    await self._stage(text + " ")
                else:
                    self._begin(text)
            return text

        self.guess_at = time.monotonic()
        self.guess = (self.voiced, asyncio.ensure_future(go()))
        self.guess[1].add_done_callback(lambda t: t.cancelled() or t.exception())

    def _start(self) -> None:
        self._tell("hearing")
        self.pcm = bytearray()
        self.voiced, self.guess, self.last_voice, self.last_sound = 0, None, 0.0, 0.0
        self.where = asyncio.ensure_future(self._where())  # the window does not change while you hold the key
        self.where.add_done_callback(lambda t: t.cancelled() or t.exception())
        self.tapping = bool(self.recent) and time.monotonic() - self.recent[-1][0] < 0.3
        if self.tapping:
            since = self.held[1] - PRE_S
            for t, pcm in self.recent:
                if t >= since:
                    self._add(pcm)
            self.rec = asyncio.ensure_future(asyncio.sleep(3600))  # marks the time while the key is down
        else:
            self.rec = asyncio.ensure_future(self._record())
        asyncio.ensure_future(self.stt())  # the model loads while you talk
        if self.keys[self.held[0]] == "ask":
            self._warm()
            self.primary = asyncio.ensure_future(asyncio.to_thread(primary_selection)) if not IS_WINDOWS and self.s.live else None

    async def _record(self) -> None:
        from .audio import mic_chunks
        from .audio.speech import CHUNK_MS

        async for pcm, rate in mic_chunks(chunk_ms=CHUNK_MS):
            self.rate = rate
            self._add(pcm)

    async def _stop(self) -> bytes:
        if not self.voiced or time.monotonic() - self.last_voice < QUIET_S:
            await asyncio.sleep(TAIL_S)
        if self.rec is not None:
            self.rec.cancel()
            await asyncio.gather(self.rec, return_exceptions=True)
            self.rec = None
        return bytes(self.pcm)

    # -------------------------------------------------------------- result
    async def _finish(self, kind: str, wanted: bool) -> None:
        let_go = time.monotonic()
        pcm = await self._stop()
        guess, self.guess = self.guess, None
        if not wanted or len(pcm) < self.rate * 2 * 0.25 or not self.voiced:
            if self.early is not None:
                self.early[1].cancel()
                self.early = None
            await self._unstage()
            self._tell("")
            return
        early = guess is not None and guess[0] == self.voiced  # no new words since you stopped talking
        if not early and guess is not None:
            guess[1].cancel()
        text = await guess[1] if early else tidy(await (await self.stt()).transcribe(pcm, self.rate))
        from .sky import invented

        if not re.search(r"\w", text) or invented(text, len(pcm) / 2 / self.rate):
            await self._unstage()
            self._tell("")
            self.s.out("quick write: no words heard")
            return
        window, field = await self._where_now()
        if TERMINAL.search(window):
            await self._unstage()
            await asyncio.to_thread(copy, text)  # Ctrl+C stops a program there, Ctrl+V does not paste
            self.s.out('say: "Quick write does not type into a terminal. The text is on the clipboard."')
            self._tell("")
            return
        if kind == "write":
            await self._put(text + " ", field)
            how = "ready before you let go" if early else "recognized after you let go"
            self.s.out(f'quick write: "{text}" ({(time.monotonic() - let_go) * 1000:.0f} ms after you let go, {how})')
            if early and field and self.last_sound > self.guess_at:  # perhaps a quiet word came after the early text
                full = tidy(await (await self.stt()).transcribe(pcm, self.rate))
                await self._correct(text + " ", full + " ", time.monotonic())
        else:
            await self._ask(text, let_go, field)
        self._tell("")

    async def _ask(self, said: str, began: float, field: bool) -> None:
        selected = await asyncio.to_thread(self._selection)
        self._tell("words", f"Claude: {said}")
        early, self.early = self.early, None
        if early is not None and early[0] == (said, selected):
            answer, how = early[1], "begun before you let go"  # Claude began while you held the key
        else:
            if early is not None:
                early[1].cancel()
            answer, how = self._answer(said, selected), "begun after you let go"
        first, text = await self._write_while_it_comes(answer, field)
        self.s.out(f'quick write: Claude wrote {len(text.split())} words, first words {first - began:.2f} s and all '
                   f'{time.monotonic() - began:.2f} s after you let go ({how}), for "{said}"')

    def _answer(self, said: str, selected: str) -> "Answer":
        a = Answer()
        a.task = asyncio.ensure_future(self._claude(said, selected, a))
        a.task.add_done_callback(lambda t: t.cancelled() or t.exception())
        return a

    async def _write_while_it_comes(self, answer: "Answer", field: bool) -> tuple[float, str]:
        """Type Claude's words as they come. A new line, or your own key or click, ends the typing: the rest is pasted."""
        if not field or not self.s.live or self.s.backend is None:
            text = await answer.whole()
            await self._put(text, field)
            return time.monotonic(), text
        if getattr(self.s.backend, "_type", None) is None:
            text = await answer.whole()
            await self._put(text, field)
            return time.monotonic(), text
        monitor, typed, first, seen = getattr(self.s, "monitor", None), "", 0.0, 0
        started = time.monotonic()
        while True:
            text, done = await answer.next(seen)
            seen = len(text)
            text = text.lstrip()
            ready = text if done else text[:text.rfind(" ") + 1] if " " in text else ""
            ready = ready.rstrip() if done else ready
            if "\n" in ready or (monitor is not None and monitor.hands_off_for() < time.monotonic() - started):
                break  # a new line must not press Enter; or you type yourself now
            new = ready[len(typed):] if ready.startswith(typed) else None
            if new is None:
                break
            if new:
                await asyncio.to_thread(self.s.backend._type, new)
                first = first or time.monotonic()
                typed = ready
            if done:
                return first or time.monotonic(), typed
        rest = (await answer.whole())
        rest = rest[len(typed):] if rest.startswith(typed) else None
        if rest is None:  # cannot happen with one answer, but never type a wrong half
            return first or time.monotonic(), typed
        if rest:
            await asyncio.to_thread(self.s.backend.paste_text, rest)
        return first or time.monotonic(), typed + rest

    def _begin(self, said: str) -> None:
        """You stopped talking but still hold Right Alt: Claude begins with the text that is selected now."""
        selected = self.primary.result() if self.primary is not None and self.primary.done() and not self.primary.exception() else None
        if selected is None:
            return  # unknown without Ctrl+C, and Ctrl+C would be Ctrl+Alt+C now
        if self.early is not None:
            self.early[1].cancel()
        self.early = ((said, selected), self._answer(said, selected))

    async def _claude(self, said: str, selected: str, out: "Answer") -> str:
        talk = await self._conversation()
        self.talk = None  # one question for each conversation: a cancelled guess must not stay in it
        self._warm()
        frame = None if selected else self.s.ring.newest()
        question = f"The user says: {said}\n" + (f"Selected text:\n{selected}" if selected else "Nothing is selected.")
        try:
            async for part in talk.say(question, [frame] if frame is not None else []):
                out.add(part)
        finally:
            out.close()
        if not out.text.strip():
            raise RuntimeError("Claude gave no text")
        return out.text

    def _warm(self) -> None:
        if self.talk is None and (self.warming is None or self.warming.done()):
            self.warming = asyncio.ensure_future(self._open())
            self.warming.add_done_callback(lambda t: t.cancelled() or t.exception())

    async def _open(self) -> None:
        from .providers import get_provider

        self.talk = await get_provider(self.cfg.quick_model, self.cfg).converse(WRITER)

    async def _conversation(self):
        while self.talk is None or not getattr(self.talk, "alive", True):
            self.talk = None
            self._warm()
            await self.warming
        return self.talk

    # -------------------------------------------------------------- screen
    async def _where(self) -> tuple[str, str, bool]:
        """(window id, window name, has a text field) of the window with the keyboard."""
        if not self.s.live or self.s.backend is None:
            return "", "", True
        window = " ".join(await asyncio.to_thread(kwin.active_window))
        wid = await asyncio.to_thread(kwin.active_id) if hasattr(kwin, "active_id") else ""
        return wid, window, IS_WINDOWS or await self.s.in_text_field()

    async def _where_now(self) -> tuple[str, bool]:
        where = self.where
        known = await where if where is not None else None
        if known is not None and known[0] and hasattr(kwin, "active_id") and await asyncio.to_thread(kwin.active_id) != known[0]:
            known = None  # you clicked another window while you held the key
        if known is None:
            known = await self._where()
        return known[1], known[2]

    async def _stage(self, text: str) -> None:
        """Put the text on the clipboard while you still hold the key."""
        stage = getattr(self.s.backend, "stage_paste", None) if self.s.live else None
        if stage is None or self.held is None:
            return
        window, field = await self._where_now()
        if field and not TERMINAL.search(window) and self.held is not None:
            await asyncio.to_thread(stage, text)
            self.staged = text

    async def _correct(self, old: str, new: str, pasted: float) -> None:
        """The field has `old` at the cursor; make it `new` (a word that was too quiet for the early text)."""
        import os

        if not new.strip() or new == old or not self.s.live or self.s.backend is None:
            return
        same = len(os.path.commonprefix([old, new]))
        back = len(old) - same
        monitor = getattr(self.s, "monitor", None)
        if back > FIX_MOST or len(new) < len(old) or (monitor is not None and monitor.hands_off_for() < time.monotonic() - pasted + 0.3):
            return  # a different sentence, or you typed since then: Backspace could delete something else
        await asyncio.to_thread(self.s.backend.fix_tail, back, new[same:])
        self.s.out(f'quick write: added "{new[same:].strip()}"')

    async def _unstage(self) -> None:
        if self.staged:
            self.staged = ""
            await asyncio.to_thread(self.s.backend.unstage)

    async def _put(self, text: str, field: bool) -> None:
        """Paste into the field that has the keyboard. Without a field: only the clipboard."""
        if not self.s.live or self.s.backend is None:
            self.s.out(f"quick write (dry run): {text!r}")
            return
        if not field:  # no text field: keys could be shortcuts in that window
            await self._unstage()
            await asyncio.to_thread(copy, text)
            self.s.out('say: "No text field has the keyboard. The text is on the clipboard: press Ctrl+V."')
            return
        if self.staged == text:
            self.staged = ""
            await asyncio.to_thread(self.s.backend.paste_staged)
            return
        await self._unstage()
        await asyncio.to_thread(self.s.backend.paste_text, text)

    def _selection(self) -> str:
        """The selected text: Ctrl+C, then the old clipboard comes back."""
        if not self.s.live or self.s.backend is None:
            return ""
        return self.s.backend.selected_text()

    def _tell(self, what: str, text: str = "") -> None:
        from .sky import tell

        tell(what or "nothing", text)


class Answer:
    """Claude's text as it comes."""

    def __init__(self) -> None:
        self.text, self.done, self.task = "", False, None
        self.changed = asyncio.Event()

    def add(self, part: str) -> None:
        self.text += part.replace("`", "")
        self.changed.set()

    def close(self) -> None:
        self.done = True
        self.changed.set()

    def cancel(self) -> None:
        if self.task is not None:
            self.task.cancel()

    async def next(self, have: int) -> tuple[str, bool]:
        """Wait until the text is longer than `have` characters (or ends)."""
        while not self.done and len(self.text) <= have:
            self.changed.clear()
            await self.changed.wait()
        if self.done and self.task is not None and self.task.done() and not self.task.cancelled() and self.task.exception():
            raise self.task.exception()
        return self.text, self.done

    async def whole(self) -> str:
        while not self.done:
            self.changed.clear()
            await self.changed.wait()
        if self.task is not None and self.task.done() and not self.task.cancelled() and self.task.exception():
            raise self.task.exception()
        if not self.text.strip():
            raise RuntimeError("Claude gave no text")
        return self.text.strip()


def primary_selection() -> str | None:
    """The text that is selected now, without a key (Wayland). None if unknown."""
    try:
        out = subprocess.run(["wl-paste", "--primary", "--no-newline", "--type", "text/plain"], capture_output=True, timeout=0.5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.decode(errors="replace") if out.returncode == 0 else ""


def copy(text: str) -> None:
    if IS_WINDOWS:
        from .windows.clipboard import _Open, _write

        with _Open():
            _write([(13, (text + "\0").encode("utf-16-le"))])
        return
    subprocess.run(["wl-copy"], input=text.encode(), timeout=2)
