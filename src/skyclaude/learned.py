"""What worked before: a finished request becomes steps that run without a model.

Only steps that do not depend on pixels are kept (open, window, tap, type,
press). Numbers are filled in again: "calculate 77 times 29" also helps with
"calculate 12 times 34". Words that were typed are filled in, too: after
"search for cats in Spotify" it knows "look for the Beatles in Spotify". Claude looks at the result each time; if it has to
repair something, the steps are forgotten.
"""
from __future__ import annotations

import json
import os
import re
import time
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote_plus, unquote_plus

from .commands import Command, parse_line
from .instant import spoken

KEEP = {"system", "open", "settle", "window", "tap", "set", "type", "press"}
IGNORE = {"say", "done", "note"}
MAX_STEPS, MAX_ENTRIES = 12, 300
NUMBER = re.compile(r"\d+(?:\.\d+)?")
PRIVATE = re.compile(r"pass\s?word|pass\s?phrase|\bpin\b|\bcode\b|token|secret|\bkey\b|login|log in|sign in|card|iban|ssn|@", re.I)
# The meaning of these changes with the moment. Claude has to look.
MOMENT = re.compile(r"\b(?:it|this|that|these|those|them|again|same|other|another|here|there|more|less|undo|continue|next|previous|"
                    r"whenever|when|every|until|watch|wait|latest|newest|current|today|tomorrow|now|random)\b", re.I)


SLOT = "\x01"  # the place of the words that change
QUERY = re.compile(r"(?<==)[^&#\"]+")
FILL = {"the", "a", "an", "my", "me", "up", "please", "some"}
SAME = [{"open", "launch", "start", "show", "run"}, {"search", "look", "find"}, {"write", "type"}, {"app", "program"}]
WEAK = FILL | {"for", "in", "on", "with", "to", "of", "and", "then", "into", "at", "from", "it", "that", "new"}
BETWEEN = r"(?:[\s,]+(?:" + "|".join(sorted(FILL)) + r")\b)*"


@lru_cache(MAX_ENTRIES * 2)
def pattern(key: str) -> re.Pattern:
    """The same request in slightly other words: "launch" for "open", with or without "the"."""
    out = []
    for word in re.findall(rf"{SLOT}|[^\s,{SLOT}]+", key):
        if word == SLOT:
            out.append(r"(?P<slot>\S.*?)")
        elif word not in FILL:
            same = next((g for g in SAME if word in g), {word})
            out.append("(?:" + "|".join(re.escape(w) for w in sorted(same)) + ")")
    return re.compile(rf"(?:(?:{'|'.join(sorted(FILL))}|can you|could you)\s+)*" + (BETWEEN + r"[\s,]+").join(out) + BETWEEN, re.I)


def slot_of(request: str, raws: list[str]) -> str | None:
    """The words of the request that were typed or searched, if they can change next time."""
    found = set()
    for raw in raws:
        texts = []
        if raw.startswith("type"):
            cmd = parse_line(raw)
            texts = [cmd.args["text"].strip()] if isinstance(cmd, Command) else []
        elif raw.startswith('open "http'):
            texts = [unquote_plus(v) for v in QUERY.findall(raw)]
        for t in texts:
            if len(t) > 2 and not re.search(r'["\\\n\d]', t) and len(re.findall(rf"(?<!\w){re.escape(t)}(?!\w)", request, re.I)) == 1:
                found.add(t.lower())
    if len(found) != 1:
        return None
    text = found.pop()
    frame = set(re.findall(r"[a-z]{3,}", request.lower().replace(text, " "))) - WEAK
    return text if len(frame) >= 2 else None  # "write X" alone says too little


def shape(request: str) -> tuple[str, list[str]]:
    """("calculate # times #", ["77", "29"])"""
    s = re.sub(r"\s+", " ", spoken(request).lower()).strip(" .!?,")
    s = re.sub(r"^(?:(?:please|can you|could you|would you|just|now|so|well|okay|ok)\b[,\s]*)+", "", s)
    s = re.sub(r"(?:[,\s]*\b(?:please|for me|real quick|right now)\b)+$", "", s).strip(" .!?,")
    return NUMBER.sub("#", s), NUMBER.findall(s)


class Memory:
    def __init__(self, path: Path):
        self.path = path
        try:
            self.items: dict[str, dict] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.items = {}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        part = self.path.with_suffix(".part")
        with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as fh:
            json.dump(self.items, fh, ensure_ascii=False, indent=1)
        part.replace(self.path)

    def learn(self, request: str, steps: list[tuple[str, str]]) -> bool:
        """steps: (command as written, app that had the keyboard)."""
        if not 1 <= len(steps) <= MAX_STEPS or len(request) > 300 or PRIVATE.search(request) or MOMENT.search(request):
            return False
        for raw, _app in steps:
            cmd = parse_line(raw)
            if not isinstance(cmd, Command) or cmd.verb not in KEEP or (cmd.verb == "type" and PRIVATE.search(cmd.args["text"])):
                return False
        said = set(re.findall(r"[a-z]{3,}", request.lower()))
        new = {w for raw, _ in steps if raw.startswith("type") for w in re.findall(r"[a-z]{3,}", raw[4:].lower())} - said
        if len(new) > 3:
            return False  # a poem or a letter: the next one must not be the same
        if all(raw.split()[0] == "settle" for raw, _ in steps):
            return False
        key, numbers = shape(request)
        typed = [n for raw, _ in steps if raw.startswith("type") for n in NUMBER.findall(raw)]
        fixed = [n for raw, _ in steps if not raw.startswith(("type", "settle")) for n in NUMBER.findall(raw)]
        lines = [[raw, app] for raw, app in steps]
        if numbers and not fixed and sorted(typed) == sorted(numbers) and len(set(numbers)) == len(numbers):
            for line in lines:  # each number of the request is used exactly once: make a form
                if line[0].startswith("type"):
                    line[0] = NUMBER.sub(lambda m: f"\x00{numbers.index(m.group())}\x00", line[0])
        elif numbers:
            key = request.lower().strip(" .!?,")  # only for exactly these numbers
        text = slot_of(key, [raw for raw, _ in lines]) if not numbers else None
        if text:
            for line in lines:
                if line[0].startswith("open"):
                    line[0] = QUERY.sub(lambda m: SLOT if unquote_plus(m.group()).lower() == text else m.group(), line[0])
                elif line[0].startswith(("type", "tap")):
                    line[0] = re.sub(rf"(?<!\w){re.escape(text)}(?!\w)", SLOT, line[0], flags=re.I)
            key = re.sub(rf"(?<!\w){re.escape(text)}(?!\w)", SLOT, key)
        self.items.pop(key, None)
        self.items[key] = {"steps": lines, "used": 0, "t": round(time.time())}
        while len(self.items) > MAX_ENTRIES:
            self.items.pop(next(iter(self.items)))
        self.save()
        return True

    def recall(self, request: str) -> tuple[str, list[tuple[Command, str]]] | None:
        """(key, [(command, app that must have the keyboard)])"""
        cleaned = spoken(request)
        exact = cleaned.lower().strip(" .!?,")
        key, numbers = shape(cleaned)
        key = exact if exact in self.items else key
        item, words = self.items.get(key), ""
        if item is None and not numbers:
            found = self._like(cleaned)
            if found is None:
                return None
            key, words = found
            item = self.items[key]
        if item is None:
            return None
        out = []
        try:
            for raw, app in item["steps"]:
                raw = re.sub("\x00(\\d+)\x00", lambda m: numbers[int(m.group(1))], raw)
                cmd = parse_line(raw.replace(SLOT, quote_plus(words) if raw.startswith("open") else words))
                if not isinstance(cmd, Command) or cmd.verb not in KEEP:
                    return None
                out.append((cmd, app))
        except (IndexError, KeyError, TypeError, ValueError):
            return None
        return key, out

    def _like(self, request: str) -> tuple[str, str] | None:
        """(key, words for its free place) of the one remembered request that fits."""
        said = re.sub(r"\s+", " ", request).strip(" .!?,")
        hits = []
        for key in self.items:
            m = pattern(key).fullmatch(said) if "#" not in key else None
            if m is None:
                continue
            words = (m.groupdict().get("slot") or "").strip()
            if SLOT in key and (not 1 <= len(words.split()) <= 8 or re.search(r'["\\,;]|\b(?:and|then|but|or)\b', words, re.I)
                                or PRIVATE.search(words) or MOMENT.search(words)):
                continue
            hits.append((key, words))
        hits.sort(key=lambda h: len(h[0]), reverse=True)  # the one with the most fixed words
        if len(hits) > 1 and len(hits[0][0]) == len(hits[1][0]):
            return None
        return hits[0] if hits else None

    def forget(self, key: str | None = None) -> None:
        if key is None:
            self.items = {}
        else:
            self.items.pop(key, None)
        self.save()
