"""Which button did you mean by "go back to small boot racing"? Names on the screen against words that a microphone heard.

It answers only if one name fits well and no other name comes near. Else Claude looks.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from .safety.plain import DELICATE

SURE, AHEAD, START = 0.78, 0.12, 2  # a good fit; so much better than the next name; the first word stands at the beginning of the name
GO = re.compile(r"(?:(?:go|switch|jump|change|get|take me|bring me|move)(?: (?:back|over))? (?:to|into)|open|show(?: me)?|bring up|pull up)\s+(?P<what>.+)", re.I)
VAGUE = re.compile(r"\b(?:(?-i:it)|this|that|these|those|them|here|there|first|second|third|last|next|previous|other|another|one|ones|new|left|right|top|bottom|"
                   r"above|below|every|all|everything|something|anything|sleep|work|bed|page \d+)\b", re.I)
DOES = re.compile(r"(?:start|run|join|merge|call|reply|answer|play|record|close|stop|end|save|create|add|make|turn|enable|connect|copy|paste|cut|edit|rename|move|"
                  r"load|import|export|print|attach|upload|download|like|follow|invite|mark|set|change|switch|use|try|apply|submit|retry|undo|redo|new)\b", re.I)
EXTRA = {"the", "a", "an", "my", "to", "chat", "chats", "thread", "conversation", "tab", "page", "section", "project", "button", "please"}


def tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.lower().replace("'s", "").replace("’s", ""))


def _sound(word: str) -> str:
    for a, b in (("ough", "o"), ("augh", "a"), ("gh", ""), ("ph", "f"), ("ck", "k"), ("c", "k"), ("q", "k"), ("z", "s"), ("y", "i")):
        word = word.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", word)


def like(said: str, name: str) -> float:
    if said == name:
        return 1.0
    if len(said) >= 3 and name.startswith(said):
        return 0.9
    if min(len(said), len(name)) < 3:
        return 0.0
    return min(0.95, max(SequenceMatcher(None, said, name).ratio(), SequenceMatcher(None, _sound(said), _sound(name)).ratio()))


def fit(said: list[str], name: list[str]) -> float:
    """0 to 1: the words in their order, from the beginning of the name."""
    at, total, first = 0, 0.0, None
    for word in said:
        best, where = 0.0, None
        for i in range(at, len(name)):
            if (s := like(word, name[i])) > best + 0.05:
                best, where = s, i
        if where is not None and best >= 0.5:
            total, at = total + best, where + 1
            first = where if first is None else first
    if first is None or first >= START:
        return 0.0
    return total / len(said)


def is_place(name: str, said: str) -> bool:
    """The name of a chat, page or file (at least two words of its own), and you said them. No name that sounds like an action."""
    from .instant import LOOK_FIRST, harmless

    head = [w for w in tokens(name.split(",")[0]) if len(w) > 2 and w not in EXTRA]
    if len(head) < 2 or DOES.match(name) or not harmless([name]) or LOOK_FIRST.search(name) or DELICATE.search(name):
        return False
    words = tokens(said)
    return sum(any(like(w, h) >= 0.85 for w in words) for h in head[:4]) >= 2


def nearest(what: str, names: list[str]) -> str | None:
    """The one name that these words mean, or None."""
    if VAGUE.search(what) or not 1 <= len(what.split()) <= 9:
        return None
    all_ = tokens(what)
    said = [w for w in all_ if w not in EXTRA] or all_
    if len("".join(said)) < 3:
        return None
    found: dict[tuple, tuple[float, str]] = {}
    for name in names:
        head = [w for w in tokens(name.split(",")[0]) if w not in {"the", "a", "an"}][:14]  # "Racing game, Working, No project"
        if not head:
            continue
        score = 2.0 if head == said else fit(said, head)
        if score > found.get(tuple(head), (0.0, ""))[0]:
            found[tuple(head)] = score, name
    ranked = sorted(found.values(), key=lambda x: -x[0])
    if not ranked:
        return None
    best = ranked[0][0]
    second = ranked[1][0] if len(ranked) > 1 else 0.0
    need = 0.9 if len(said) == 1 else SURE
    return ranked[0][1] if best >= need and best - second >= AHEAD else None
