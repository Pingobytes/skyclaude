"""What worked before: a finished request becomes steps that run without a model.

Only steps that do not depend on pixels are kept (open, window, tap, type,
press). Numbers are filled in again: "calculate 77 times 29" also helps with
"calculate 12 times 34". Claude looks at the result each time; if it has to
repair something, the steps are forgotten.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from .commands import Command, parse_line

KEEP = {"open", "settle", "window", "tap", "type", "press"}
IGNORE = {"say", "done", "note"}
MAX_STEPS, MAX_ENTRIES = 12, 300
NUMBER = re.compile(r"\d+(?:\.\d+)?")
PRIVATE = re.compile(r"pass\s?word|pass\s?phrase|\bpin\b|\bcode\b|token|secret|\bkey\b|login|log in|sign in|card|iban|ssn|@", re.I)
# The meaning of these changes with the moment. Claude has to look.
MOMENT = re.compile(r"\b(?:it|this|that|these|those|them|again|same|other|another|here|there|more|less|undo|continue|next|previous|"
                    r"whenever|when|every|until|watch|wait|latest|newest|current|today|tomorrow|now|random)\b", re.I)


def shape(request: str) -> tuple[str, list[str]]:
    """("calculate # times #", ["77", "29"])"""
    s = re.sub(r"\s+", " ", request.lower()).strip(" .!?,")
    s = re.sub(r"^(?:please|can you|could you)\s+|\s*,?\s*please$", "", s)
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
        self.items.pop(key, None)
        self.items[key] = {"steps": lines, "used": 0, "t": round(time.time())}
        while len(self.items) > MAX_ENTRIES:
            self.items.pop(next(iter(self.items)))
        self.save()
        return True

    def recall(self, request: str) -> tuple[str, list[tuple[Command, str]]] | None:
        """(key, [(command, app that must have the keyboard)])"""
        exact = request.lower().strip(" .!?,")
        key, numbers = shape(request)
        key = exact if exact in self.items else key
        item = self.items.get(key)
        if item is None:
            return None
        out = []
        try:
            for raw, app in item["steps"]:
                cmd = parse_line(re.sub("\x00(\\d+)\x00", lambda m: numbers[int(m.group(1))], raw))
                if not isinstance(cmd, Command) or cmd.verb not in KEEP:
                    return None
                out.append((cmd, app))
        except (IndexError, KeyError, TypeError, ValueError):
            return None
        return key, out

    def forget(self, key: str | None = None) -> None:
        if key is None:
            self.items = {}
        else:
            self.items.pop(key, None)
        self.save()
