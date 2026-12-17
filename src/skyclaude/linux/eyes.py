"""This side of the local eyes (eyes_worker.py): standing rules and "click the word"."""
from __future__ import annotations

import asyncio
import itertools
import json
import re
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..commands import DISMISS

WORKER = Path(__file__).with_name("eyes_worker.py")

# Every usual way to say "no, thanks" to a pop-up, as the whole text of a button. Nothing that deletes, pays or loses work.
_NOW = r"(?:(?:for )?now|right now|today|yet|this time|at this time|at the moment|for me|interested|necessary|needed)"
_LATER = r"(?:later|tomorrow|next (?:time|week|month|start|restart)|another (?:time|day)|some other time|in (?:an?|\d+) (?:minutes?|hours?|days?|weeks?|months?))"
_THIS = r"(?: (?:it|this|them|all|for now|now|once|(?:this |the )?(?:tip|tips|tour|intro|ad|ads|setup|step|tutorial|update|version|offer|survey|message|banner|reminder|introduction)))?"
# "Don't send" is a button, "Don't miss our updates" is a sentence.
_DO = (r"(?:allow|show|ask|remind|enable|disable|update|upgrade|install|send|share|sync|join|subscribe|sign|log|track|use|turn|want|import|switch|translate|notify|"
       r"add|open|start|restart|connect|link|accept|agree|change|set|report|participate|do|display|activate|download|copy|move|apply|for)")
SAY_NO = (
    rf"(?!.*\b(?:sav(?:e|ing)|delet\w+|remov\w+|buy|pay|trash|discard)\b)(?:"
    rf"no|nope|no, .+|no,? (?:thanks?|thank you|not|never|maybe|i|keep|leave|continue|don'?t)\b.*|not {_NOW}\b.*|not really|(?:maybe |perhaps )?{_LATER}|"
    rf"(?:remind|ask|tell|show|notify) me .*{_LATER}|(?:update|install|restart|upgrade|do (?:it|this)|decide|sign in|log in|set up|rate|review|back up|try)(?: \w+)? {_LATER}|"
    rf"i'?ll .*{_LATER}|(?:skip|dismiss|ignore|postpone|snooze|hide|decline|reject|refuse|deny|block|never mind|nevermind|opt out|delay){_THIS}|(?:reject|decline|refuse|deny|dismiss) .{{1,30}}|"
    rf"(?:don'?t|do not|never) {_DO}\b.{{0,40}}|never(?: (?:again|mind))?|i (?:don'?t|do not|prefer|already|am not|'?m not)\b.{{1,40}}|i'?m (?:not|good|fine|ok)\b.{{0,30}}|"
    rf"(?:continue|proceed|go on|use|browse) (?:without|with free|as guest|with ads|offline|in (?:the )?browser)\b.{{0,30}}|"
    rf"stay (?:on|signed out|logged out|offline|with|free)\b.{{0,30}}|keep (?:using|current|reading|working|browsing|the|my|it|things|free|\w+ (?:off|as))\b.{{0,30}}|"
    rf"leave (?:it )?(?:off|as (?:it )?is|this page)|(?:only |use |accept )?(?:only )?(?:strictly )?(?:necessary|essential|required)(?: cookies)?(?: only)?|"
    rf"(?:end|exit|stop|leave|quit) (?:the )?(?:tour|tutorial|setup|intro|survey|guide))")
SAY_NO_SOFT = r"(?:close|cancel|exit|got it|thanks,? got it|ok,? got it|understood|back|go back|close (?:this|it|window|message|dialog|tip|ad|banner))"  # only in a part of the screen that is new


def pattern(text: str) -> dict:
    """A rule for more than one text."""
    if text == DISMISS:
        return {"match": SAY_NO, "soft": SAY_NO_SOFT}
    if "|" in text:
        return {"match": "|".join(re.escape(t.strip()) for t in text.split("|") if t.strip())}
    return {}


def says(name: str, text: str) -> bool:
    """Does a button with this name fit a rule for this text?"""
    name = " ".join(name.replace("’", "'").replace("&", "").split()).strip(" .…!")
    if many := pattern(text):
        return bool(re.fullmatch(f"{many['match']}|{many.get('soft', many['match'])}", name, re.I))
    return " ".join(text.split()).lower().strip(" .…!") in name.lower()


@dataclass
class Rule:
    """When `text` appears (and `near` is next to it), call fire(x, y, w, h, t, tries).
    tries > 0: the text is still there some time after the last call."""

    text: str
    near: str
    label: bool  # a button, not a word in a sentence
    fire: Callable[[float, float, float, float, float, int], None]
    id: int = 0
    count: int = 0
    raw: str = ""
    read: str = ""  # for a rule with many texts: the one that was there
    once: bool = False  # your own "tell me when ...": it stays until it fired, also if a task ends


@dataclass
class Eyes:
    proc: subprocess.Popen | None = None
    size: tuple[int, int] = (0, 0)
    rules: dict[int, Rule] = field(default_factory=dict)
    error: str = ""
    on_news: Callable[[dict], None] | None = None  # something new is on the screen (react.py)
    on_stop: Callable[[str], None] | None = None  # it died while rules were armed

    def __post_init__(self) -> None:
        self._ids, self._asked, self._lock = itertools.count(1), {}, threading.Lock()
        self._ready = threading.Event()

    def start(self, timeout: float = 10.0) -> "Eyes":
        self.proc = subprocess.Popen([sys.executable, "-I", str(WORKER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL)
        threading.Thread(target=self._read, name="skyclaude-eyes", daemon=True).start()
        if not self._ready.wait(timeout) or self.proc.poll() is not None:
            self.stop()
            raise RuntimeError("the local text reader did not start (run: skyclaude doctor)")
        return self

    def stop(self) -> None:
        self.on_stop = None
        if self.proc is not None:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            try:
                self.proc.wait(1)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()

    def send(self, **msg) -> None:
        with self._lock:
            try:
                self.proc.stdin.write(json.dumps(msg).encode() + b"\n")
                self.proc.stdin.flush()
            except (OSError, ValueError):
                self.error = "the local text reader stopped"

    # called by LiveVideo
    def stream(self, info: dict) -> None:
        self.size = (info["w"], info["h"])
        self.send(stream=info)

    def picture(self, g: list) -> None:
        self.send(g=g)

    def _read(self) -> None:
        for line in self.proc.stdout:
            msg = json.loads(line)
            if "hit" in msg:
                n, *at = msg["hit"]
                rule = self.rules.get(n)
                if rule is not None:
                    rule.read = msg.get("text", "")
                    rule.fire(*at)
            elif "news" in msg:
                if self.on_news is not None:
                    self.on_news(msg["news"])
            elif "found" in msg:
                asked = self._asked.pop(msg["found"], None)
                if asked is not None:
                    loop, future = asked
                    loop.call_soon_threadsafe(lambda f=future, b=msg["boxes"], t=msg["t"]: f.done() or f.set_result((b, t)))
            elif "ready" in msg:
                self._ready.set()
        self.error = "the local text reader stopped"
        self._ready.set()
        if self.rules and self.on_stop is not None:
            self.on_stop(self.error)

    def arm(self, rule: Rule) -> Rule:
        if self.error:
            raise RuntimeError(self.error)
        rule.id = next(self._ids)
        self.rules[rule.id] = rule
        self._tell()
        return rule

    def disarm(self, *rules: Rule) -> None:
        for r in rules or list(self.rules.values()):
            self.rules.pop(r.id, None)
        self._tell()

    def _tell(self) -> None:
        self.send(rules=[{"id": r.id, "text": r.text, "with": r.near, "label": r.label, **pattern(r.text)} for r in self.rules.values()])

    def tell_news(self, to: Callable[[dict], None] | None) -> None:
        """Call this with everything that appears from now on."""
        self.on_news = to
        self.send(news=to is not None)

    def again(self, rule: Rule) -> None:
        """Look for it once more, also if it did not change."""
        self.send(again=rule.id)

    def forget(self, rule: Rule) -> None:
        """The last hit was nothing: the next one at that place is new."""
        self.send(forget=rule.id)

    def warm(self) -> None:
        """Read the screen now: the next `find` has to read only what is new."""
        if not self.error:
            self.send(find=0, text="")

    async def find(self, text: str, timeout: float = 3.0) -> tuple[list[list[int]], float]:
        """(places of a button or label with this text, time of the picture)"""
        if self.error:
            raise RuntimeError(self.error)
        loop, n = asyncio.get_running_loop(), next(self._ids)
        future = loop.create_future()
        self._asked[n] = (loop, future)
        self.send(find=n, text=text)
        return await asyncio.wait_for(future, timeout)
