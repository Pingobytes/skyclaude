"""Short requests in free words, in some hundredths of a second: "the rowing page please", "a bit more", "paper boat racing".

Claude needs a second or more before its first word. For a request that is one small step, a 4B model on this computer
(linux/fast_brain.py) is enough: it picks one step from a short list, or "none". It cannot do anything else:
- the list has only steps that you can take back: sound, music, scrolling, going to a page, chat or window;
- it never sees buttons that send, buy, delete, allow or change something;
- fixed rules check the answer: a word of the name, or the number, was really said;
- everything else goes to Claude as before.
A name alone ("font type"), "a bit more" after a step and "make that sixty" need no model at all. If the graphics card is full
of other work, only these run here.
"""
from __future__ import annotations

import re
import time

from . import places
from .safety.plain import DELICATE, GRAVE, SYSTEM_WINDOWS

SURE = 0.8
MOST_PLACES, MOST_WINDOWS, MOST_WORDS = 60, 9, 14
LAST_S = 45.0  # "a bit more" is about something that happened just before
SEND_S = 180.0
FIXED = ("louder", "quieter", "mute", "unmute", "play", "pause", "next", "previous", "back", "down", "up", "minimize", "newtab")
SAY = {  # the words that instant.py knows
    "louder": "turn the volume up", "quieter": "turn the volume down", "mute": "mute the sound", "unmute": "unmute the sound", "play": "play the music",
    "pause": "pause the music", "next": "next song", "previous": "previous song", "back": "go back", "down": "scroll down", "up": "scroll up",
    "minimize": "minimize this window", "newtab": "open a new tab",
}
WAS = [(re.compile(p), w) for p, w in (
    (r"system volume up", "louder"), (r"system volume down", "quieter"), (r"system volume (\d+)", r"volume \1"), (r"system sound off", "mute"),
    (r"system sound on", "unmute"), (r"system media (play|pause|next|previous)", r"\1"), (r"press alt\+left", "back"),
    (r"scroll \d+ \d+ 0 -\d+.*", "up"), (r"scroll \d+ \d+ 0 \d+.*", "down"), (r"tap .*", "tap"), (r"window .*", "focus"))]

# Buttons that are no places.
SKIP = re.compile(
    r"(?:close|minimi[sz]e|maximi[sz]e|restore|back|forward|reload|refresh|search\b.*|show (?:less|more)|settled? .*|snooze .*|resize .*|toggle .*|move .*|copy .*|edit .*|fork .*|"
    r"reply.*|attach .*|add .*|start .*|stop .*|use .*|choose .*|.*\bactions\b.*|jump to .*|previous turn|worked for .*|new\b.*|get messages|split|(?:open )?menu|more\b.*|"
    r"(?:claude|gpt|gemini)\b.*|(?:dis)?like\b.*|share|save|subscribe|authori[sz]e.*|archive)$", re.I)
ROLES = {"button", "link", "page tab", "list item", "tree item"}
SMALL = set("the a an to of for and in on at one my me it is this that with app page project button no".split())
KINDS = {"browser": "chrome firefox chromium brave edge", "mail": "thunderbird kmail", "files": "dolphin", "folder": "dolphin", "music": "spotify elisa",
         "notes": "kate notes", "editor": "kate kwrite code", "terminal": "konsole", "chat": "t3"}
KINDS |= {k: KINDS[v] for k, v in {"mails": "mail", "email": "mail", "emails": "mail", "file": "files", "folders": "folder", "chats": "chat"}.items()}

# These sentences say more than a small step, or talk about something.
NOT_NOW = re.compile(
    r"\b(?:not|don'?t|never|without|if|when|whenever|until|unless|after|before|instead|except|how|why|who|what|where|which|did|does|do you|is there|was|were|he|she|they|we|his|her|we're|"
    r"i'll|i'm|i am|you can't|yesterday|tomorrow|tell|ask|say|write|type|send|delete|remove|close|move|rename|save|buy|start|settle|subscribe|share|like|change|"
    r"(?:is|are) (?:my|the|a|so))\b", re.I)
POINTS = re.compile(r"\b(?:this|that|these|those|it|left|right|above|below)\b", re.I)
ABOUT = {
    "louder": "loud volume sound audio hear up turn raise increase more", "quieter": "loud quiet volume sound audio down low turn soft decrease reduce more less",
    "mute": "mute silen sound quiet audio", "unmute": "unmute sound hear audio", "play": "play music resume continue video song", "pause": "pause stop hold music video song pose",
    "next": "next skip another song video track", "previous": "previous before last back song video track", "back": "back page", "up": "up scroll top higher page",
    "down": "down further scroll more keep going lower page", "minimize": "minimi hide away out way window small", "newtab": "new tab browser",
}
WEAK = {"louder": {"up", "more"}, "quieter": {"down", "more", "less"}, "down": {"more", "keep"}}  # they say it only after such a step
FILLER = set("""a an the my me i to of on in at for with and or so then now just please can could would you will it its this that one ones bit little lot more much too
    way very really okay ok yeah yep right um uh hey oh well go make turn put get give let lets bring take set want need like still again another some quick little tiny
    slightly few once back up down keep up far maybe alright sure no""".split())
NUMBERS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())} \
    | {w: 20 + 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())} | {"hundred": 100, "half": 50, "max": 100, "maximum": 100}
LEAD = re.compile(r"^(?:(?:um|uh|okay|ok|yeah|yep|right|now|and|so|then|can you|could you|just|please|go|get|switch|take me|back|over|to|into|the)\W+)+", re.I)
SEND = re.compile(r"(?:(?:and|yeah|yep|yes|ok|okay|now|just|please|then|good|great|perfect|can you|could you|you can)\W+)*send(?: (?:it|that|this|the message))?(?: (?:now|off|please))?\W*", re.I)

SYSTEM = """You hear one sentence that a person says to the computer, and you write at most ONE step, or none.
The microphone mishears words: "Pepper bolt racing" is the place "Paper boat racing game", "pose music" is "pause music".

Steps:
tap N - open place number N of the list: the person asks to go there, or says only its name.
focus wN - bring that open program to the front: the person names a program or its kind (mail, browser, files, music app).
louder, quieter, mute, unmute, volume N (0 to 100) - the sound.
play, pause, next, previous - music and videos.
back - the page before. up, down - scroll. minimize - hide the active window. newtab - a new browser tab.
none - everything else.

Write none for: a remark, an answer, thanks, a story, half a sentence; a question; anything that writes, sends, tells, replies, deletes, closes, moves, archives, renames, buys, likes, allows, saves or starts a new thing; two different steps; a place that is not in the list; or if you are not sure.
"Last step" is what the computer did just before. "A bit more", "more", "further" and "still not enough" repeat it: after quieter it is quieter again. A number alone after a volume step is the new volume.

Examples (the list there was: 1 Holiday in Norway, 2 Kitchen budget, 3 Inbox; programs w1 Files: Music, w2 Firefox: News, w3 Mail):
Last step: - / holiday in Norwich -> tap 1
Last step: - / um can you go back to the kitchen one please -> tap 2
Last step: - / kitchen budget. -> tap 2
Last step: - / okay go to my mails -> focus w3
Last step: - / I need the browser -> focus w2
Last step: quieter / a bit more -> quieter
Last step: louder / no that's too much -> quieter
Last step: down / go back up a bit -> up
Last step: down / keep going -> down
Last step: volume 40 / make that seventy -> volume 70
Last step: - / skip this one -> next
Last step: next / no I liked the last one -> previous
Last step: - / go back -> back
Last step: - / tell the kitchen one to add a fridge -> none
Last step: - / put it in the inbox -> none
Last step: - / the holiday was great -> none
Last step: - / I was at the kitchen yesterday -> none
Last step: - / delete the holiday -> none
Last step: - / what is in the inbox -> none
Last step: - / yeah that's fine -> none
Last step: - / the left one -> none
Last step: - / go to the garden plan -> none
Last step: - / close that tab -> none"""


def place(role: str, name: str) -> bool:
    """A page, chat, tab or file that a click only shows."""
    from .instant import harmless

    name = name.strip()
    if role not in ROLES or len(name) < 3 or '"' in name or "\n" in name or SKIP.fullmatch(name):
        return False
    return role != "button" or not (DELICATE.search(name) or GRAVE.match(name) or places.DOES.match(name)) and harmless([name])


def numbers(said: str) -> set[int]:
    words = re.findall(r"\d+|[a-z]+", said.lower())
    out = {int(w) for w in words if w.isdigit()} | {NUMBERS[w] for w in words if w in NUMBERS}
    return out | {NUMBERS[a] + NUMBERS[b] for a, b in zip(words, words[1:]) if NUMBERS.get(a, 0) >= 20 and 0 < NUMBERS.get(b, 0) < 10}


def named(said: str, name: str) -> bool:
    """A word of the name was really said, or sounded like it. No other word of weight: "play the race video" is more than "race"."""
    words = [w for w in places.tokens(said) if w not in SMALL]
    own = [w for w in places.tokens(name) if w not in SMALL and len(w) > 1]
    return any(places.like(w, h) >= 0.78 for w in words for h in own) or any(k in own for w in words for k in KINDS.get(w, "").split())


def more_than_a_step(said: str, names: list[str] = ()) -> bool:
    """It tells, writes, asks or says no. "Go to the font type" is no order to type: that word is part of a name."""
    own = {w for n in names for w in places.tokens(n)}
    words = LEAD.sub("", said).split()
    return bool(NOT_NOW.search(" ".join(w for i, w in enumerate(words) if not i or w.lower().strip(".,!?") not in own)))


def allowed(step: str, said: str, last: str, names: list[str] = ()) -> bool:
    """Fixed rules after the model: it may not invent anything."""
    if more_than_a_step(said, names) or len(said.split()) > MOST_WORDS:
        return False
    if step.startswith(("tap ", "focus ")):
        return not POINTS.search(said) and named(said, step.split(" ", 1)[1])
    if step.startswith("volume "):
        return int(step[7:]) in numbers(said) and int(step[7:]) <= 100
    words = [w for w in places.tokens(said) if w not in FILLER]
    weak = WEAK.get(step, ()) if not (last in {"louder", "quieter"} or last.startswith("volume ")) else {"more", "less"}
    fits = [any(w.startswith(a) for a in ABOUT[step].split()) for w in words]
    return all(fits) and (any(fits) or step == last or any(w in ABOUT[step].split() and w not in weak for w in places.tokens(said)))


AGAIN = re.compile(r"(?:(?:and|okay|ok|yeah|yep|no|now|just|please|still|even|a|an|little|tiny|bit|lot|much|slightly|some|go|keep|make it|turn it|put it|can you|could you)\W+)*"
                   r"(more|further|again|going|not enough|another(?: one)?|up|down|louder|quieter)(?: (?:a )?(?:little |tiny )?(?:bit|lot)?(?: more)?)?(?: please)?\W*", re.I)
SETS = set("volume sound percent per cent level".split())


def repeats(said: str, last: str) -> str:
    """"A bit more", "up a bit" or "make that sixty", just after a step. Needs no model."""
    sound = last in {"louder", "quieter"} or last.startswith("volume ")
    if sound and len(found := numbers(said)) == 1 and (n := next(iter(found))) <= 100 \
            and all(w in FILLER | SETS or w in NUMBERS or w.isdigit() for w in places.tokens(said)) and not re.search(r"\bmore|less\b", said, re.I):
        return f"volume {n}"
    m = AGAIN.fullmatch(said.strip())
    if m is None or not last:
        return ""
    word = m[1].lower()
    if word in {"up", "down", "louder", "quieter"}:
        return {"up": "louder", "down": "quieter"}.get(word, word) if sound else word if word == last or last in {"up", "down"} and word in {"up", "down"} else ""
    if word.startswith("another"):
        return last if last in {"next", "previous"} else ""
    return last if last in {"louder", "quieter", "up", "down", "next", "previous", "back"} else ""


def bare(said: str, names: list[str]) -> str | None:
    """Only the name: "Paper boat racing." or "font type". At least two words of it."""
    words = re.sub(r"(?:\s+(?:please|again|now|one|chat|tab|page|section))+$", "", LEAD.sub("", said.strip(" .!?,")), flags=re.I)
    own = [w for w in places.tokens(words) if w not in places.EXTRA]
    return places.nearest(words, names) if 2 <= len(own) <= 6 and not more_than_a_step(said, names) else None


def grammar(names: int, windows: int) -> str:
    """The model can write nothing else."""
    ways = [f'"{w}"' for w in (*FIXED, "none")] + ['"volume " n']
    rules = ['n ::= [0-9] [0-9]? "0"?']
    if names:
        ways.append('"tap " t')
        rules.append("t ::= " + " | ".join(f'"{i + 1}"' for i in range(names)))
    if windows:
        ways.append('"focus w" f')
        rules.append("f ::= " + " | ".join(f'"{i + 1}"' for i in range(windows)))
    return "\n".join([f"root ::= {' | '.join(ways)}", *rules]) + "\n"


class Short:
    """Remembers what is on the screen and what ran last, and turns a short sentence into words that instant.py knows."""

    def __init__(self) -> None:
        self.brain = None  # linux/fast_brain.py, if it is installed and ready
        self.names: list[str] = []
        self.windows: list[tuple[str, str]] = []  # (what the model reads, title)
        self.system = False  # a window of the system: no clicks from here
        self._last, self._last_t, self.typed_t = "", float("-inf"), float("-inf")
        self._answers: dict[tuple, str] = {}

    # -------------------------------------------------------------- what is there
    def see(self, items: list, windows: list[tuple[str, str]], active: str) -> None:
        """items: linux/names.py. windows: (program, title), topmost first."""
        self.names = list(dict.fromkeys(i.name for i in items if place(i.role, i.name)))[:MOST_PLACES]
        self.windows = [(f"{app}: {title}"[:70], title) for app, title in windows if title][:MOST_WINDOWS]
        self.system = bool(SYSTEM_WINDOWS.search(active))

    def did(self, raw: str) -> None:
        self._last_t = time.monotonic()
        self._last = next((m.expand(word) for pattern, word in WAS if (m := pattern.fullmatch(raw))), "")
        self._answers.clear()

    @property
    def last(self) -> str:
        return self._last if time.monotonic() - self._last_t < LAST_S else ""

    # ------------------------------------------------------------------ the model
    def _screen(self) -> str:
        return ("Places in the active window:\n" + "\n".join(f"{i + 1} {n[:70]}" for i, n in enumerate(self.names))
                + "\nOpen programs:\n" + "\n".join(f"w{i + 1} {w}" for i, (w, _) in enumerate(self.windows)) + "\n\nLast step:")

    def _key(self, said: str) -> tuple:
        return said, self.last, tuple(self.names), tuple(self.windows)

    def prime(self) -> None:
        """You begin to speak: the model reads the list now, so that later only your words are new. In a thread."""
        if self.brain is not None and self.brain.ready():
            self.brain.pick(SYSTEM, self._screen(), 'root ::= "none"', 1)

    def worth(self, said: str) -> bool:
        return self.brain is not None and self.brain.ready() and bool(re.search(r"\w{2}", said)) and len(said.split()) <= MOST_WORDS \
            and not more_than_a_step(said, self.names) and not repeats(said, self.last) and self._key(said) not in self._answers

    def think(self, said: str) -> None:
        """Ask the model, about 30 ms. In a thread; `step` then has the answer."""
        key = self._key(said)
        names, windows = list(self.names), list(self.windows)
        text, sure = self.brain.pick(SYSTEM, f"{self._screen()} {self.last or '-'}\nThe person says: {said}", grammar(len(names), len(windows)), 8)
        step = ""
        if sure >= SURE and text != "none":
            step = text
            if m := re.fullmatch(r"tap (\d+)", text):
                step = f"tap {names[int(m[1]) - 1]}"
            elif m := re.fullmatch(r"focus w(\d+)", text):
                step = f"focus {windows[int(m[1]) - 1][0]}"
        if len(self._answers) > 32:
            self._answers.clear()
        self._answers[key] = step

    def step(self, said: str) -> str:
        """The step for these words, or empty: then it is for Claude."""
        if self.system or not said:
            return ""
        if again := repeats(said, self.last):
            return again
        got = self._answers.get(self._key(said), "")
        if got in {"up", "down"} and (self.last in {"louder", "quieter"} or self.last.startswith("volume ")) and not re.search(r"scroll|page", said, re.I):
            got = "louder" if got == "up" else "quieter"  # "up a bit more" after the volume
        if got and allowed(got, said, self.last, self.names):
            return got
        name = bare(said, self.names)
        return f"tap {name}" if name else ""

    def title(self, step: str) -> str:
        return next((title for text, title in self.windows if f"focus {text}" == step), "")

    def sends(self, said: str) -> bool:
        """"And just send it", and SkyClaude typed the message a moment ago."""
        return bool(SEND.fullmatch(said.strip())) and time.monotonic() - self.typed_t < SEND_S
