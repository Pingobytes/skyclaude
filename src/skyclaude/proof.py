"""Did it work? The PC compares what the program says before and after the last steps.

If the answer is clear, Claude does not have to look again (0.6 to 0.9 s).
Only positive proof counts: no error, no open question, and something that was
not there before. In every other case the answer is "", and Claude looks.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable

from .linux.names import Item, Seen, same_name
from .safety.plain import CHOICES

SUCCESS = re.compile(
    r"\b(?:saved|sent|received|added|created|updated|applied|submitted|confirmed|scheduled|archived|copied|renamed|moved|uploaded|published|posted|booked|"
    r"completed?|done|success(?:ful(?:ly)?)?|thank you|thanks|in (?:your |the )?(?:cart|basket|bag)|turned (?:on|off))\b", re.I)
# One of these in a new text: it did not work, or not yet, or the program asks something.
TROUBLE = re.compile(
    r"\?|\b(?:errors?|fail\w*|invalid|incorrect|wrong|required|missing|must|can(?:no|')t|could(?:n[o']t| not)|unable|not|no|nothing|never|denied|refused|expired|problems?|"
    r"sorry|oops|again|please|warning|unsaved|already|but|however|pending|only|almost|sure|will|to be|when|if|unless|before|once|until|soon|waiting|loading|"
    r"saving|sending|offline|limit|full|too|draft|step|next|last)\b|n['’]t\b", re.I)
COMMITS = re.compile(r"\b(?:apply|save|ok|okay|submit|send|confirm|done|finish|update)\b", re.I)  # a button that still waits to be pressed
NEXT_STEP = re.compile(r"(?:confirm|verify|next|proceed|finish|complete|submit|activate|accept|agree|continue(?! (?:shopping|browsing|reading)))\b", re.I)
MANY = 25  # so many new texts are another page: then one word proves nothing
LONG = 60


def _texts(seen: Seen, far: bool = True) -> Counter:
    return Counter([t.text for t in seen.texts] + list(seen.far or () if far else ()))


def _clean(before: Seen, after: Seen) -> list[str] | None:
    """New texts of the same window, or None if something looks wrong."""
    if after.window != before.window or after.dialogs > before.dialogs:
        return None
    new = list((_texts(after, before.far is not None) - _texts(before)).elements())
    return None if len(new) > MANY or any(TROUBLE.search(t) for t in new) else new


def message(before: Seen, after: Seen, button: Item) -> str:
    """One button was pressed, and the program now says "Saved." """
    new = _clean(before, after)
    if new is None:
        return ""
    had = Counter(i.name for i in before.items)
    if any(i.role in {"button", "link"} and NEXT_STEP.match(i.name) and not had[i.name] for i in after.items):
        return ""  # "Thank you! Your place is held. [Confirm place]"
    here = [i.name for i in after.items if abs(i.x - button.x) < 4 and abs(i.y - button.y) < 4 and i.name != button.name]  # "Add to cart" -> "In cart"
    return next((t for t in new + here if len(t) <= LONG and SUCCESS.search(t) and not TROUBLE.search(t)), "")


def _rows(seen: Seen, name: str) -> list[tuple[Item, tuple[str, ...]]]:
    """Each button with this name, and the texts left or right of it."""
    out = []
    for i in seen.items:
        if same_name(i.name, name):
            middle = i.y + i.h / 2
            out.append((i, tuple(sorted(t.text for t in seen.texts if t.y <= middle < t.y + t.h and t.h < 4 * i.h))))
    return out


def rows_gone(before: Seen, after: Seen, pressed: list[Item]) -> str:
    """ "Archive" was pressed in some rows of a list: exactly these rows are gone."""
    if len({p.name for p in pressed}) != 1 or len({(p.x, p.y) for p in pressed}) != len(pressed) or _clean(before, after) is None:
        return ""
    name, places = pressed[0].name, {(p.x, p.y) for p in pressed}
    was, now = _rows(before, name), _rows(after, name)
    labels = [r for _, r in was]
    if not now or any(not r for r in labels) or len(set(labels)) != len(labels):
        return ""  # nothing is left to compare with, or the rows look the same
    want = Counter(r for i, r in was if (i.x, i.y) not in places)
    return f"{len(pressed)} rows with {name!r} are gone" if len(pressed) == len(was) - sum(want.values()) and Counter(r for _, r in now) == want else ""


STEP = re.compile(r"(?P<up>\+|(?:plus|increase|increment|one more|add one)\b.*)|(?:[-−–]|(?:minus|decrease|decrement|one less|remove one)\b.*)", re.I)


def steps(button: Item | None) -> bool:
    """A small "+" or "−" beside a number."""
    return button is not None and STEP.fullmatch(button.name.strip()) is not None


def _number(seen: Seen, button: Item) -> int | None:
    """The only number in the row of this button."""
    middle = button.y + button.h / 2
    row = [int(t.text) for t in seen.texts if t.y <= middle < t.y + t.h and abs(t.x - button.x) < 300 and re.fullmatch(r"\d{1,4}", t.text.strip())]
    return row[0] if len(row) == 1 else None


def stepped(before: Seen | None, after: Seen, button: Item, count: int = 1) -> str:
    """ "+" was pressed twice, and the number beside it went from 1 to 3."""
    found = STEP.fullmatch(button.name.strip())
    if not found or before is None or before.window != after.window:
        return ""
    was, now = _number(before, button), _number(after, button)
    right = was is not None and now is not None and now - was == (count if found["up"] else -count)
    return f"{was} -> {now}" if right else ""


def missed(before: Seen | None, after: Seen, button: Item, count: int = 1) -> str:
    """ "+" was pressed 3 times, and the number beside it shows 2 and not 4. Empty if it is right or not known."""
    found = STEP.fullmatch(button.name.strip())
    if not found or before is None or before.window != after.window:
        return ""
    was, now = _number(before, button), _number(after, button)
    want = None if was is None else was + (count if found["up"] else -count)
    return "" if want is None or now is None or now == want else f"the number beside {button.name!r} is {now}, not {want}"


def led_to(one: tuple[Item, int, Seen], two: tuple[Item, int, Seen]) -> bool:
    """Two buttons were pressed. The first one worked if the number beside it changed, or if it brought the second one."""
    (button, count, before), (following, _, after) = one, two
    if before.window != after.window:
        return False
    return bool(stepped(before, after, button, count)) or bool(following.name) \
        and any(same_name(i.name, following.name) for i in after.items) and not any(same_name(i.name, following.name) for i in before.items)


TURNED = re.compile(r"n['’]t\b|\b(?:no|not|never|without|except|disable\w*|hide|mute|stop|block|skip|exclude|unsubscribe|opt|off|all|only)\b", re.I)


def whole_name(items: Iterable[Item], name: str) -> str:
    """ "Newsletter" for the only check box "Send me the newsletter": its whole name. A label like "Do not send ..." means the opposite: then nothing."""
    switches = [i for i in items if i.state in {"on", "off"}]
    if len(name) < 4 or any(same_name(i.name, name) for i in switches):
        return name
    hits = [i.name for i in switches if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", i.name, re.I)]
    return hits[0] if len(hits) == 1 and not TURNED.search(hits[0]) else name


def switched(before: Seen, after: Seen, wanted: Iterable[tuple[str, str]]) -> str:
    """Only switches were set. Their state is the result, if no button such as "Apply" has to follow."""
    if _clean(before, after) is None or any(i.role.endswith("button") and i.role not in CHOICES and COMMITS.search(i.name) for i in after.items):
        return ""
    wanted = list(wanted)
    for name, state in wanted:
        hits = [i for i in after.items if i.state in {"on", "off"} and same_name(i.name, name)]
        if len(hits) != 1 or hits[0].state != state:
            return ""
    return ", ".join(f"{n!r} is {s}" for n, s in wanted)


# An order with a condition, or one that says what not to do: Claude reads the question.
NOT_SIMPLE = re.compile(r"\b(?:not|never|don'?t|doesn'?t|without|before|unless|until|except|but|only|first|ask|check|draft|wait|if|stop|cancel)\b", re.I)
HEAVY = re.compile(r"\b(?:delet\w*|remov\w*|eras\w*|wipe|format|reset|buy|pay\w*|order|purchas\w*|transfer|publish|post|subscri\w*|install\w*|update|upgrade|sign|log|permanent\w*|"
                   r"accept|agree\w*|allow|grant|permi\w*|trust|approve|shar\w+|admin\w*|password|donate|book|reserve|bid|empty|clear|overwrit\w*|replac\w*|discard\w*|lose|lost|"
                   r"shut|restart|disable|all|every\w*|any\w*|undo\w*|cost\w*|charge\w*|not|no|without)\b|[$%]", re.I)
GOES_ON = {"yes", "ok", "okay", "confirm", "continue", "proceed", "apply", "save", "send"}
GOES_BACK = {"no", "cancel", "back", "go back", "close", "not now", "don't save", "keep editing"}
USUAL = set("""are you sure want wants to do does really the a an this that these it its your my now here change changes changed setting settings option options selection
    apply save send confirm continue proceed go on ok okay yes please is be will would like should shall for of in and with question""".split())


def asks_again(before: Seen, after: Seen, pressed: Item, request: str, entered: str = "") -> Item | None:
    """ "Save changes" was pressed, and the page asks "Apply the changes to this team?". The button that says yes, if the question has
    nothing new in it: each word is a usual one, or is in the request or on the pressed button. "To ALL teams?" goes to Claude.
    So does a page where a list stands on something that the request does not name: perhaps "this team" is the wrong one."""
    if before.window != after.window or after.dialogs != before.dialogs + 1 or after.dialogs != 1 or NOT_SIMPLE.search(request):
        return None
    old_items, old_texts = {(i.role, i.name, i.x, i.y) for i in before.items}, {(t.text, t.x, t.y) for t in before.texts}
    buttons = [i for i in after.items if (i.role, i.name, i.x, i.y) not in old_items]
    asked = " ".join(t.text for t in after.texts if (t.text, t.x, t.y) not in old_texts and not any(same_name(t.text, i.name) for i in buttons))
    if len(buttons) != 2 or any(not i.role.endswith("button") or i.state for i in buttons) or not 2 <= len(asked.split()) <= 20:
        return None
    back = [i for i in buttons if i.name.lower().strip(" .") in GOES_BACK]
    on = [i for i in buttons if i not in back and (i.name.lower().strip(" .") in GOES_ON or same_name(i.name, pressed.name))]
    if len(back) != 1 or len(on) != 1:
        return None
    said = f"{asked} {on[0].name}"
    words, known = re.findall(r"[^\W_]+", said.lower()), set(re.findall(r"[^\W_]+", f"{request} {pressed.name}".lower()))
    chosen = [i.state or "?" for i in (*before.items, *after.items) if i.role == "combo box"] + [i.name for i in before.items if i.role == "radio button" and i.state == "on"]
    if any(w not in known for c in chosen for w in re.findall(r"[^\W_]+", c.lower()) or ["?"]):
        return None
    here = set(re.findall(r"[^\W_]+", " ".join([entered, *chosen, *(i.name for i in before.items), *(t.text for t in before.texts)]).lower()))
    if any(w.lower() not in here for w in re.findall(r"(?<=[\w,;:] )[A-Z][^\W_]*|\d+", request) if w != "I"):
        return None  # a name or number of the request is nowhere on the page
    return on[0] if said.isascii() and not HEAVY.search(f"{said} {pressed.name}") and all(w in USUAL or w in known for w in words) else None
