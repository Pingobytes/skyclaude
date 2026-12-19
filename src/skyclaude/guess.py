"""A first step for a request that is new: no memory, no model in the cloud.

"Show the keyboard page" and a list entry "Keyboard" belong together. A small
open model (Model2Vec potion-base-32M, MIT, 130 MB on disk, CPU, about 4 ms) compares
the meaning of the request with the names of the buttons. It can be wrong, so
- it only opens or shows things, or presses a button that has all your words in its name;
- never anything that sounds like it sends, buys, deletes or changes a setting;
- it needs a clear winner;
- Claude looks at the result each time and goes on from there.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from .instant import RISKY, WEIGHTY, SPLIT, clean

MODEL, REVISION_FILES = "minishlab/potion-base-32M", ["config.json", "model.safetensors", "tokenizer.json", "README.md"]
SURE, AHEAD = 0.65, 0.10
NAV = re.compile(r"^(?:show|open|go|view|see|switch|browse|display|navigate|visit)\b", re.I)
FILLER = re.compile(r"\b(?:please|the|a|an|my|me|to|of|go|show|open|view|see|switch|take|bring|display|look|at|navigate|visit|get|page|panel|"
                    r"settings?|tab|section|button|menu|list|view|can|you|in|into|for|up)\b", re.I)
# The request wants more than to see something, or its meaning depends on the moment.
NOT_HERE = re.compile(r"\b(?:not|never|without|don'?t|except|instead|off|on|disable|enable|it|this|that|these|those|them|last|latest|newest|"
                      r"first|every|each|how|why|who|when|whenever|if|until|what|compare|count|summari[sz]e|explain|record|download|upload|"
                      r"log ?in|sign|password|email|mail|message|call|write|type|translate|rename|move|copy|turn|set|change|start|stop|stream)\b|\d", re.I)
PAGE_SURE, PAGE_AHEAD = 0.75, 0.05
PAGE_FILLER = re.compile(r"\b(?:please|the|a|an|my|me|to|of|go|show|open|view|see|switch|take|bring|navigate|page|panel|settings?|preferences|"
                         r"system|change|set|make|adjust|configure|choose|i|want|need|can|you|for|up|this|computer|pc|is|are|too|on|off|turn|in|it|"
                         r"how|do|where)\b", re.I)
NOT_A_PAGE = re.compile(r"\b(?:not|never|without|don'?t|except|connect|pair|unpair|write|play|install|download|call|mail|message|window|tab|back)\b", re.I)
SETTINGS = re.compile(r"\b(?:settings?|preferences)\b", re.I)
ROLES = {"list item", "page tab", "menu", "menu item", "link", "button", "push button", "tree item", "push button menu", "radio button"}
NAV_ROLES = {"list item", "page tab", "menu", "link", "tree item"}

SMALL = {"the", "a", "an", "my", "me", "to", "of", "at", "please", "and"}
HELPERS = {"show", "switch", "open", "go", "view", "see", "page", "button", "menu", "tab", "panel", "new", "creat", "create", "make"}

# Harmless, reversible desktop intents matched semantically in ~4 ms on CPU (0 VRAM)
# when rigid regexes in instant.py miss natural speech phrasing.
INTENT_SURE, INTENT_AHEAD = 0.74, 0.05
NOT_INTENT = re.compile(
    r"\b(?:not|never|without|don'?t|do not|except|instead|unless|until|when|whenever|if|before|after|"
    r"how|why|who|what|where|which|compare|count|summari[sz]e|explain|write|type|dictate|search|google|"
    r"find|click|tap|drag|draw|circle|highlight|annotate|point|remind|timer|alarm|send|email|message|"
    r"delete|remove|buy|pay|install|close|quit|exit|kill|restart|reboot|shutdown|lock|sleep)\b|\d",
    re.I,
)
# Words that belong to generic desktop intents; extra unknown words likely name a specific app, tab, or file.
INTENT_COMMON = set(
    "the a an my me i of to in on at for with by from into out up down off back over again "
    "this that it current active screen display monitor brightness light dim dimmer dark darker "
    "bright brighter volume sound audio speaker speakers quiet quieter loud louder mute unmute silence shut "
    "music song track video media play pause resume stop skip next previous last forward page website site "
    "browser tab tabs window windows refresh reload zoom bigger larger smaller shrink reset normal size text "
    "scroll top bottom screenshot capture picture photo take grab desktop hide minimize maximize fullscreen full "
    "copy paste undo redo select all reopen restore bring make turn put go jump switch cycle start open fresh "
    "another closed closing bit little notch slightly more less please can you could would just now ok okay hey "
    "get way fill enlarge revert change thing playback toggle lower raise softer louder".split()
)
INTENTS: list[tuple[str, list[str]]] = [
    ("system brightness down", ["dim the screen", "make the screen darker", "lower display brightness", "turn down the brightness"]),
    ("system brightness up", ["brighten the screen", "make the screen brighter", "raise display brightness", "turn up the brightness"]),
    ("system volume down", ["turn down the sound", "make the audio quieter", "lower the volume", "softer audio"]),
    ("system volume up", ["turn up the sound", "make the audio louder", "raise the volume", "louder audio"]),
    ("system sound off", ["mute the audio", "silence the speakers", "turn off the sound", "shut off the audio"]),
    ("system sound on", ["unmute the audio", "turn the sound back on", "restore the audio"]),
    ("system media toggle", ["pause or resume playback", "toggle media playback", "pause the audio"]),
    ("system media next", ["skip to the next track", "jump to the next song", "next video"]),
    ("system media previous", ["go back to the previous song", "previous track", "last song"]),
    ("press ctrl+t", ["open a fresh browser tab", "start another tab", "new browser tab"]),
    ("press ctrl+shift+t", ["bring back the tab I closed", "restore the closed tab", "undo closing tab"]),
    ("press ctrl+tab", ["switch to the next tab", "go to the next browser tab", "cycle tab forward"]),
    ("press ctrl+shift+tab", ["switch to the previous tab", "go to the last browser tab", "cycle tab backward"]),
    ("press f5", ["reload this website", "refresh the current page", "reload the browser"]),
    ("press alt+left", ["go back to the previous page", "navigate back a page"]),
    ("press alt+right", ["go forward a page", "navigate forward"]),
    ("press ctrl+=", ["make the text larger", "zoom into the page", "enlarge the page"]),
    ("press ctrl+-", ["make the text smaller", "zoom out of the page", "shrink the page"]),
    ("press ctrl+0", ["reset the page zoom", "normal text size", "default zoom"]),
    ("system screenshot screen", ["take a picture of my screen", "capture the screen", "grab a screenshot"]),
    ("window minimize", ["hide this window", "minimize the current window", "get this window out of the way"]),
    ("window maximize", ["maximize the current window", "make this window fill the screen", "enlarge this window"]),
    ("press ctrl+z", ["undo the last thing", "revert that change"]),
    ("press ctrl+shift+z", ["redo the last thing", "bring that change back"]),
]


def stem(word: str) -> str:
    return re.sub(r"(?:ies|es|s|ing|ed)$", "", word.lower())


def words(text: str) -> set[str]:
    return {stem(w) for w in re.findall(r"[a-z]+", text.lower())} - SMALL


class Guess:
    def __init__(self, folder: Path):
        os.environ.setdefault("HF_HUB_OFFLINE", "1")  # the model is on the disk; nothing is sent
        from model2vec import StaticModel

        self.model = StaticModel.from_pretrained(str(folder))
        self.model.encode(["warm up"])
        self._build_intents()

    def _build_intents(self) -> None:
        import numpy as np

        phrases, owners = [], []
        for idx, (_cmd, examples) in enumerate(INTENTS):
            for ex in examples:
                phrases.append(ex)
                owners.append(idx)
        v = self.model.encode(phrases).astype("float32")
        v /= np.linalg.norm(v, axis=1, keepdims=True) + 1e-9
        self._intent_v = v
        self._intent_own = np.array(owners)

    def intent(self, request: str) -> tuple[str, float] | None:
        """Semantically match a single harmless desktop intent in ~4 ms on CPU (0 VRAM)."""
        import numpy as np

        if SPLIT.search(request.strip()):
            return None  # multi-clause requests go to instant.split() or Claude
        s = clean(request)
        if not 2 <= len(s.split()) <= 10 or NOT_INTENT.search(s) or RISKY.search(s) or WEIGHTY.search(s):
            return None
        # Refuse if the user named a specific app, tab, or object outside generic desktop vocabulary.
        tokens = re.findall(r"[a-z]+", s.lower())
        if any(t not in INTENT_COMMON for t in tokens):
            return None
        q = self.model.encode([s]).astype("float32")[0]
        q /= np.linalg.norm(q) + 1e-9
        best = np.full(len(INTENTS), -1.0, "float32")
        np.maximum.at(best, self._intent_own, self._intent_v @ q)
        order = best.argsort()[::-1]
        score = float(best[order[0]])
        margin = score - float(best[order[1]]) if len(order) > 1 else 1.0
        if score < INTENT_SURE or margin < INTENT_AHEAD:
            return None
        return INTENTS[order[0]][0], score

    def scores(self, request: str, names: list[str]):
        import numpy as np

        core = " ".join(FILLER.sub(" ", request).split()) or request
        v = self.model.encode([request, core, *names]).astype("float32")
        v /= np.linalg.norm(v, axis=1, keepdims=True) + 1e-9
        return 0.5 * np.maximum(v[2:] @ v[0], 0) + 0.5 * (v[2:] @ v[1])

    # ------------------------------------------------------- pages of System Settings
    pages: list = []

    def learn_pages(self, pages: list) -> None:
        import numpy as np

        self.pages, text, own, weight = pages, [], [], []
        for n, p in enumerate(pages):
            for t, w in [(p.name, 1.0), (p.about or p.name, 0.95), *((k, 0.93) for k in p.words)]:
                text.append(t)
                own.append(n)
                weight.append(w)
        if text:
            v = self.model.encode(text).astype("float32")
            v /= np.linalg.norm(v, axis=1, keepdims=True) + 1e-9
            self._page_index = v, np.array(own), np.array(weight, "float32")

    def page(self, request: str) -> tuple[object, float] | None:
        """The settings page for this request. Only to look at it: opening it
        changes nothing, so "change" and "turn on" are fine here."""
        import numpy as np

        first = clean(SPLIT.split(request.strip(), maxsplit=1)[0])
        if not self.pages or not 1 <= len(first.split()) <= 10 or NOT_A_PAGE.search(first) or RISKY.search(first):
            return None
        core = " ".join(PAGE_FILLER.sub(" ", first).split())
        if not core:
            return None
        v, own, weight = self._page_index
        q = self.model.encode([core]).astype("float32")[0]
        q /= np.linalg.norm(q) + 1e-9
        best = np.full(len(self.pages), -1.0, "float32")
        np.maximum.at(best, own, (v @ q) * weight)
        asked = words(core)
        for n, p in enumerate(self.pages):
            if words(p.name) == asked:
                best[n] = 1.1  # its name, not only a search word
        order = best.argsort()[::-1]
        if best[order[0]] < PAGE_SURE or best[order[0]] - best[order[1]] <= PAGE_AHEAD:
            return None
        return self.pages[order[0]], float(best[order[0]])

    def possible(self, request: str) -> bool:
        first = clean(SPLIT.split(request.strip(), maxsplit=1)[0])
        return 2 <= len(first.split()) <= 9 and not (NOT_HERE.search(first) or RISKY.search(first) or WEIGHTY.search(first))

    def step(self, request: str, items: list) -> tuple[object, float] | None:
        """(the one item to click, how sure) or None: then Claude has to look.
        Only the first part of "... and ..." counts."""
        first = clean(SPLIT.split(request.strip(), maxsplit=1)[0])
        if not self.possible(request):
            return None
        nav = bool(NAV.match(first)) or bool(re.search(r"\b(?:page|settings|tab|panel)$", first, re.I))
        fit = [i for i in items if i.role in ROLES and not RISKY.search(i.name) and not WEIGHTY.search(i.name)]
        if not fit:
            return None
        by_name: dict[str, list] = {}
        for i in fit:
            by_name.setdefault(i.name.lower(), []).append(i)
        names = list(by_name)
        s = self.scores(first, names)
        asked = words(first) - (HELPERS - {"new"})
        for n, name in enumerate(names):  # the same words count more than the same meaning
            own = words(name)
            s[n] += 0.15 * len(asked & own) / max(1, len(asked | own))
        order = s.argsort()[::-1]
        best = order[0]
        same = by_name[names[best]]
        if len(same) > 1:  # for example a short cut and the entry in the side list: take the entry
            same = [i for i in same if i.role in NAV_ROLES]
            same = same if len(same) == 1 else []
        ahead = float(s[best] - s[order[1]]) if len(order) > 1 else 1.0
        if s[best] < SURE or ahead < AHEAD or not same:
            return None
        item = same[0]
        # "Play" is not "play jazz": a thing that acts needs all words of the request in its name.
        if (not nav or item.role not in NAV_ROLES) and not words(first) <= words(item.name) | HELPERS:
            return None
        return item, float(s[best])


def folder(data_dir: str) -> Path:
    return Path(data_dir).expanduser() / "models" / MODEL.split("/")[1]


def fetch(data_dir: str) -> Path:
    """Download the model once (scripts/install.sh)."""
    from huggingface_hub import snapshot_download

    return Path(snapshot_download(MODEL, local_dir=folder(data_dir), allow_patterns=REVISION_FILES))


if __name__ == "__main__":
    from .config import load_config

    print(f"    model for new requests: {fetch(load_config(None).data_dir)}")
