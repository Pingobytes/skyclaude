"""Safety answers that are still true: the same button in the same window.

The second model said OK to this button before, and the window has the same
title and the same buttons as then. So the answer is known without a wait.
A button that can pay, send, delete, accept or share is never kept: see GRAVE
and DELICATE. The file has only fingerprints, no names.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

from .plain import DELICATE, GRAVE, NEGATED, SYSTEM_WINDOWS

DAYS = 30
MOST = 2000
# Pay, buy, order, send, delete, sign in other languages. A name with other letters than English is never kept at all.
ABROAD = re.compile(r"(?:be)?zahl|kauf|bestell|send|buchen|entfern|losch|loesch|best[aä]tig|zustimm|unterschr|"
                    r"compr|pag[ao]|borr|elimin|envi|acept|achet|paye|suppr|valid|accett|acquist|cancell|invia|koop|betaal|verwijder|kup|wy[sś]lij|usu", re.I)


def fingerprint(items, place: str, names: list[str], what: str, request: str) -> str | None:
    """None: this question must be asked each time."""
    hits = []
    for n in names:
        same = [i for i in items if i.name == n]
        if len(same) != 1 or not n.strip() or not n.isascii() or GRAVE.search(n) or DELICATE.search(n) or ABROAD.search(n):
            return None
        hits.append((same[0].role, n))
    if not hits or SYSTEM_WINDOWS.search(place) or NEGATED.search(request):
        return None
    page = sorted({(i.role, i.name) for i in items if i.name})
    return hashlib.sha256(json.dumps([place, what, hits, page]).encode()).hexdigest()


class Known:
    def __init__(self, path: Path | None = None):
        self.path, self.days = path, {}
        try:
            if path is not None:
                self.days = {str(k): int(v) for k, v in json.loads(path.read_text(encoding="utf-8")).items()}
        except (OSError, ValueError, AttributeError, TypeError):
            self.days = {}

    @staticmethod
    def today() -> int:
        return int(time.time() // 86400)

    def has(self, key: str | None) -> bool:
        return key is not None and 0 <= self.today() - self.days.get(key, -DAYS) < DAYS

    def add(self, key: str | None) -> None:
        if key is None or self.days.get(key) == self.today():
            return
        self.days.pop(key, None)
        self.days[key] = self.today()
        while len(self.days) > MOST:
            self.days.pop(next(iter(self.days)))
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            part = self.path.with_suffix(".part")
            with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as fh:
                json.dump(self.days, fh)
            part.replace(self.path)
        except OSError:
            pass  # it is asked again next time
