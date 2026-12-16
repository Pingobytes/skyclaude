"""Requests that need no model: parsed and run on this computer.

Only whole clauses with one clear meaning match. Everything else, and
anything that could send, delete or buy, goes to the planner.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .commands import WINDOW_WORDS, Command, parse_line
from .decide.local import RISKY
from .desktop import apps as _apps

SPLIT = re.compile(r"\s*(?:,\s*)?\b(?:and then|then|and)\b\s*|\s*[,;]\s+|(?<=[a-z0-9])\.\s+", re.I)
POLITE = re.compile(r"^(?:(?:oh|ah|hey|hi|um+|uh+|so|well|and|also|then|alright|all right|please|can you|could you|would you|just|now|okay|ok|i want you to|i need you to|i'd like you to|go ahead and)\b[,\s]*)+|[\s,]*\b(?:please|for me|real quick|quickly|now|again please)\b[.!?]*$|[.!?,\s]+$", re.I)
NEW = re.compile(r"^(?:(?:a|an|another|the)\s+)?(?:(?:brand )?new|another|fresh)\s+|\s+window$", re.I)
OPEN = re.compile(r"^(?:open|launch|start|run|go to|show|bring up|pull up|fire up)(?: up)?(?: me)?\s+(.+)$", re.I)
FIXED = {
    "scroll down": "scroll {cx} {cy} 0 600", "scroll up": "scroll {cx} {cy} 0 -600",
    "new tab": "press ctrl+t", "open a new tab": "press ctrl+t", "go back": "press alt+left",
    "go forward": "press alt+right", "next window": "press alt+tab", "switch window": "press alt+tab",
    "switch windows": "press alt+tab", "copy": "press ctrl+c", "copy that": "press ctrl+c", "undo": "press ctrl+z",
    "undo that": "press ctrl+z", "select all": "press ctrl+a", "press escape": "press escape", "page down": "press pagedown",
    "page up": "press pageup",
}


IT = r"(?:this|that|it|(?:the |this |that )?(?:current |active )?window)"
SIDE = r"(top|bottom|upper|lower)?[ -]?(left|right|top|bottom)"
WINDOW = [
    (re.compile(r"^(minimi[sz]e|maximi[sz]e|restore|fullscreen|full screen)\s+(.+)$", re.I), None),
    (re.compile(r"^make\s+(.+?)\s+(full ?screen|full ?width|maximi[sz]ed|bigger than everything)$", re.I), "maximize"),
    (re.compile(r"^(?:put|move|snap|make|bring|place|tile)\s+(.+?)\s+(?:on |to |into |in |at )?(?:the )?" + SIDE
                + r"(?: (?:half|side|corner|quarter))?(?: of (?:the|my) screen)?$", re.I), "tile"),
    (re.compile(r"^(?:put|move|bring|send)\s+(.+?)\s+(?:on |to |onto )(?:the |my )?(?:other|second|next) "
                r"(?:screen|display|monitor)$", re.I), "other-screen"),
    (re.compile(r"^(?:switch to|focus(?: on)?|bring up|go back to)\s+(.+)$", re.I), "focus"),
]
CLICK = [  # "press" alone can mean a key: then the word "button" must be there
    re.compile(r"^(?:click|tap)(?: on)?\s+(?:the\s+)?[\"']?(.+?)[\"']?(?:\s+(?:button|link|tab|label))?$", re.I),
    re.compile(r"^(?:press|hit|push)(?: on)?\s+(?:the\s+)?[\"']?(.+?)[\"']?\s+(?:button|link|tab)$", re.I),
]
VAGUE = re.compile(r"\b(?:it|this|that|these|those|them|here|there|first|second|third|last|next to|other|one|red|green|blue|big|small|"
                   r"left|right|top|bottom|icon|picture|image|field|box|twice|times|until|all|every|everything|anywhere|mouse)\b", re.I)
# These words can send, delete, buy or agree to something: Claude and the safety check must see the screen first.
WEIGHTY = re.compile(r"\b(?:ok|okay|yes|allow|accept|agree|approve|grant|continue|proceed|apply|install|update|upgrade|restart|reboot|shut|power|"
                     r"log ?out|sign|share|connect|disconnect|pair|unpair|reply|call|join|run|execute|discard|don'?t|clear|empty|trash|overwrite|replace|"
                     r"finish|donate|book|reserve|bid|subscribe|follow|like|block|report|disable|reset|close|quit|exit)\w*\b", re.I)
FIND = [
    re.compile(r"^(?:search|look)\s+up\s+(?P<q>.+?)(?:\s+(?:on|in|with)\s+(?P<site>google|youtube|wikipedia|github|amazon|reddit))?$", re.I),
    re.compile(r"^search\s+(?:the\s+)?(?:web|internet|online)\s+for\s+(?P<q>.+)$", re.I),
    re.compile(r"^(?:search|look)\s+(?:for\s+)?(?P<q>.+?)\s+(?:on|in|with)\s+(?P<site>[a-z ]+)$", re.I),
    re.compile(r"^search\s+(?P<site>google maps|google images|[a-z]+)\s+for\s+(?P<q>.+)$", re.I),
    re.compile(r"^(?P<site>google)\s+(?P<q>.+)$", re.I),
]


def harmless(labels: list[str]) -> bool:
    """None of these buttons sounds like it sends, buys, deletes or agrees."""
    return not any(WEIGHTY.search(t) or RISKY.search(t) for t in labels)


AppIndex, folder, search, website = _apps.AppIndex, _apps.folder, _apps.search, _apps.website


@dataclass
class Instant:
    clause: str
    command: Command


def clean(text: str) -> str:
    prev = None
    s = text.strip()
    while s != prev:
        prev, s = s, POLITE.sub("", s).strip()
    return s


class InstantLane:
    def __init__(self, apps: AppIndex | None = None):
        self.apps = apps or AppIndex()

    def match(self, clause: str, size: tuple[int, int] = (1280, 720)) -> Instant | None:
        s = clean(clause)
        line = FIXED.get(s.lower())
        if line:
            cmd = parse_line(line.format(cx=size[0] // 2, cy=size[1] // 2))
            return Instant(s, cmd) if isinstance(cmd, Command) else None
        hit = self.window(s) or self.find(s) or self.click(s)
        if hit is not None:
            return hit
        m = OPEN.match(s)
        if not m:
            return None
        what = m.group(1)
        app = self.apps.find(NEW.sub("", NEW.sub("", what)))
        if app is not None:
            args = {"app": app, "text": app.name}
            # "a browser" is one more window; "the browser" is the one that is open.
            if self.apps.is_browser(app) and re.match(r"(?:a|another|new|fresh|brand)\b|.*\bnew\b", what, re.I):
                args["new"] = True
            return Instant(s, Command("open", args, f'open "{app.name}"' + (" in a new window" if args.get("new") else "")))
        target = website(what) or folder(what)
        if target:
            return Instant(s, Command("open", {"target": target, "text": target}, f'open "{target}"'))
        return None

    def window(self, s: str) -> Instant | None:
        for pattern, action in WINDOW:
            m = pattern.match(s)
            if not m:
                continue
            what = m.group(1)
            if action is None:
                word, what = m.group(1).lower(), m.group(2)
                action = "fullscreen" if "full" in word else word.replace("ise", "ize")
            elif action == "tile":
                row = {"upper": "top", "lower": "bottom"}.get((m.group(2) or "").lower(), (m.group(2) or "").lower())
                action = f"{row}-{m.group(3).lower()}" if row else m.group(3).lower()
                if action not in WINDOW_WORDS:
                    return None
            app = ""
            if not re.fullmatch(IT, what, re.I):
                found = self.apps.find(what)
                if found is None:
                    return None
                app = found.name
            raw = f"window {action}" + (f' "{app}"' if app else "")
            return Instant(s, Command("window", {"action": action, "app": app}, raw))
        return None

    def click(self, s: str) -> Instant | None:
        """"click Later": the words are on the screen, so no model has to look."""
        for pattern in CLICK:
            m = pattern.match(s)
            if m:
                text = m.group(1).strip()
                if not 1 <= len(text.split()) <= 4 or VAGUE.search(text) or not harmless([text]) \
                        or not re.search(r"\w{2}", text) or re.search(r'["\n]', text):
                    return None
                return Instant(s, Command("tap", {"text": text}, f'tap "{text}"'))
        return None

    def find(self, s: str) -> Instant | None:
        for pattern in FIND:
            m = pattern.match(s)
            target = m and search(m.groupdict().get("site") or "google", m.group("q"))
            if target:
                return Instant(s, Command("open", {"target": target, "text": target, "search": True}, f'open "{target}"'))
        return None

    def split(self, text: str, size: tuple[int, int] = (1280, 720), partial: bool = False) -> tuple[list[Instant], str]:
        """(instant steps from the start of `text`, the rest for the planner).

        partial: the speaker may go on, so the last clause is never taken
        ("open chrome" could become "open chrome settings").
        """
        steps: list[Instant] = []
        rest = text.strip()
        while rest:
            m = SPLIT.search(rest)
            if m is None and partial:
                break
            clause, tail = (rest[:m.start()], rest[m.end():]) if m else (rest, "")
            if not clean(clause):
                rest = tail
                continue
            hit = self.match(clause, size)
            if hit is None or (hit.command.args.get("search") and clean(tail)):
                break  # "google salt and pepper" is one search
            steps.append(hit)
            rest = tail
        return steps, "" if not clean(rest) else rest
