"""Requests that need no model: parsed and run on this computer.

Only whole clauses with one clear meaning match. Everything else, and
anything that could send, delete or buy, goes to the planner.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import everyday, hands, places
from .commands import WINDOW_WORDS, Command, parse_line
from .decide.local import RISKY
from .desktop import apps as _apps
from .short import SAY

# Words that are said and mean nothing: "so can you, um... open up Chrome".
VERBATIM = re.compile(r"\b(?:type|write|dictate|enter|say|reply|remind|note)\b", re.I)  # here every word counts
NOISE = [
    (re.compile(r"\.{2,}|\u2026"), " "),
    (re.compile(r"(?<![\w'-])(?:um+|uh+|erm|hmm+)(?![\w'-]),?", re.I), " "),
    (re.compile(r"\b(the|a|an|to|can|you|it|it's|i|just|and)(?:\s+\1)+(?![\w'])", re.I), r"\1"),
    (re.compile(r"(?:,\s*)+(?=,)"), ""),
    (re.compile(r"\b((?:can|could|would) you)\b[,\s]+(?=\1\b)", re.I), ""),
    (re.compile(r"\bopen up\b", re.I), "open"),
    (re.compile(r"\b(?:pose|paws|pours)(?= (?:(?:the|this|that|my) )?(?:music|song|video|movie)\b)", re.I), "pause"),  # misheard
    (re.compile(r"\b(search|look) up,\s+", re.I), r"\1 up "),
    # "..., or like it's paused right now, but can you just minimize it?" says the same thing again.
    (re.compile(r",?\s+or (?:like )?it(?:'s| is) (?:paused|playing)(?: right now)?", re.I), ""),
    (re.compile(r"(\b(minimi[sz]e|maximi[sz]e|pause)\b.+?),?\s+but (?:can|could) you (?:just )?\2 it\b[.?!]*$", re.I), r"\1"),
    (re.compile(r"\s+(?=[,.?!])"), ""),
    (re.compile(r"\s{2,}"), " "),
]
VIDEO = re.compile(r"(?P<a>minimi[sz]e|switch to|focus(?: on)?|bring up)\s+(?:the|this|that|my)\s+(?:youtube\s+)?(?:video|movie)(?:\s+(?:window|tab))?"
                   r"(?:\s+(?:(?:that|which)(?:'s| is)?\s+)?(?:(?:currently\s+)?(?:playing|paused|running|on)))?(?:\s+right(?:\s+now)?)?", re.I)
NEW_TAB_IN = re.compile(r"(?:open\s+)?(?:(?:a|another)\s+)?new tab\s+(?:in|on)\s+(.+)", re.I)
BROWSERS = re.compile(r"\b(?:chrome|chromium|firefox|brave|edge|vivaldi|falkon|opera|librewolf|zen)\b", re.I)
NEW_TAB = re.compile(r"(?:open\s+)?(?:(?:a|another)\s+)?new tab|open a tab", re.I)
NEW_TAB_WORDS = re.compile(r"(?:search(?:\s+(?:up|for))?|look\s+(?:up|for)|google)\s+(?P<q>(?!(?:youtube|wikipedia|github|amazon|reddit|google|this|that|the page)\b|.*\s(?:on|in)\s+(?:youtube|wikipedia|github|amazon|reddit|google maps)$).+)", re.I)
NEW_WINDOW_IN = re.compile(r"(?:open\s+)?(?:(?:a|another)\s+)?new window\s+(?:in|on|of|for)\s+(.+)", re.I)


def spoken(text: str) -> str:
    """The words without the noise of speech."""
    if VERBATIM.search(text):
        return text
    s = text
    for pattern, new in NOISE:
        s = pattern.sub(new, s)
    return s.strip(" ,")

SPLIT = re.compile(r"\s*(?:,\s*)?\b(?:and then|then|and)\b\s*|\s*[,;]\s+|(?<=[a-z0-9])\.\s+", re.I)
POLITE = re.compile(r"^(?:(?:right now|right(?=,)|yeah(?=,)|see(?=,? ok)|oh|ah|hey|hi|um+|uh+|so|well|and|also|then|alright|all right|please|can you|could you|would you|just|now|okay|ok|i want you to|i need you to|i'd like you to|go ahead and)\b[,\s]*)+|[\s,]*\b(?:please|for me|real quick|quickly|now|again please)\b[.!?]*$|[.!?,\s]+$", re.I)
# "Close it when the download is done", "mute it, but not Spotify": the rest changes the first part.
CONDITION = re.compile(r"^(?:but|except|only|unless|until|till|when|whenever|if|once|while|as soon as|before|after(?! that\b)|"
                       r"in (?:a|an|half|about|\d+|[a-z]+) (?:few )?(?:seconds?|minutes?|hours?)|at \d|"
                       r"no|not|nope|wait|actually|or|sorry|i mean(?:t)?|don'?t|do not|keep it)\b", re.I)
NEW = re.compile(r"^(?:(?:a|an|another|the)\s+)?(?:(?:brand )?new|another|fresh)\s+|\s+window$", re.I)
OPEN = re.compile(r"^(?:(?:i (?:want|need) to|i'd like to|i wanna|let'?s|let me) (?=open|launch|go to)|(?=\w))(?:open|launch|start|run|go to|take me to|show|bring up|pull up|fire up)(?: up)?(?: me)?\s+(.+)$", re.I)
PLAY_ON = re.compile(r"play\s+(?P<q>(?!(?:it|this|that|something|the (?:video|song|next|last))\b).+?)\s+on\s+youtube", re.I)
PRONOUN = re.compile(r"(?:it|this|that|these|those|them|him|her|me|us|you|there|here|up|is|was|has|had|says|said|will|would|can|does|did|'s)\b", re.I)
FIXED = {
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
    (re.compile(r"^bring\s+(.+?)\s+to the front$", re.I), "focus"),
]
CLICK = [  # "press" alone can mean a key: then the word "button" must be there
    re.compile(r"^(?:click|tap)(?: on)?\s+(?:the\s+)?[\"']?(.+?)[\"']?(?:\s+(?:button|link|tab|label))?$", re.I),
    re.compile(r"^(?:press|hit|push)(?: on)?\s+(?:the\s+)?[\"']?(.+?)[\"']?\s+(?:button|link|tab)$", re.I),
]
VAGUE = re.compile(r"\b(?:it|this|that|these|those|them|here|there|first|second|third|last|next to|other|one|red|green|blue|big|small|"
                   r"left|right|top|bottom|icon|picture|image|field|box|twice|times|until|all|every|everything|anywhere|mouse)\b", re.I)
# These words can send, delete, buy or agree to something: Claude and the safety check must see the screen first.
WEIGHTY = re.compile(r"\b(?:ok|okay|yes|allow|accept|agree|approve|grant|continue|proceed|apply|install|update|upgrade|restart|reboot|shut|power|"
                     r"log ?(?:out|off)|sign|share|connect|disconnect|pair|unpair|reply|call|join|run|execute|discard|don'?t|clear|empty|trash|overwrite|replace|"
                     r"finish|donate|book|reserve|bid|subscribe|follow|like|block|report|disable|reset|close|quit|exit|"
                     r"cancel (?!changes\b)\w|subscription|trial|order|bet|withdraw|pay|bin|wipe|delet|remov|eras|factory|public|deploy|merge|"
                     r"hibernate|end (?:task|call|meeting|session|process)|submit|transfer|checkout|purchase|force|kill|terminate|unlink|revoke)\w*\b", re.I)
# Not serious, but the local lane does not see the screen: Claude looks first.
LOOK_FIRST = re.compile(r"\b(?:archive|restore|forward|leave|push|access|live|sleep)\w*\b", re.I)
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
    plain: bool = False  # a fixed, harmless step from everyday.py: no safety check
    field: bool = False  # only if a text field has the keyboard
    times: int = 1


def clean(text: str) -> str:
    prev = None
    s = text.strip()
    while s != prev:
        prev, s = s, POLITE.sub("", s).strip()
    return s


class InstantLane:
    def __init__(self, apps: AppIndex | None = None):
        self.apps = apps or AppIndex()
        self.now = hands.State  # hands.py: numbers on the screen, something to repeat, ...
        self.titled = lambda name: False  # is there an open window with this in its title?
        self.buttons = lambda: []  # names of the buttons of the active window
        self.short = None  # short.py: free words for a small step
        self.tab_app = lambda: ""  # the browser, if the active window has no tabs of its own

    def match(self, clause: str, size: tuple[int, int] = (1280, 720)) -> Instant | None:
        s = clean(clause)
        line = FIXED.get(s.lower())
        if line:
            cmd = parse_line(line.format(cx=size[0] // 2, cy=size[1] // 2))
            return Instant(s, cmd) if isinstance(cmd, Command) else None
        if (cmd := hands.scroll(re.sub(everyday.LITTLE + "$", "", s, flags=re.I), size) if not re.search(r" a (?:lot|little|bit|tiny)", s) else hands.scroll(s, size)) is not None:
            return Instant(s, cmd)
        if (own := self.hands(s)) is not None:
            return own
        cmd = everyday.match(s, self.apps)
        if cmd is not None:
            return Instant(s, cmd, cmd.verb != "press" or len(cmd.args["keys"]) > 1 or cmd.args["keys"] == ["f5"])
        if m := VIDEO.fullmatch(s):
            action = "minimize" if m["a"].lower().startswith("minimi") else "focus"
            return Instant(s, Command("window", {"action": action, "app": "@video"}, f'window {action} "@video"'))
        if (m := NEW_WINDOW_IN.fullmatch(s)) and (app := self.apps.find(m[1])) is not None:
            return Instant(s, Command("open", {"app": app, "text": app.name, "new": True}, f'open "{app.name}" in a new window'))
        if m := PLAY_ON.fullmatch(s):
            target = search("youtube", m["q"])
            return Instant(s, Command("open", {"target": target, "text": target, "search": True}, f'open "{target}"')) if target else None
        hit = self.window(s) or self.find(s) or self.click(s)
        if hit is not None:
            return hit
        if (many := hands.times(s)) is not None:
            one = self.match(many[0], size)
            if one is not None and one.times == 1 and hands.repeatable(one.command):
                c = one.command
                return Instant(s, Command(c.verb, c.args, f"{c.raw} x{many[1]}"), one.plain, one.field, many[1])
            return None
        m = OPEN.match(s)
        if not m:
            return self.place(s)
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
        return self.place(s)

    def place(self, s: str) -> Instant | None:
        """"go back to paper boat racing": a chat, tab or page whose name is a button on the screen."""
        m = places.GO.fullmatch(s)
        name = m and places.nearest(m["what"], self.buttons())
        if not name or '"' in name or not harmless([name]) or LOOK_FIRST.search(name):
            return None
        return Instant(s, Command("tap", {"text": name}, f'tap "{name}"'))

    def hands(self, s: str) -> Instant | None:
        found = hands.match(s, self.now())
        return Instant(s, *found) if found else None

    def there(self, clause: str, steps: list[Instant]) -> Instant | None:
        """"open YouTube and search for cats": search on the page that was just opened."""
        if steps and (hit := hands.level(clean(clause), steps[-1].command.raw)) is not None:  # "put the music on and lower it a bit"
            return Instant(clause, hit, True)
        if steps and steps[-1].command.raw == "press ctrl+t":  # the new tab waits for words
            m = NEW_TAB_WORDS.fullmatch(clean(clause))
            hit = None if m else self.find(clean(clause))
            words = m["q"] if m and not PRONOUN.match(m["q"]) else re.sub(r"^(?:search|look) up ", "", clean(clause), flags=re.I) if hit is not None and "google.com/search" in hit.command.raw else ""
            if words and '"' not in words and "\\" not in words:
                return Instant(clause, Command("type", {"text": words + "\n", "search": True}, f'type "{words}\\n"'), True)
        app = steps[-1].command.args.get("app") if steps and steps[-1].command.verb == "open" else None
        if app and "calc" in f"{app.name} {app.path}".lower():
            keys = everyday.sum_to_type(clean(clause))
            return Instant(clause, Command("type", {"text": keys}, f'type "{keys}"'), True) if keys else None
        m = everyday.SEARCH_THERE.fullmatch(clean(clause)) if steps else None
        before = str(steps[-1].command.args.get("target", "")) if m else ""
        site = next((name for name in ("youtube", "wikipedia", "github", "amazon", "reddit", "google") if f"//www.{name}." in before or f"//{name}." in before), None)
        if m and steps[-1].command.args.get("app") is not None and self.apps.is_browser(steps[-1].command.args["app"]):
            site = "google"
        target = site and search(site, m["q"])
        return Instant(clause, Command("open", {"target": target, "text": target, "search": True}, f'open "{target}"')) if target else None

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
                if found is not None:
                    app = found.name
                elif action in {"focus", "minimize", "maximize"} and len(what.split()) <= 4 and not VAGUE.search(what) \
                        and not re.search(r"\b(?:tab|page|button|mode|video|movie)$", what, re.I) and self.titled(what):
                    app = what  # a window that has this in its title
                else:
                    return None
            raw = f"window {action}" + (f' "{app}"' if app else "")
            return Instant(s, Command("window", {"action": action, "app": app}, raw))
        return None

    def click(self, s: str) -> Instant | None:
        """"click Later": the words are on the screen, so no model has to look."""
        for pattern in CLICK:
            m = pattern.match(s)
            if m:
                text = m.group(1).strip()
                if not 1 <= len(text.split()) <= 4 or VAGUE.search(text) or LOOK_FIRST.search(text) or not harmless([text]) \
                        or not re.search(r"\w{2}", text) or re.search(r'["\n]', text):
                    return None
                return Instant(s, Command("tap", {"text": text}, f'tap "{text}"'))
        return None

    def find(self, s: str) -> Instant | None:
        for pattern in FIND:
            m = pattern.match(s)
            target = m and not PRONOUN.match(m.group("q")) and search(m.groupdict().get("site") or "google", m.group("q"))
            if target:
                return Instant(s, Command("open", {"target": target, "text": target, "search": True}, f'open "{target}"'))
        return None

    def split(self, text: str, size: tuple[int, int] = (1280, 720), partial: bool = False) -> tuple[list[Instant], str]:
        """(instant steps from the start of `text`, the rest for the planner).

        partial: the speaker may go on, so the last clause is never taken
        ("open chrome" could become "open chrome settings").
        """
        steps, rest = self._split(spoken(text), size, partial)
        if not steps and rest and not partial and (one := self.free(text, size)) is not None:
            return [one], ""
        return ([], text) if not steps and rest or steps and CONDITION.match(rest) else (steps, rest)

    def free(self, text: str, size: tuple[int, int]) -> Instant | None:
        """The whole request is one small step in free words: "the rowing page please", "a bit more"."""
        if self.short is None:
            return None
        s = clean(text)
        if self.short.sends(text):
            return Instant(s, parse_line("press return"), True, field=True)
        step = self.short.step(text)
        if step.startswith("tap "):
            name = step[4:]
            return Instant(s, Command("tap", {"text": name}, f'tap "{name}"')) if harmless([name]) and not LOOK_FIRST.search(name) else None
        if step.startswith("focus "):
            title = self.short.title(step)
            return Instant(s, Command("window", {"action": "focus", "app": title}, f'window focus "{title}"')) if title and '"' not in title else None
        if step.startswith("volume "):
            return self.match(f"set the volume to {step[7:]}", size)
        return self.match(SAY[step], size) if step else None

    def tab_in(self, clause: str) -> list[Instant]:
        """"open a new tab in Chrome": go to Chrome, then the key."""
        s = clean(clause)
        if NEW_TAB.fullmatch(s) and (browser := self.tab_app()):
            return [Instant(s, Command("window", {"action": "focus", "app": browser}, f'window focus "{browser}"')), Instant(s, parse_line("press ctrl+t"), True)]
        m = NEW_TAB_IN.fullmatch(s)
        app = m and self.apps.find(m[1])
        if not app or not (self.apps.is_browser(app) or BROWSERS.search(app.name)):
            return []
        return [Instant(s, Command("window", {"action": "focus", "app": app.name}, f'window focus "{app.name}"')),
                Instant(s, parse_line("press ctrl+t"), True)]

    def _split(self, text: str, size: tuple[int, int], partial: bool) -> tuple[list[Instant], str]:
        steps: list[Instant] = []
        rest = text.strip()
        if not partial and (whole := everyday.match(clean(rest), self.apps)) is not None:  # "what is 5 and 3", "remind me to eat and drink at 4"
            return [Instant(clean(rest), whole, whole.verb != "press" or len(whole.args["keys"]) > 1 or whole.args["keys"] == ["f5"])], ""
        if not partial and (own := self.hands(clean(rest))) is not None:  # "find salt and pepper on this page"
            return [own], ""
        if not partial and (text_ := everyday.dictate(re.sub(r"^(?:please|can you|could you|now|just)\s+", "", rest, flags=re.I))) is not None:
            return [Instant(rest, text_, True, field=True)], ""
        while rest:
            m = SPLIT.search(rest)
            if m is None and partial:
                break
            clause, tail = (rest[:m.start()], rest[m.end():]) if m else (rest, "")
            if not clean(f"{clause},"):  # also "Right, ..."
                rest = tail
                continue
            if steps and everyday.is_remark(rest, steps[-1].command.verb):
                return ([], text) if partial else (steps, "")  # "mute it, the neighbors will hear"
            if both := self.tab_in(clause):
                steps += both
                rest = tail
                continue
            hit = self.there(clause, steps) or self.match(clause, size)
            if hit is not None and steps and hit.command.raw == steps[-1].command.raw:
                rest = tail  # "minimize everything and show the desktop"
                continue
            a = hit.command.args if hit is not None else {}
            if hit is None or ((a.get("search") or a.get("what") in {"newfolder", "newfile"} or a.get("do") == "here") and (partial or clean(tail))):
                break  # "google salt and pepper" is one search, and "click and drag it" is no click
            if a.get("what") == "remind" and re.match(rf"(?:a half|half|{everyday.SPAN.replace('?P<S>', '?:')})\b", tail, re.I):
                break  # "a timer for an hour and 20 minutes"
            if steps and a.get("do") == "pick" and steps[-1].command.args.get("do") == "pick":
                return [], text  # somebody counts
            if hit.command.raw == "window close" and everyday.is_remark(tail, "window") and not re.match(r"i\b", tail, re.I):
                return [], text  # "Close the window, it's cold."
            steps.append(hit)
            rest = tail
        return steps, "" if not clean(rest) else rest
