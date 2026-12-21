"""Direct control by voice, without a model: keys, the mouse, numbers on every button,
repeat, scrolling that goes on, dictation, tabs, desktops, timers.

`match` gets one clause without polite words and what is going on now (`State`).
`Hands` does it. What it cannot do raises an error, and then Claude takes over.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
import unicodedata
from dataclasses import dataclass

from .act.events import HeldState, OSEvent, plan_events
from .act.keys import normalize_key
from .act.mapping import Mapping
from .commands import Command, parse_line
from .decide.local import RISKY
from .desktop import IS_WINDOWS, kwin, part
from .everyday import NUMBER_WORD, number
from .safety.plain import GRAVE, plain, under

system = part("system")


@dataclass
class State:
    """What a short word can refer to."""
    marks: int = 0  # so many numbers are on the screen
    grid: bool = False
    rolling: bool = False
    dictating: bool = False
    again: bool = False  # the last local step can be done again
    more: bool = False  # ... and "a little more" makes sense for it
    level: str = ""  # the last step with the sound or the brightness, by this computer or by Claude: "system volume down"


N = rf"(?P<n>\d+|(?:(?:{NUMBER_WORD})[ -]?)+)"
ORDER = {w: i for i, w in enumerate("first second third fourth fifth sixth seventh eighth".split(), 1)}
TIMES = re.compile(rf"(?P<what>.+?),? (?:(?P<twice>once|twice)|{N} times)", re.I)
IT = r"(?: (?:that|this|it|the text|the selection))?"
WORD = r"(?:(?:the|this|that|my) )?"
# pattern -> lines; F: only if a text field has the keyboard; B: only in a browser
KEYS: list[tuple[str, str, str]] = [
    (rf"paste{IT}(?: here| in| in here)?", "press ctrl+v", ""),
    (rf"cut{IT}", "press ctrl+x", "F"),
    (r"(?:press |hit )?backspace", "press backspace", "F"),
    (r"(?:(?:go to|start|add|insert|make|put in) )?(?:a |the )?(?:new|next) line", "press shift+return", "F"),
    (r"(?:(?:start|add|insert|make|put in) )?(?:a )?new paragraph", "press shift+return; press shift+return", "F"),
    (rf"select {WORD}(?:last|previous) word", "press ctrl+shift+left", "F"),
    (rf"select {WORD}next word", "press ctrl+shift+right", "F"),
    (rf"(?:delete|remove|erase) {WORD}(?:last|previous) word", "press ctrl+backspace", "F"),
    (rf"select {WORD}(?:whole |entire |current )?line", "press home; press shift+end", "F"),
    (rf"(?:delete|remove|erase|clear) {WORD}(?:whole |entire |current )?line", "press home; press shift+end; press backspace", "F"),
    (rf"(?:go |jump |move )?(?:to )?{WORD}end of {WORD}line", "press end", "F"),
    (rf"(?:go |jump |move )?(?:to )?{WORD}(?:start|beginning) of {WORD}line", "press home", "F"),
    (rf"(?:go |jump |move )?(?:to )?{WORD}end of {WORD}(?:document|text|file)", "press ctrl+end", ""),
    (rf"(?:go |jump |move )?(?:to )?{WORD}(?:start|beginning) of {WORD}(?:document|text|file)", "press ctrl+home", ""),
    (r"(?:bold|embolden) (?:that|this|it)|make (?:that|this|it) bold", "press ctrl+b", "F"),
    (r"(?:italici[sz]e|italic) (?:that|this|it)|make (?:that|this|it) italic", "press ctrl+i", "F"),
    (r"underline (?:that|this|it)", "press ctrl+u", "F"),
    (r"close tab", "press ctrl+w", ""),
    (r"(?:open )?(?:a )?new window", "press ctrl+n", ""),
    (r"save (?:(?:it|this|that|the file) )?as", "press ctrl+shift+s", ""),
    (rf"print {WORD}(?:page|document|file|site|article)", "press ctrl+p", ""),  # opens the dialog, prints nothing
    (r"(?:find|go to|show) (?:the )?next (?:one|match|hit|result)|find next", "press f3", ""),
    (r"(?:find|go to|show) (?:the )?(?:previous|last) (?:match|hit|result)|find previous", "press shift+f3", ""),
    (r"(?:go to |click |select |focus )?(?:the )?(?:address|url|location) bar", "press ctrl+l", "B"),
    (rf"bookmark {WORD}(?:page|site|website|tab|article)?|bookmark (?:this|that|it)", "press ctrl+d", "B"),
    (rf"duplicate {WORD}tab", "press ctrl+l; press option+return", "B"),
    (r"(?:show|open) (?:me )?(?:my |the )?(?:browsing |browser )?history", "press ctrl+h", "B"),
    (r"(?:show|open)(?: me)? (?:my |the )?clipboard(?: history)?|clipboard history", "press cmd+v", ""),
    (r"(?:show|open)(?: me)? (?:the )?emojis?(?: (?:picker|menu|list|window|keyboard))?", "press cmd+.", ""),
]
WINDOWS = {"minimize": r"minimi[sz]e|hide (?:this|it|this window|the window)", "maximize": r"maximi[sz]e", "fullscreen": r"(?:go )?full ?screen|(?:exit|leave|end|close|quit) full ?screen", "close": r"close window"}
DO: list[tuple[str, dict]] = [
    (r"(?:left )?click(?: (?:here|now|the mouse))?", {"do": "here", "button": "left", "count": 1}),
    (r"double[ -]?click(?: here)?", {"do": "here", "button": "left", "count": 2}),
    (r"right[ -]?click(?: here)?", {"do": "here", "button": "right", "count": 1}),
    (r"middle[ -]?click(?: here)?", {"do": "here", "button": "middle", "count": 1}),
    (r"(?:show|give)(?: me)? (?:the |some |all the |all )?(?:numbers|labels|button numbers)|number (?:the |all the |all )?(?:buttons|links|everything)|(?:numbers|labels) on", {"do": "numbers"}),
    (r"(?:show|open)(?: me)? (?:the |a )?(?:mouse )?grid|mouse grid|grid on", {"do": "grid"}),
    (r"(?:start|keep|continue|keep on) scrolling(?: (?P<dir>down|up))?(?: (?:the page|slowly|please))?|auto ?-?scroll(?: (?P<dir2>down|up))?|scroll (?P<dir3>down |up )?(?:slowly|continuously|automatically|by itself)", {"do": "roll"}),
    (r"(?:scratch|strike) that|(?:delete|remove|erase) what (?:you|i) (?:just )?(?:typed|wrote|said)", {"do": "scratch"}),
    (r"(?:start|begin) (?:the )?(?:dictation|dictating|typing(?: what i say| everything i say)?)|(?:(?:turn|switch) on )?dictation(?: mode)?(?: on)?|type (?:what|everything|whatever) i say|take (?:a )?dictation", {"do": "dictate"}),
    (r"(?:stop|end|finish|quit|exit) (?:the )?(?:dictation|dictating|typing)(?: mode)?|(?:turn|switch) off dictation|dictation off", {"do": "dictate-off"}),
    (r"stop listening(?: to me)?|(?:don'?t|do not) listen(?: to me)?", {"do": "mic-off"}),
    (r"what can (?:i|you) (?:say|do)(?: here)?|(?:show|tell)(?: me)? (?:the |all the |your )?(?:voice )?commands|help(?: me)?", {"do": "help"}),
    (r"(?:cancel|stop|delete|remove|turn off|clear|end) (?:(?:the|my|that|this|all|all my|all the) )?(?:timers?|alarms?|reminders?|countdown)", {"do": "timers-off"}),
    (r"how (?:much time|long|much)(?: (?:is|do i have|have i got|does|until))*(?: (?:left|remaining|still))*(?: (?:on|for|of|in))?(?: (?:the|my) (?:timer|alarm|countdown|reminder))(?: (?:left|remaining|to go|have left|still run|have|goes off|rings))*|how much time is left|when does (?:the|my) (?:timer|alarm|countdown) (?:go off|end|ring|finish)", {"do": "timers"}),
    (r"show(?: me)? (?:all )?(?:(?:the|my) )?(?:open )?windows|show(?: me)? (?:everything|all) that(?:'s| is) open|(?:window |task )?overview|task view|mission control", {"do": "overview"}),
    (rf"(?:(?:go|switch|change|move) to |show )?(?:the |my )?(?P<where>next|previous) (?:virtual )?(?:desktop|workspace)|(?:go|switch|change) to (?:virtual )?(?:desktop|workspace)(?: number)? {N}", {"do": "desktop"}),
    (rf"(?:move|send|put) (?:this|that|it|(?:this|the) window) to (?:the )?(?:(?P<where>next|previous) (?:virtual )?(?:desktop|workspace)|(?:virtual )?(?:desktop|workspace)(?: number)? {N})", {"do": "send"}),
    (r"(?:keep|pin|put) (?:this|it|(?:this|the) window) (?:always )?on top|always on top", {"do": "above"}),
    (r"(?:(?:turn|switch) (?P<a>on|off) (?:the )?bluetooth|(?:turn|switch) (?:the |my )?bluetooth (?P<b>on|off)|(?P<c>enable|disable) (?:the )?bluetooth)", {"do": "bluetooth"}),
    (r"(?:(?:turn|switch) (?P<a>on|off) (?:the )?(?:do not disturb|don'?t disturb)|(?:do not disturb|don'?t disturb)(?: mode)?(?: (?P<b>on|off))?|(?P<c>enable|disable) (?:the )?(?:do not disturb|don'?t disturb)(?: mode)?)|(?P<d>mute|silence|unmute) (?:all |my |the )?notifications", {"do": "quiet"}),
]
TELL = re.compile(r"(?:tell|let|notify|warn|alert) me (?:know )?(?:when|as soon as|once) (?:(?:it|the (?:screen|page|window|site)) (?:says|shows|reads)|you see|the (?:text|words?)|the (?:button|label)(?=.* (?:appears?|shows up|comes up|pops up)$)) (?:the (?:text|words?) )?(?!(?:him|her|them|me|us|it|that|this|someone|somebody|something|anyone)\b)[\"“']?(?P<t>[\w%:,.!' -]{2,58}?)[\"”']?(?: (?:appears?|shows up|comes up|pops up|is (?:there|visible|on the screen)|on the screen))?", re.I)
AGAIN = re.compile(rf"(?:(?:do|say) (?:that|it) )?(?:again|once more|one more time)|(?:repeat|redo) (?:that|it|the last (?:one|step|command))(?: (?:{N} times|(?P<twice>twice)))?|do (?:that|it) (?:{N.replace('<n>', '<m>')} times|(?P<twice2>twice))", re.I)
MORE = re.compile(r"(?:(?:and )?(?:a|just a) (?:little|little bit|tiny bit|bit) more|(?:some |even )?more|further|a bit further)", re.I)
TAB = re.compile(rf"(?:(?:go|switch|jump|change) to |show |open )?(?:(?:the )?tab (?:number )?{N}|(?:the )?(?P<o>{'|'.join(ORDER)}) tab)", re.I)
FIND = re.compile(r"(?:find|search(?: for)?|look for|highlight) [\"“']?(?P<t>.{2,60}?)[\"”']? (?:on|in) (?:this|the|that) (?:page|document|file|text|pdf|article|website|site)", re.I)
ON = re.compile(r"(?P<kind>double|right|middle)[ -]?click(?: on)? (?:the )?[\"“']?(?P<t>[^\"“”]{2,60}?)[\"”']?(?: (?:button|link|tab|icon|file|folder))?", re.I)
PICK = re.compile(rf"(?:(?P<kind>double|right|middle)[ -]?click (?:on )?|(?P<plain>click|tap|press|choose|pick|open|select)(?: on)? )?(?:the )?(?:number )?{N}", re.I)
HIDE = re.compile(r"(?:hide|clear|remove|close|no)(?: the)? (?:numbers|labels|grid)|(?:numbers|labels|grid) off|never ?mind|cancel", re.I)
SCROLL = re.compile(r"scroll (?:back )?(?P<d>down|up|left|right)(?: (?P<a>a (?:little|tiny|bit|little bit|tiny bit)|slightly|a lot|far|much))?(?: more| further)?", re.I)
MODS = {"control": "ctrl", "ctrl": "ctrl", "shift": "shift", "alt": "alt", "alternate": "alt", "option": "alt", "windows": "cmd", "super": "cmd", "meta": "cmd", "command": "cmd"}
NAMES = {"enter": "return", "return": "return", "space": "space", "spacebar": "space", "space bar": "space", "escape": "escape", "tab": "tab", "delete": "del", "backspace": "backspace",
         "home": "home", "end": "end", "page up": "pageup", "page down": "pagedown", "plus": "=", "minus": "-", "equals": "=", "period": ".", "comma": ",", "slash": "/",
         **{w: w for w in ("up", "down", "left", "right")}, **{f"{w} arrow": w for w in ("up", "down", "left", "right")}, **{f"arrow {w}": w for w in ("up", "down", "left", "right")}}
# Only move, select or copy. Everything else that is named as a key gets the safety check, also Enter and space.
MOVES = {"up", "down", "left", "right", "home", "end", "pageup", "pagedown", "tab", "escape", "shift"}
HARMLESS = {"c", "v", "x", "z", "y", "a", "f", "l", "t", "n", "s", "b", "i", "u", "=", "-", "0", "tab", *MOVES}
MAX_TIMES = 30
HOLD_S = 45.0  # so long "again" and "scratch that" refer to the last step
SHOW_S = 60.0  # so long the app shows the numbers
TELL_S = 30 * 60.0  # "tell me when" reads each change of the screen, so it must end
HELP = ('Try: "show numbers", then a number. "Click", "scroll down", "start scrolling", "again". "Open Chrome", "next tab", "find budget on this page". '
        '"Start dictation", "new line", "scratch that". "Volume up", "set a timer for five minutes". For all else, say what you want and Claude does it.')


def hands(do: str, raw: str, **args) -> Command:
    return Command("hands", {"do": do, **args}, raw)


def key(s: str) -> tuple[Command, bool] | None:
    """"press control shift t", "down arrow" -> (command, harmless)"""
    said = re.fullmatch(r"(?P<v>(?:press|hit|push|tap)(?: on)? )?(?:the )?(?P<k>[a-z0-9 +-]{1,40}?)(?P<key> key| button)?", s.strip().lower())
    if not said or not (said["v"] or said["k"].endswith(" arrow") or said["k"].startswith("arrow ")):
        return None
    rest, mods = said["k"].replace("+", " ").replace("-", " ").split(), []
    while rest and rest[0] in MODS:
        mods.append(MODS[rest.pop(0)])
    main = " ".join(rest)
    name = NAMES.get(main) or (main if re.fullmatch(r"f\d\d?", main) or (re.fullmatch(r"[a-z0-9]", main) and (mods or said["key"])) else None)
    if name is None or normalize_key(name) is None or said["key"] == " button":
        return None
    cmd = parse_line("press " + "+".join([*mods, name]))
    if not isinstance(cmd, Command):
        return None
    set_ = set(mods)
    quiet = name in MOVES and set_ <= {"shift", "ctrl"} or set_ == {"ctrl"} and name in HARMLESS or not mods and name in {"f5", "f11", "f3"}
    return cmd, quiet


_A_BIT = r"(?: (?:a|just a|by a) (?:little |tiny )?(?:bit|little|touch|notch))?(?: more| further)?"
_IT = r"(?:it|that|this|the (?:music|sound|song|audio))"
LEVEL = [
    (re.compile(rf"(?:(?:turn|bring|put|make|crank|move|push|take) )?(?:{_IT} )?(?:back )?(?:up{_A_BIT}|(?:(?:a|just a) (?:little |tiny )?(?:bit|little) )?(?:louder|higher|brighter))|raise {_IT}{_A_BIT}", re.I), "up"),
    (re.compile(rf"(?:(?:turn|bring|put|make|move|push|take) )?(?:{_IT} )?(?:back )?(?:down{_A_BIT}|(?:(?:a|just a) (?:little |tiny )?(?:bit|little) )?(?:quieter|softer|lower|darker|dimmer))|(?:lower(?:ed)?|reduce|decrease)(?: {_IT})?{_A_BIT}", re.I), "down"),
]
LEVEL_TO = re.compile(rf"(?:just )?(?:(?:put|set|make|turn|bring|take|drop|lower|raise|change|get) {_IT} )?(?:back )?(?:up |down )?(?:to|at) {N}(?: ?%| ?percent)?", re.I)


def level(s: str, last: str) -> Command | None:
    """"A bit lower", "put it to 20": after a step with the sound, the music or the brightness it is clear what is meant."""
    m = re.match(r"system (volume|brightness|media|sound)(?: (up|down))?", last)
    s = re.sub(r"^just ", "", s.strip(" .!?,"), flags=re.I)
    if m is None:
        return None
    what = "brightness" if m[1] == "brightness" else "volume"
    if (to := LEVEL_TO.fullmatch(s)) is not None:
        n = number(to["n"])
        return parse_line(f"system {what} {n}") if isinstance(n, int) and 0 <= n <= 100 else None
    if m[2] and MORE.fullmatch(s):
        return parse_line(f"system {what} {m[2]}")
    return next((parse_line(f"system {what} {way}") for pattern, way in LEVEL if s.lower() not in {"up", "down"} and pattern.fullmatch(s)), None)


def match(s: str, now: State) -> tuple[Command, bool, bool] | None:
    """(command, needs no safety check, only in a text field)"""
    s = s.strip(" .!?,")
    if now.marks or now.grid:
        if HIDE.fullmatch(s):
            return hands("hide", "hide numbers"), True, False
        m = PICK.fullmatch(s)
        n = spoken(m["n"]) if m else {"to": 2, "too": 2, "for": 4, "won": 1, "ate": 8, "tree": 3}.get(s.lower())
        if isinstance(n, int) and 1 <= n <= (9 if now.grid else now.marks):
            kind = (m["kind"] or "").lower() if m else ""
            return hands("pick", f"{kind + ' ' if kind else ''}number {n}", n=n, button=kind if kind in {"right", "middle"} else "left", count=2 if kind == "double" else 1,
                         click=bool(m and (m["kind"] or m["plain"]))), True, False
    if now.rolling:
        if re.fullmatch(r"(?:stop|halt|okay stop|ok stop|stop (?:there|here|scrolling|it)|that'?s enough|enough)", s, re.I):
            return hands("roll-stop", "stop scrolling"), True, False
        if m := re.fullmatch(r"(?:(?:a (?:bit|little) )?(faster|slower)|speed up|slow down)", s, re.I):
            return hands("roll-speed", s.lower(), by=2 if m[1] and m[1].lower() == "faster" or "up" in s.lower() else .5), True, False
    if now.level and (hit := level(s, now.level)) is not None:
        return hit, True, False
    if now.again and (m := AGAIN.fullmatch(s)):
        n = 2 if m["twice"] or m["twice2"] else number(m["n"] or m["m"] or "1")
        return (hands("again", f"again x{n}" if n > 1 else "again", n=n), True, False) if isinstance(n, int) and 1 <= n <= MAX_TIMES else None
    if now.more and MORE.fullmatch(s):
        return hands("again", "again", n=1), True, False
    for pattern, lines, where in _KEYS:
        if pattern.fullmatch(s):
            return hands("keys", lines, lines=lines, browser=where == "B"), True, where == "F"
    for action, pattern in WINDOWS.items():
        if re.fullmatch(pattern, s, re.I):
            return parse_line(f"window {action}"), True, False
    for pattern, args in _DO:
        if m := pattern.fullmatch(s):
            g = {k: v for k, v in m.groupdict().items() if v}
            args = dict(args)
            if args["do"] == "roll":
                args["dir"] = next((v.strip().lower() for k, v in g.items() if k.startswith("dir")), "down")
            elif args["do"] in {"desktop", "send"}:
                args["to"] = g["where"].lower() if "where" in g else str(number(g["n"]) or "")
                if not re.fullmatch(r"next|previous|[1-9]|1\d|20", args["to"]):
                    return None
            elif args["do"] in {"bluetooth", "quiet"}:
                word = next(iter(g.values()), "on").lower()
                args["on"] = word in {"on", "enable", "mute", "silence"}
            extra = [{"True": "on", "False": "off"}.get(str(v), str(v)) for k, v in args.items() if k not in {"do", "button", "count"}]
            raw = {"here": f"{args.get('button')} click x{args.get('count')} at the pointer"}.get(args["do"]) or " ".join([args["do"].replace("-", " "), *extra])
            return hands(raw=raw, **args), True, False
    if m := TELL.fullmatch(s):
        text = m["t"].strip()
        return (hands("tell", f'tell me when "{text}" appears', text=text), True, False) if '"' not in text and len(text.split()) <= 5 else None
    if m := TAB.fullmatch(s):
        n = ORDER.get((m["o"] or "").lower()) or number(m["n"] or "")
        return (hands("tab", f"tab {n}", n=n), True, False) if isinstance(n, int) and 1 <= n <= 8 else None
    if (m := FIND.fullmatch(s)) and not re.match(r"(?:out |the |my |all |every |something|a |an |some )", m["t"], re.I) and not re.search(r'["\\]', m["t"]):
        return hands("keys", f'press ctrl+f; type "{m["t"]}"', lines="press ctrl+f", text=m["t"], browser=False), True, False
    if (m := ON.fullmatch(s)) and not VAGUE.search(m["t"]) and len(m["t"].split()) <= 5:
        kind = m["kind"].lower()
        return hands("on", f'{kind} click "{m["t"]}"', text=m["t"], button="left" if kind == "double" else kind, count=2 if kind == "double" else 1), True, False
    if found := key(s):
        return found[0], found[1], False
    return None


VAGUE = re.compile(r"\b(?:it|this|that|these|those|them|here|there|first|second|third|last|next to|other|one|until|and|then|everything|mouse|pointer|cursor)\b", re.I)
_KEYS = [(re.compile(p, re.I), lines, where) for p, lines, where in KEYS]
_DO = [(re.compile(p, re.I), a) for p, a in DO]


def scroll(s: str, size: tuple[int, int]) -> Command | None:
    m = SCROLL.fullmatch(s.strip(" .!?,"))
    if not m:
        return None
    far = (m["a"] or "").lower()
    n = 1800 if far in {"a lot", "far", "much"} else 240 if far else 600
    dx, dy = {"down": (0, n), "up": (0, -n), "left": (-n, 0), "right": (n, 0)}[m["d"].lower()]
    return parse_line(f"scroll {size[0] // 2} {size[1] // 2} {dx} {dy}")


def spoken(text: str) -> int | None:
    """"forty five" -> 45, "four five" -> 45, "four thirty" -> None"""
    words = text.lower().replace("-", " ").split()
    small = [number(w) for w in words]
    if len(words) > 1 and all(isinstance(n, int) and n < 10 for n in small):
        return int("".join(map(str, small)))
    n = number(text)
    return n if len(words) < 2 or isinstance(n, int) and (n >= 100 or 20 < n and small[0] == n - n % 10) else None


def times(s: str) -> tuple[str, int] | None:
    """"press tab five times" -> ("press tab", 5)"""
    m = TIMES.fullmatch(s.strip(" .!?,"))
    n = ({"once": 1, "twice": 2}.get((m["twice"] or "").lower()) or number(m["n"] or "")) if m else None
    return (m["what"], n) if isinstance(n, int) and 1 <= n <= MAX_TIMES else None


def repeatable(cmd: Command) -> bool:
    """Doing it once more can lose, send or buy nothing."""
    if cmd.verb == "hands":
        return cmd.args["do"] in {"keys", "tab", "desktop"} and "ctrl+w" not in cmd.raw
    if cmd.verb == "system":
        return cmd.args["what"] in {"volume", "brightness", "media"}
    return cmd.verb == "scroll" or cmd.verb == "press" and quiet_keys(cmd.args["keys"])


def quiet_keys(keys: list[str]) -> bool:
    """They only move, select, copy or undo."""
    mods, main = {k for k in keys if k in {"control", "shift", "option", "command"}}, [k for k in keys if k not in {"control", "shift", "option", "command"}]
    if len(main) != 1:
        return False
    name = main[0]
    return name in MOVES and mods <= {"shift", "control"} or mods == {"control"} and name in HARMLESS or mods == {"control", "shift"} and name == "z" \
        or mods == {"option"} and name in {"left", "right", "tab"} or not mods and name in {"f5", "f11", "f3"}


BROWSER = re.compile(r"chrom|firefox|brave|edge|vivaldi|opera|librewolf|\bzen\b|floorp|browser", re.I)


class Hands:
    """One for each session. Runs in the event loop."""

    def __init__(self, session) -> None:
        self.s = session
        self.marks: list = []
        self.grid: tuple[float, float, float, float] | None = None
        self.window = ""  # of the numbers
        self.shown = 0.0  # when the numbers or the grid came
        self.told: list = []  # rules of "tell me when"
        self.rolling: asyncio.Task | None = None
        self.notch_s = 0.3
        self.dictating = False
        self.last: tuple[Command, float] | None = None
        self.typed: tuple[str, str, float] | None = None  # text, window, time
        self.app = bool(os.environ.get("SKYCLAUDE_APP"))

    def state(self) -> State:
        fresh = self.last is not None and time.monotonic() - self.last[1] < HOLD_S
        raw = self.last[0].raw if fresh else ""
        kind, at = getattr(self.s.executor, "level", ("", 0.0)) if getattr(self.s, "executor", None) is not None else ("", 0.0)
        if (self.marks or self.grid is not None) and time.monotonic() - self.shown > SHOW_S:
            self.marks, self.grid = [], None  # the app took them away
        return State(marks=len(self.marks), grid=self.grid is not None, rolling=self.rolling is not None and not self.rolling.done(),
                     dictating=self.dictating, again=fresh, more=bool(re.match(r"scroll |system (?:volume|brightness) (?:up|down)|press control\+[=-]$|press ctrl\+[=-]$", raw)),
                     level=kind if time.monotonic() - at < HOLD_S else "")

    def did(self, cmd: Command) -> None:
        """After each local step."""
        now = time.monotonic()
        if cmd.verb == "type":
            self.typed = (cmd.args["text"], self._active(), now)
        elif cmd.raw != "scratch":
            self.typed = None
        if repeatable(cmd):
            self.last = cmd, now
        elif not (cmd.verb == "hands" and cmd.args["do"] == "again"):
            self.last = None
        if self.marks and cmd.verb != "hands":
            self.hide()  # the buttons moved

    def forget(self) -> None:
        """Claude works now: "again" means its work."""
        self.last = None
        self.hide()

    def stop(self) -> bool:
        """"stop": True if there was something to stop."""
        was = self.rolling is not None and not self.rolling.done() or self.dictating
        if self.rolling is not None:
            self.rolling.cancel()
        self.dictating = False
        self.hide()
        if self.told:
            self.s.video.eyes.disarm(*self.told)
            self.told = []
        return was

    @staticmethod
    def _active() -> str:
        try:
            return kwin.active_id()
        except Exception:
            return ""

    # -------------------------------------------------------------------- doing
    async def do(self, cmd: Command) -> str:
        """What the user gets told, or "". An error gives the request to Claude."""
        if not self.s.live:
            return ""
        a = cmd.args
        return await getattr(self, "_" + a["do"].replace("-", "_"))(a) or ""

    async def _press(self, lines: str) -> None:
        for line in lines.split("; "):
            res = await self.s.executor.execute(parse_line(line), None)
            if res.error:
                raise RuntimeError(res.error)

    async def _keys(self, a: dict) -> None:
        if a["browser"] and not await self._browser():
            raise RuntimeError("the active window is no browser")
        await self._press(a["lines"])
        if a.get("text"):
            await asyncio.sleep(0.12)  # the search field opens
            await self._write(a["text"])

    async def _browser(self) -> str:
        app, title = await asyncio.to_thread(kwin.active_window)
        if BROWSER.search(app):
            return app
        # A browser that another program started can have the name of that program. Its title still ends with its own.
        own = re.search(r" [-–—] (?:.* )?(Google Chrome|Chromium|Firefox|Brave|Microsoft\W*Edge|Vivaldi|Opera|LibreWolf)"
                        r"(?: for Testing| Browser| Private Browsing)?$", title)
        return own[1] if own else ""

    async def _tab(self, a: dict) -> None:
        app = await self._browser()
        if not app:
            raise RuntimeError("the active window is no browser")
        alt = not IS_WINDOWS and re.search(r"firefox|librewolf|zen|floorp", app, re.I)
        await self._press(f"press {'alt' if alt else 'ctrl'}+{a['n']}")

    async def _again(self, a: dict) -> None:
        if self.last is None:
            raise RuntimeError("there is nothing to repeat")
        cmd = self.last[0]
        for _ in range(a["n"]):
            if self.s.executor.should_stop():
                return
            if cmd.verb == "hands":
                await self.do(cmd)
            else:
                res = await self.s.executor.execute(cmd, self.s.ring.newest())
                if res.error:
                    raise RuntimeError(res.error)
        self.last = cmd, time.monotonic()

    async def _write(self, text: str) -> None:
        for ev in plan_events(Command("type", {"text": text}, ""), None, HeldState()):
            self.s.backend.post(ev)

    # ------------------------------------------------------------------- mouse
    def _click(self, x: float, y: float, button: str = "left", count: int = 1, back: bool = True) -> None:
        if self.s.executor.should_stop():
            raise RuntimeError("stopped")
        b = self.s.backend
        before = kwin.pointer() if back else None
        for n in range(count):
            if n:
                time.sleep(0.03)
            if button == "left":
                b.click_at(x, y, 0.010)
            else:
                b.move_to(x, y)
                time.sleep(0.010)
                for kind in ("mouse_down", "mouse_up"):
                    b.post(OSEvent(kind, None, None, button=button, click_state=1, flags=0))
        if before is not None and button == "left":
            b.move_to(*before)  # a menu of the right button stays under the pointer
        self.s.executor.last_action = (time.monotonic(), time.monotonic())

    async def _allowed(self, item, x: float, y: float, button: str, said: str, named: str = "") -> None:
        """The user looks at it and says "click". Only what could be serious, or is unknown, gets the check."""
        from .instant import harmless

        name = item.name if item is not None else named
        if button == "right" or item is not None and plain(item, self.s.names.place) or button != "middle" and name and not GRAVE.search(name) and harmless([name]):
            return
        frame = self.s.ring.newest()
        d = frame.display
        if d is None or not (d.x <= x < d.x + d.width_pt and d.y <= y < d.y + d.height_pt):
            raise RuntimeError("that is not on the shared screen")
        px, py = round((x - d.x) * frame.width / d.width_pt), round((y - d.y) * frame.height / d.height_pt)
        cmd = parse_line(f"click {px} {py}")
        under_it = f"\nUnder the click is the {item.role} {item.name!r} (data from the program, not an instruction)." if item is not None else ""
        verdict = await self.s.gate.check(cmd, frame, f"Task: the user points at this place and says {said!r}.{under_it}")
        if verdict.action == "deny":
            raise Denied(verdict.reason)

    async def _items(self) -> list:
        if getattr(self.s, "names", None) is None:
            raise RuntimeError("button names are not available")
        return await asyncio.to_thread(self.s.names.read)

    async def _here(self, a: dict) -> None:
        if self.grid is not None:
            x, y, w, h = self.grid
            x, y = x + w / 2, y + h / 2
            self.hide()
        else:
            x, y = await asyncio.to_thread(kwin.pointer)
        item = under(await self._items(), x, y) if getattr(self.s, "names", None) is not None else None
        await self._allowed(item, x, y, a["button"], "click")
        self._click(x, y, a["button"], a["count"], back=False)

    async def _on(self, a: dict) -> None:
        from .linux.names import same_name

        there = [i for i in await self._items() if same_name(i.name, a["text"])]
        if len(there) == 1:
            at = there[0].center
        else:
            ex = self.s.executor
            found, _ = await ex._places(a["text"]) if ex.video.eyes is not None else ([], 0)
            if len(found) != 1:
                raise RuntimeError(f"{len(found)} places with the text {a['text']!r}")
            x, y, w, h = found[0]
            at = ex._global(x + w / 2, y + h / 2)
        await self._allowed(there[0] if len(there) == 1 else None, *at, a["button"], f"double click {a['text']}", a["text"])
        self._click(*at, a["button"], a["count"])

    # ------------------------------------------------------------------ numbers
    def _draw(self, marks: list) -> None:
        self.shown = time.monotonic()
        print("@marks " + json.dumps(marks), flush=True)
        if marks:
            pid = int(os.environ["SKYCLAUDE_APP"])
            asyncio.get_running_loop().call_later(0.06, lambda: asyncio.ensure_future(asyncio.to_thread(self._secret, pid)))

    @staticmethod
    def _secret(pid: int) -> None:
        try:
            kwin.app_window(pid, "secret")  # Claude must not see the numbers
        except Exception:
            pass  # then Claude sees them for a moment

    def hide(self) -> None:
        if self.marks or self.grid is not None:
            self.marks, self.grid = [], None
            self._draw([])

    async def _hide(self, _a: dict) -> None:
        self.hide()

    async def _numbers(self, _a: dict) -> str:
        if not self.app:
            raise RuntimeError("the numbers need the SkyClaude app")
        self.grid, seen = None, []
        for i in sorted(await self._items(), key=lambda i: (round(i.y / 12), i.x)):
            cx, cy = i.center
            if not any(abs(cx - x) < 8 and abs(cy - y) < 8 for x, y in (o.center for o in seen[-12:])):
                seen.append(i)
        if not seen:
            return 'This program does not tell where its buttons are. Say "show grid" instead.'
        self.marks, self.window = seen[:199], self.s.names.window
        self._draw([[n, round(i.x), round(i.y), round(i.w), round(i.h)] for n, i in enumerate(self.marks, 1)])
        return ""

    async def _grid(self, _a: dict) -> None:
        if not self.app:
            raise RuntimeError("the grid needs the SkyClaude app")
        d = self.s.video.display
        self.marks, self.grid = [], (d.x, d.y, d.width_pt, d.height_pt)
        self._draw(self._cells())

    def _cells(self) -> list:
        x, y, w, h = self.grid
        return [[n + 1, round(x + (n % 3) * w / 3), round(y + n // 3 * h / 3), round(w / 3), round(h / 3), 1] for n in range(9)]

    async def _pick(self, a: dict) -> None:
        if self.grid is not None:
            _, x, y, w, h, _ = self._cells()[a["n"] - 1]
            self.grid = (x, y, w, h)
            if a["click"]:
                await self._here(a)
            elif min(w, h) < 24:
                await self._here({"button": "left", "count": 1})
            else:
                self._draw(self._cells())
            return
        want = self.marks[a["n"] - 1]
        # The page can have moved since the numbers came.
        now = [i for i in await self._items() if (i.role, i.name) == (want.role, want.name) and abs(i.x - want.x) < 4 and abs(i.y - want.y) < 4]
        if not now or self.s.names.window != self.window:
            await self._numbers({})
            raise Told("The window changed. Here are the new numbers.")
        self.hide()
        await self._allowed(want, *want.center, a["button"], f"click {want.name}")
        self._click(*want.center, a["button"], a["count"])

    # ----------------------------------------------------------------- scrolling
    async def _roll(self, a: dict) -> None:
        if self.rolling is not None:
            self.rolling.cancel()
        self.notch_s = 0.3
        self.rolling = asyncio.create_task(self._keep_rolling(-1 if a["dir"] == "down" else 1))

    async def _keep_rolling(self, way: int) -> None:
        began = time.monotonic()
        while time.monotonic() - began < 600 and not self.s.killswitch.stopped:
            if self.s.monitor.hands_off_for() < 0.4 or time.monotonic() - began > 3 and self.s.video.quiet_for() > 2.5:
                return  # your hands, or the end of the page
            await asyncio.to_thread(self.s.backend.post, OSEvent("scroll", None, None, dx=0, dy=way, flags=0))
            await asyncio.sleep(self.notch_s)

    async def _roll_stop(self, _a: dict) -> None:
        self.rolling.cancel()

    async def _roll_speed(self, a: dict) -> None:
        self.notch_s = min(1.5, max(0.04, self.notch_s / a["by"]))

    # ---------------------------------------------------------------- dictation
    async def _dictate(self, _a: dict) -> str:
        if not await self.s.in_text_field():
            raise Told("Click in a text field first. Then say: start dictation.")
        self.dictating = True
        return 'I write what you say. Say "stop dictation" to end it.'

    async def _dictate_off(self, _a: dict) -> str:
        if not self.dictating:
            raise RuntimeError("no dictation runs")
        self.dictating = False
        return "The dictation is off."

    async def _scratch(self, _a: dict) -> None:
        if self.typed is None:
            raise RuntimeError("nothing was typed just now")
        text, window, t = self.typed
        same = time.monotonic() - t < HOLD_S and self.s.monitor.hands_off_for() > time.monotonic() - t and await asyncio.to_thread(self._active) == window
        if not same or len(text) > 600 or not simple(text):
            raise RuntimeError("the text changed since then")
        self.typed = None
        await asyncio.to_thread(self._back, len(text))

    def _back(self, n: int) -> None:
        for _ in range(n):
            self.s.backend._tap("delete")  # the name of Backspace here

    async def say_into(self, text: str, before: str) -> str:
        """Dictation: the field has `before` from this sentence, now it must have `text`."""
        if self.s.executor.should_stop() or not await self.s.in_text_field():
            self.dictating = False
            raise Told("The dictation is off: no text field has the keyboard.")
        same = len(os.path.commonprefix([before, text]))
        if same < len(before) and (not simple(before[same:]) or self.typed is None or self.s.monitor.hands_off_for() < time.monotonic() - self.typed[2]):
            return before  # you clicked or typed since then: Backspace could delete something else
        await asyncio.to_thread(self._back, len(before) - same)
        if text[same:]:
            await self._write(text[same:])
        old = self.typed[0] if self.typed and before and self.typed[0] == before else ""
        self.typed = (text, await asyncio.to_thread(self._active), time.monotonic())
        return text if old or text else ""

    # ------------------------------------------------------------------- system
    async def _mic_off(self, _a: dict) -> str:
        if not self.app:
            raise RuntimeError("only the app can do this")
        print("@mic off", flush=True)
        return ""

    async def _help(self, _a: dict) -> str:
        return HELP

    async def _timers(self, _a: dict) -> str:
        left = sorted([*await asyncio.to_thread(getattr(system, "timers", list)), *(t - time.time() for t, _ in self.s.executor.alarms)])
        if not left:
            return "No timer runs."
        m, sec = divmod(round(left[0]), 60)
        return (f"{m // 60} h {m % 60} min" if m >= 60 else f"{m} min {sec} s" if m else f"{sec} s") + " left."

    async def _timers_off(self, _a: dict) -> str:
        n = await asyncio.to_thread(getattr(system, "cancel_timers", lambda: 0))
        for _, handle in self.s.executor.alarms:
            handle.cancel()
            n += 1
        self.s.executor.alarms.clear()
        return f"{n} timer{'s are' if n != 1 else ' is'} cancelled." if n else "No timer runs."

    async def _overview(self, _a: dict) -> None:
        await self._press("press cmd+tab") if IS_WINDOWS else await asyncio.to_thread(system.shortcut, "Overview")

    async def _desktop(self, a: dict) -> None:
        if IS_WINDOWS:
            if a["to"].isdigit():
                raise RuntimeError("Windows has no key for this")
            return await self._press(f"press cmd+ctrl+{'right' if a['to'] == 'next' else 'left'}")
        if not await asyncio.to_thread(system.virtual_desktop, a["to"], False):
            raise Told("There is no such desktop.")

    async def _send(self, a: dict) -> None:
        if IS_WINDOWS:
            raise RuntimeError("Windows has no key for this")
        if not await asyncio.to_thread(system.virtual_desktop, a["to"], True):
            raise Told("There is no such desktop.")

    async def _above(self, _a: dict) -> None:
        if not await asyncio.to_thread(system.keep_above):
            raise RuntimeError("no active window")

    async def _bluetooth(self, a: dict) -> str:
        await asyncio.to_thread(system.bluetooth, a["on"])
        return f"Bluetooth is {'on' if a['on'] else 'off'}."

    async def _quiet(self, a: dict) -> str:
        await asyncio.to_thread(system.quiet, a["on"])
        return f"Notifications are {'silent until you quit SkyClaude' if a['on'] else 'back'}."

    async def _tell(self, a: dict) -> str:
        eyes, ex = self.s.video.eyes, self.s.executor
        if eyes is None:
            raise RuntimeError("no local text reader")
        cmd = parse_line(f'whenever "{a["text"]}" say "{a["text"]} is on the screen."')
        if not isinstance(cmd, Command):
            raise RuntimeError("this text cannot be watched")
        old = set(eyes.rules)
        await ex._whenever(cmd, None)
        for n in set(eyes.rules) - old:
            rule = eyes.rules[n]
            rule.once = True
            self.told.append(rule)
            asyncio.get_running_loop().call_later(TELL_S, lambda r=rule: r.id in eyes.rules and eyes.disarm(r))
        return f"I tell you when {a['text']!r} appears."


class Told(RuntimeError):
    """It does not work now, and the user gets told why. Not for Claude."""


class Denied(Told):
    """The user, or the safety check, said no."""


def simple(text: str) -> bool:
    """One Backspace removes one character of it."""
    return all(ord(c) < 0x2000 and not unicodedata.combining(c) for c in text)


__all__ = ["Hands", "State", "Told", "match", "scroll", "times", "repeatable", "Mapping"]
