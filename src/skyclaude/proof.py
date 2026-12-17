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


def led_to(one: tuple[Item, int, Seen], two: tuple[Item, int, Seen]) -> bool:
    """Two buttons were pressed. The first one worked if the number beside it changed, or if it brought the second one."""
    (button, count, before), (following, _, after) = one, two
    if before.window != after.window:
        return False
    return bool(stepped(before, after, button, count)) or bool(following.name) \
        and any(same_name(i.name, following.name) for i in after.items) and not any(same_name(i.name, following.name) for i in before.items)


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
