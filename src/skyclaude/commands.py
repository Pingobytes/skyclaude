"""Line-command grammar, incremental parser and validation.

One command per line; a line is executed as soon as its newline arrives.

    move X Y            click X Y [left|right|middle] [xN]     double X Y
    drag X1 Y1 X2 Y2    scroll X Y DX DY                        type "text"
    press KEY[+KEY]     hold KEY | release KEY                  wait MS
    hold mouse [left|right|middle] | release mouse
    inspect X Y W H     say "short spoken reply"                done "summary"
    task add "..." | task activate ID | task done ID | note "..."
    point "Click the Apply button"   (hand one mouse step to the pointer lane)

Coordinates are screenshot pixels. The parser is lenient with what models
actually write: bullets, numbering, backticks, code fences, commas between
numbers, `click(10, 20)` and smart quotes are accepted. Prose lines that do
not start with a verb are ignored (kept in `LineParser.prose`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Union

from .act.keys import MODIFIERS, normalize_key, parse_combo

VERBS = {
    "move", "click", "double", "drag", "scroll", "type", "press", "hold", "release",
    "wait", "inspect", "say", "done", "task", "note", "point",
}
# Extra verbs of SkyClaude (sky.py). Off elsewhere, so no other client gets a
# command it cannot run.
#   open "App"                         start an installed app
#   settle [MS]                        go on as soon as the screen is still
#   when X Y W H change|#rrggbb click X2 Y2 [MS]     click at video speed
#   chase X Y W H #rrggbb [MS]         keep clicking the moving thing of that color
#   window ACTION ["App"]              focus, minimize, maximize, left, ...
#   show X Y W H [arrow|ring|box] [COLOR] [SECONDSs] "text"   point at/highlight something for the user (stays up, click-through)
#   show clear                                                remove SkyClaude's screen annotations
#   whenever "text|other text" [with "text"] click|press KEY|say "text"   a local reader reacts when the text appears
#   tap "text" ["text" ...]            click the button with this text, then the next one as soon as it is there
#   system WHAT VALUE                  volume, media, brightness, theme, screenshot, ... without a click
#   choose X Y "option"                pick an option in a drop-down list
#   set "NAME" on|off                  a check box or switch: click it only if it is not so already
#   pick N                             press button N of the page part that is not in the picture
#   keep "click ..." [SECONDS] [at X Y]   this computer keeps clicking things like the one at X Y, or a small local model does it
#   watch "text"                       live mode: nothing to do until the screen changes
#   think "what is difficult"          the next answer may take its time
#   <svg ...> ... </svg>               a drawing, over many lines: it is pasted into the active program (picture.py)
#   expect "SITUATION" press "MEANING"|nothing|ask   a small local model recognises the situation and presses the button that means this
SKY_VERBS = {"expect", "open", "settle", "when", "chase", "window", "show", "watch", "whenever", "tap", "system", "choose", "set", "pick", "keep", "think", "picture"}
SHOW_STYLES = {"arrow", "ring", "box"}
SHOW_COLORS = {"red", "orange", "yellow", "green", "teal", "blue", "purple", "pink", "black", "white"}
MAX_SHOW_S = 300
DEFAULT_SHOW_S = 60
WINDOW_WORDS = {"focus", "minimize", "maximize", "restore", "fullscreen", "other-screen", "close", "left", "right", "top", "bottom",
                "top-left", "top-right", "bottom-left", "bottom-right"}
SYSTEM = {  # what -> allowed values
    "volume": r"up|down|\d{1,3}", "sound": "on|off", "microphone": "on|off", "brightness": r"up|down|\d{1,3}",
    "media": r"play|pause|toggle|next|previous|(?:forward|back)(?: \d{1,5})?", "theme": "dark|light", "nightlight": "on|off",
    "screenshot": "screen|window", "desktop": "now", "lock": "now", "remind": r'\d{1,5} "[^"]{1,200}"',
    "playing": "now", **dict.fromkeys(("newfolder", "newfile"), r'(?:desktop|documents|downloads) "[^"./\\][^"/\\]{0,80}"'),
}
sky_enabled = False
DISMISS = "(dismiss)"  # the text of a rule for every way to say "no, thanks" (linux/eyes.py)
MAX_KEEP_S = 120
VERB_ALIASES = {
    "doubleclick": "double", "double_click": "double", "dblclick": "double",
    "rightclick": "click", "right_click": "click", "mouse_move": "move", "hover": "move",
    "key": "press", "hotkey": "press", "keypress": "press", "sleep": "wait",
    "finish": "done", "write": "type",
}
# Commands that change the outside world (used by safety and timing).
MUTATING = {"click", "double", "drag", "type", "press", "hold", "scroll"}
POINTER = {"move", "click", "double", "drag", "scroll", "inspect"}
STRING_VERBS = {"type", "say", "done", "note", "point"}
MAX_WAIT_MS = 10_000
MAX_CHASE_MS = 60_000
MAX_TYPE_CHARS = 2_000
MAX_POINT_CHARS = 200


@dataclass
class Command:
    verb: str
    args: dict[str, Any]
    raw: str
    index: int = 0
    # The line as the model wrote it, when `raw` was rewritten (coordinates
    # converted from the model's grid). Shown back to that model.
    source: str | None = None

    def summary(self) -> str:
        return self.raw

    @property
    def as_written(self) -> str:
        return self.source or self.raw


@dataclass
class Rejected:
    raw: str
    reason: str
    index: int = 0


Parsed = Union[Command, Rejected]

_PREFIX = re.compile(r"^\s*(?:[-*•>]+\s*|\d+[.)]\s+|`+)?")
_NUM = r"-?\d+(?:\.\d+)?"
_SMART = str.maketrans({"“": '"', "”": '"', "„": '"', "‘": "'", "’": "'"})


def _unquote(text: str) -> str:
    s = text.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1]
        out, i = [], 0
        while i < len(s):
            ch = s[i]
            if ch == "\\" and i + 1 < len(s):
                nxt = s[i + 1]
                out.append({"n": "\n", "t": "\t", '"': '"', "'": "'", "\\": "\\"}.get(nxt, "\\" + nxt))
                i += 2
                continue
            out.append(ch)
            i += 1
        return "".join(out)
    return s


def _clean(line: str) -> str:
    s = line.translate(_SMART).strip()
    s = _PREFIX.sub("", s, count=1)
    s = s.rstrip("`").strip()
    # click(10, 20) / click 10,20 -> click 10 20
    s = re.sub(r"^([A-Za-z_]+)\((.*)\)\s*;?$", r"\1 \2", s)
    return s


def _nums(tokens: list[str], n: int) -> list[int] | None:
    if len(tokens) < n:
        return None
    out = []
    for t in tokens[:n]:
        if not re.fullmatch(_NUM, t):
            return None
        value = float(t)
        if not -(2**31) <= value <= 2**31 - 1:
            return None
        out.append(round(value))
    return out


def parse_line(line: str, *, width: int | None = None, height: int | None = None, index: int = 0) -> Parsed | None:
    """Parse one line. Returns None for blank lines and prose."""
    s = _clean(line)
    if not s or s.startswith("#") or s.startswith("//"):
        return None
    m = re.match(r"([A-Za-z_]+)\b(.*)$", s)
    if not m:
        return None
    verb = m.group(1).lower()
    rest = m.group(2).strip()
    verb_raw = verb
    verb = VERB_ALIASES.get(verb, verb)
    if verb not in VERBS and not (sky_enabled and verb in SKY_VERBS):
        return None
    # A capitalised prose sentence like "Move the mouse to..." has no numbers;
    # treat verb lines that clearly aren't commands as prose, not errors.
    raw = s

    def bad(reason: str) -> Rejected:
        return Rejected(raw=raw, reason=reason, index=index)

    def in_bounds(x: int, y: int) -> bool:
        if width is None or height is None:
            return x >= 0 and y >= 0
        return 0 <= x < width and 0 <= y < height

    if verb == "open":
        text = _unquote(rest)
        if rest[:1] not in {'"', "'"}:
            return None  # prose
        return Command("open", {"text": text}, raw, index) if text.strip() else bad("open needs an app name")
    if verb == "tap":
        if not re.fullmatch(r'"[^"]{1,60}"(?:\s*[,>]?\s*"[^"]{1,60}"){0,19}', rest):
            return bad('use: tap "TEXT" ["NEXT TEXT" ...]') if rest[:1] == '"' else None
        texts = re.findall(r'"([^"]+)"', rest)
        return Command("tap", {"text": texts[0], "texts": texts}, raw, index)
    if verb == "set":
        m = re.fullmatch(r'"([^"]{2,80})"\s+(?:to\s+)?(on|off)', rest, re.I)
        if not m:
            return bad('use: set "NAME" on|off') if rest[:1] == '"' else None
        return Command("set", {"text": m[1], "state": m[2].lower()}, raw, index)
    if verb == "pick":
        m = re.fullmatch(r'[\[#]?(\d{1,7})\]?(?:\s+.*)?', rest)
        return Command("pick", {"n": int(m[1]), "text": ""}, f"pick {m[1]}", index) if m else None
    if verb == "keep":
        m = re.fullmatch(r'"([^"]{4,120})"(?:\s+(\d{1,3})\s*s?)?(?:\s+at\s+(\d+)[ ,]+(\d+))?', rest)
        if not m or not m[1].isprintable():
            return bad('use: keep "Click the ..." [SECONDS] [at X Y]') if rest[:1] == '"' else None
        at = (int(m[3]), int(m[4])) if m[3] else None
        if at and not in_bounds(*at):
            return bad("keep: outside screenshot")
        return Command("keep", {"text": m[1], "seconds": max(1, min(int(m[2] or 20), MAX_KEEP_S)), "at": at}, raw, index)
    if verb == "expect":
        m = re.fullmatch(r'"([^"]{4,160})"\s+(?:press\s+"([^"]{1,80})"|press\s+(nothing|ask)|(nothing|ask))', rest, re.I)
        if not m or not m[1].isprintable():
            return bad('use: expect "SITUATION" press "WHAT THE BUTTON MEANS" | expect "SITUATION" nothing | expect "SITUATION" ask') if rest[:1] == '"' else None
        return Command("expect", {"when": m[1], "press": m[2] or (m[3] or m[4]).lower()}, raw, index)
    if verb == "whenever":
        if re.match(r"dismiss\b", rest, re.I):  # any pop-up that gets in the way
            m = re.fullmatch(r'dismiss(?:\s+with\s+"([^"]{2,60})")?(?:\s+click)?', rest, re.I)
            return Command("whenever", {"text": DISMISS, "with": m[1] or "", "do": "click", "say": "", "press": None}, raw, index) if m else bad(
                'use: whenever dismiss [with "TEXT"] click')
        m = re.fullmatch(r'"([^"]{2,400})"(?:\s+with\s+"([^"]{2,60})")?\s+(click|press\s+(\S+)|say\s+"([^"]{1,200})")', rest, re.I)
        if not m:
            return bad('use: whenever "TEXT" [with "TEXT"] click|press KEY|say "..."') if rest[:1] == '"' else None
        what = m.group(3).split()[0].lower()
        args = {"text": m.group(1), "with": m.group(2) or "", "do": what, "say": m.group(5) or "", "press": None}
        if what == "press":
            key = parse_line(f"press {m.group(4)}")
            if not isinstance(key, Command):
                return bad("whenever: unknown key")
            args["press"] = key
        return Command("whenever", args, raw, index)
    if verb == "system":
        what, _, value = rest.partition(" ")
        what, value = what.lower(), value.strip()
        value = value if what in {"remind", "newfolder", "newfile"} else value.lower() or "now"
        if what not in SYSTEM:
            return None if raw[:1].isupper() else bad("system needs one of: " + ", ".join(SYSTEM))
        if not re.fullmatch(SYSTEM[what], value):
            return bad(f"system {what} needs: {SYSTEM[what]}")
        number, _, text = value.partition(" ")
        args = {"what": what, "value": number, "text": _unquote(text)} if what in {"remind", "media", "newfolder", "newfile"} else {"what": what, "value": value, "text": ""}
        return Command("system", args, raw, index)
    if verb == "watch":
        return Command("watch", {"text": _unquote(rest)}, raw, index) if rest[:1] in {'"', "'"} else None
    if verb == "picture":
        return None  # it begins with <svg (LineParser._draw)
    if verb == "think":
        return Command("think", {"text": _unquote(rest)}, raw, index) if rest[:1] in {'"', "'"} else None
    if verb == "settle":
        v = _nums(rest.split() or ["2000"], 1)
        return Command("settle", {"ms": min(max(v[0], 0), MAX_WAIT_MS)}, raw, index) if v else bad("settle needs MS")
    if verb == "window":
        m = re.fullmatch(r"([a-z-]+)(?:\s+(\S.*))?", rest, re.I)
        if not m or m.group(1).lower() not in WINDOW_WORDS:
            return None if raw[:1].isupper() else bad("window needs an action: " + "|".join(sorted(WINDOW_WORDS)))
        return Command("window", {"action": m.group(1).lower(), "app": _unquote(m.group(2) or "")}, raw, index)
    if verb == "choose":
        m = re.fullmatch(r'(\d+)[ ,]+(\d+)[ ,]+"([^"]{1,80})"', rest)
        if not m:
            return None if raw[:1].isupper() else bad('use: choose X Y "Option"')
        if not in_bounds(int(m[1]), int(m[2])) or not m[3].isprintable():
            return bad("choose: outside screenshot")
        return Command("choose", {"x": int(m[1]), "y": int(m[2]), "text": m[3]}, raw, index)
    if verb == "show":
        if rest.strip().lower() in {"clear", "stop"}:
            return Command("show", {"clear": True}, raw, index)
        m = re.fullmatch(r"(\d+)[ ,]+(\d+)[ ,]+(\d+)[ ,]+(\d+)\s+(.+)", rest)
        if not m:
            return None if raw[:1].isupper() else bad('use: show X Y W H [arrow|ring|box] [color] [SECONDSs] "text" | show clear')
        x, y, w, h = (int(m.group(i)) for i in range(1, 5))
        tail = m.group(5).strip()
        style, color, duration = "box", "", DEFAULT_SHOW_S
        # Consume optional style / color / duration tokens before the quoted sign text.
        while True:
            opt = re.match(r"([a-zA-Z0-9#]+)\s+(.+)", tail)
            if not opt or tail[0] in {'"', "'"}:
                break
            tok, after = opt.group(1).lower(), opt.group(2).strip()
            if tok in SHOW_STYLES:
                style, tail = tok, after
            elif tok in SHOW_COLORS or re.fullmatch(r"#(?:[0-9a-f]{3}|[0-9a-f]{6})", tok):
                color, tail = tok, after
            elif dm := re.fullmatch(r"(\d{1,3})s?", tok):
                duration, tail = min(max(int(dm.group(1)), 5), MAX_SHOW_S), after
            else:
                break
        text = _unquote(tail)
        if w < 1 or h < 1 or not in_bounds(x, y) or not (0 < len(text) <= MAX_POINT_CHARS and text.isprintable()):
            return bad("show: outside screenshot, or text too long")
        return Command("show", {"box": (x, y, w, h), "text": text, "style": style, "color": color, "duration": duration}, raw, index)
    if verb == "chase":
        m = re.fullmatch(r"(\d+) (\d+) (\d+) (\d+) #([0-9a-f]{6})(?: (\d+))?", " ".join(rest.lower().split()))
        if not m:
            return bad("use: chase X Y W H #rrggbb [MS]")
        x, y, w, h = (int(m.group(i)) for i in range(1, 5))
        if w < 1 or h < 1 or not (in_bounds(x, y) and in_bounds(x + w - 1, y + h - 1)):
            return bad("chase: outside screenshot")
        c = m.group(5)
        return Command("chase", {"box": (x, y, x + w, y + h), "color": (int(c[:2], 16), int(c[2:4], 16), int(c[4:], 16)),
                                 "ms": min(int(m.group(6) or MAX_WAIT_MS), MAX_CHASE_MS)}, raw, index)
    if verb == "when":
        m = re.fullmatch(r"(\d+) (\d+) (\d+) (\d+) (change|#[0-9a-f]{6}) click (\d+) (\d+)(?: (\d+))?",
                         " ".join(rest.lower().split()))
        if not m:
            return bad("use: when X Y W H change|#rrggbb click X2 Y2 [MS]")
        x, y, w, h, cx, cy = (int(m.group(i)) for i in (1, 2, 3, 4, 6, 7))
        if w < 1 or h < 1 or not (in_bounds(x, y) and in_bounds(x + w - 1, y + h - 1) and in_bounds(cx, cy)):
            return bad("when: outside screenshot")
        c = m.group(5)
        color = None if c == "change" else (int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16))
        return Command("when", {"box": (x, y, x + w, y + h), "color": color, "x": cx, "y": cy,
                                "ms": min(int(m.group(8) or MAX_WAIT_MS), MAX_WAIT_MS)}, raw, index)

    if verb in STRING_VERBS:
        quoted = len(rest) >= 2 and rest[0] in "\"'" and rest[-1] == rest[0]
        if not quoted and m.group(1)[0].isupper():
            return None  # "Type the query into..." is prose, not a command
        if rest.startswith(":"):
            rest = rest[1:].strip()
        text = _unquote(rest)
        if verb in {"type"} and not text:
            return bad("type needs text")
        if verb == "type" and len(text) > MAX_TYPE_CHARS:
            return bad(f"type text longer than {MAX_TYPE_CHARS} chars")
        if verb == "point" and not (text.strip() and len(text) <= MAX_POINT_CHARS and text.isprintable()):
            return bad(f"point needs one short instruction (1-{MAX_POINT_CHARS} printable chars)")
        return Command(verb, {"text": text}, raw, index)

    tokens = [t for t in re.split(r"[\s,]+", rest) if t]

    if verb in {"move", "double"}:
        xy = _nums(tokens, 2)
        if xy is None:
            return bad(f"{verb} needs X Y") if tokens and re.match(_NUM, tokens[0]) else None
        if not in_bounds(*xy):
            return bad(f"point {xy[0]},{xy[1]} outside screenshot")
        return Command(verb, {"x": xy[0], "y": xy[1]}, raw, index)

    if verb == "click":
        xy = _nums(tokens, 2)
        if xy is None:
            return bad("click needs X Y") if tokens and re.match(_NUM, tokens[0]) else None
        if not in_bounds(*xy):
            return bad(f"point {xy[0]},{xy[1]} outside screenshot")
        button = "right" if verb_raw in {"rightclick", "right_click"} else "left"
        count = 1
        for t in tokens[2:]:
            tl = t.lower()
            if tl in {"left", "right", "middle"}:
                button = tl
            elif re.fullmatch(r"x[1-3]", tl):
                count = int(tl[1:])
            else:
                return bad(f"unknown click option {t!r}")
        if not 1 <= count <= 3:
            return bad("click count must be 1-3")
        return Command("click", {"x": xy[0], "y": xy[1], "button": button, "count": count}, raw, index)

    if verb == "drag":
        v = _nums(tokens, 4)
        if v is None:
            return bad("drag needs X1 Y1 X2 Y2")
        if not (in_bounds(v[0], v[1]) and in_bounds(v[2], v[3])):
            return bad("drag point outside screenshot")
        return Command("drag", {"x1": v[0], "y1": v[1], "x2": v[2], "y2": v[3]}, raw, index)

    if verb == "scroll":
        v = _nums(tokens, 4)
        if v is None:
            return bad("scroll needs X Y DX DY")
        if not in_bounds(v[0], v[1]):
            return bad("scroll point outside screenshot")
        return Command("scroll", {"x": v[0], "y": v[1], "dx": v[2], "dy": v[3]}, raw, index)

    if verb == "inspect":
        v = _nums(tokens, 4)
        if v is None:
            return bad("inspect needs X Y W H")
        if v[2] <= 0 or v[3] <= 0:
            return bad("inspect needs positive W H")
        return Command("inspect", {"x": v[0], "y": v[1], "w": v[2], "h": v[3]}, raw, index)

    if verb == "press":
        if not tokens:
            return bad("press needs KEY[+KEY]")
        combo = parse_combo(rest.replace(" ", "")) if "+" in rest else parse_combo(tokens[0])
        if combo is None:
            return bad(f"unknown key in {rest!r}")
        return Command("press", {"keys": combo}, raw, index)

    if verb in {"hold", "release"}:
        if not tokens:
            return bad(f"{verb} needs KEY")
        if tokens[0].lower() == "mouse":
            # hold mouse [left|right|middle] / release mouse: press or release a
            # button at the current pointer (pair with move for drags).
            button = tokens[1].lower() if len(tokens) > 1 else "left"
            if button not in {"left", "right", "middle"}:
                return bad(f"unknown mouse button {tokens[1]!r}")
            return Command(verb, {"key": "mouse", "button": button, "modifier": False}, raw, index)
        key = normalize_key(tokens[0])
        if key is None:
            if verb == "release" and tokens[0].lower() == "all":
                return Command("release", {"key": "all"}, raw, index)
            return bad(f"unknown key {tokens[0]!r}")
        return Command(verb, {"key": key, "modifier": key in MODIFIERS}, raw, index)

    if verb == "wait":
        v = _nums(tokens, 1)
        if v is None:
            return bad("wait needs MS")
        if not 0 <= v[0] <= MAX_WAIT_MS:
            return bad(f"wait must be 0-{MAX_WAIT_MS} ms")
        return Command("wait", {"ms": v[0]}, raw, index)

    if verb == "task":
        sub, _, tail = rest.partition(" ")
        sub = sub.lower()
        if sub == "add":
            text = _unquote(tail)
            if not text:
                return bad("task add needs text")
            return Command("task", {"op": "add", "text": text}, raw, index)
        if sub in {"activate", "done"}:
            tid = tail.strip().strip('"')
            if not re.fullmatch(r"[0-9]{1,18}", tid):
                return bad(f"task {sub} needs a numeric ID")
            return Command("task", {"op": sub, "id": int(tid)}, raw, index)
        return bad("task needs add|activate|done")

    return None


# --------------------------------------------------------------- coordinates
# How a model writes X and Y. "pixels": screenshot pixels (the grammar's
# native space). "norm1000": a 0-1000 grid over the screenshot, x then y,
# which Gemini models use whatever the prompt says. Lines in "norm1000" are
# validated on the grid, then converted to the frame's pixels (the whole
# display or the app crop, whichever the frame is) and rewritten, so the
# safety gate, the logs and the client only ever see pixels.
PIXELS, NORM1000 = "pixels", "norm1000"
COORDINATE_SPACES = (PIXELS, NORM1000)
GRID = 1000


def grid_to_px(value: int, size: int) -> int:
    """0-1000 grid -> [0, size - 1] pixels (same rule as Gemini computer use)."""
    v = max(0, min(GRID - 1, value))
    return max(0, min(size - 1, int(v / GRID * size)))


def grid_len_to_px(value: int, size: int) -> int:
    """A width or height on the grid -> pixels, at least 1."""
    return max(1, round(max(0, min(GRID, value)) / GRID * size))


def format_command(cmd: Command) -> str:
    """Canonical line for a pointer command (used after a coordinate change)."""
    a = cmd.args
    if cmd.verb in {"move", "double"}:
        return f"{cmd.verb} {a['x']} {a['y']}"
    if cmd.verb == "click":
        tail = f" {a['button']}" + (f" x{a['count']}" if a["count"] > 1 else "")
        return f"click {a['x']} {a['y']}{tail}"
    if cmd.verb == "drag":
        return f"drag {a['x1']} {a['y1']} {a['x2']} {a['y2']}"
    if cmd.verb == "scroll":
        return f"scroll {a['x']} {a['y']} {a['dx']} {a['dy']}"
    if cmd.verb == "inspect":
        return f"inspect {a['x']} {a['y']} {a['w']} {a['h']}"
    return cmd.raw


def grid_to_frame(cmd: Command, width: int, height: int) -> Command:
    """Convert a command written on the 0-1000 grid to frame pixels.

    Points and inspect sizes are scaled; scroll amounts (DX DY) stay as they
    are, since the grammar defines them as an amount to scroll, not a place.
    """
    if cmd.verb not in POINTER:
        return cmd
    a = dict(cmd.args)
    for kx, ky in (("x", "y"), ("x1", "y1"), ("x2", "y2")):
        if kx in a:
            a[kx], a[ky] = grid_to_px(a[kx], width), grid_to_px(a[ky], height)
    if cmd.verb == "inspect":
        a["w"], a["h"] = grid_len_to_px(a["w"], width), grid_len_to_px(a["h"], height)
    out = Command(cmd.verb, a, cmd.raw, cmd.index, source=cmd.raw)
    out.raw = format_command(out)
    return out


@dataclass
class LineParser:
    """Feed streamed text; get complete, validated commands back immediately.

    `width`/`height` are the frame's pixel size. With `space="norm1000"` the
    model's numbers are read on a 0-1000 grid and converted to that size.
    """

    width: int | None = None
    height: int | None = None
    buffer: str = ""
    count: int = 0
    in_fence: bool = False
    prose: list[str] = field(default_factory=list)
    space: str = PIXELS
    drawing: list[str] | None = None  # the lines of an <svg> so far

    def __post_init__(self) -> None:
        if self.space not in COORDINATE_SPACES:
            raise ValueError(f"unknown coordinate space {self.space!r}; use one of {COORDINATE_SPACES}")
        if self.space == NORM1000 and not (self.width and self.height and self.width > 0 and self.height > 0):
            # Without the frame size, grid points cannot be converted and
            # would reach the client as if they were pixels.
            raise ValueError(f"{NORM1000} needs the frame width and height, got {self.width}x{self.height}")

    def feed(self, chunk: str) -> list[Parsed]:
        self.buffer += chunk
        out: list[Parsed] = []
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            out.extend(self._line(line))
        return out

    def flush(self) -> list[Parsed]:
        line, self.buffer = self.buffer, ""
        return self._line(line) if line.strip() else []

    def _line(self, line: str) -> list[Parsed]:
        stripped = line.strip()
        if sky_enabled and (self.drawing is not None or re.match(r"(?:```\w*\s*)?<svg\b", stripped, re.I)):
            return self._draw(line)
        if stripped.startswith("```"):
            self.in_fence = not self.in_fence
            rest = stripped.lstrip("`").strip()
            # ```text  -> language tag, ignore; ```click 1 2``` -> command
            if not rest or re.fullmatch(r"[A-Za-z0-9_-]+", rest) and rest.lower() not in VERBS:
                return []
            line = rest
        if self.space == NORM1000:
            # Validate on the grid (0..1000 inclusive), then convert.
            p = parse_line(line, width=GRID + 1, height=GRID + 1, index=self.count)
            if isinstance(p, Command):
                p = grid_to_frame(p, self.width, self.height)
        else:
            p = parse_line(line, width=self.width, height=self.height, index=self.count)
        if p is None:
            if stripped:
                self.prose.append(stripped)
            return []
        self.count += 1
        return [p]

    def _draw(self, line: str) -> list[Parsed]:
        """A drawing is one command, however many lines it has."""
        self.drawing = [*(self.drawing or []), line]
        if "</svg>" not in line.lower():
            return []
        text, self.drawing = "\n".join(self.drawing), None
        svg = text[text.lower().index("<svg"):text.lower().rindex("</svg>") + 6]
        self.count += 1
        return [Command("picture", {"svg": svg}, f"picture ({svg.count('<') - svg.count('</')} shapes)", self.count - 1)]


def parse_all(text: str, *, width: int | None = None, height: int | None = None, space: str = PIXELS) -> list[Parsed]:
    p = LineParser(width=width, height=height, space=space)
    return p.feed(text) + p.flush()


def coordinate_space(provider, override: str | None = None) -> str:
    """The space a planner writes coordinates in: `override` (config) when it
    names a space, else the provider's own `coordinate_space`, else pixels."""
    if override and override != "auto":
        if override not in COORDINATE_SPACES:
            raise ValueError(f"unknown coordinate space {override!r}; use auto or one of {COORDINATE_SPACES}")
        return override
    space = getattr(provider, "coordinate_space", PIXELS)
    return space if space in COORDINATE_SPACES else PIXELS


def model_space(model: str) -> str:
    """Convention by model id, for adapters that serve many vendors' models."""
    return NORM1000 if "gemini" in model.lower() else PIXELS
