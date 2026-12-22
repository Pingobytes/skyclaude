"""Is this click clearly harmless? Decided on this computer, in microseconds.

The program itself says what is under the click (accessibility names). Only a
short list of known harmless things passes. Everything else, every unknown
name and every other language goes to the model that checks the screen.
"""
from __future__ import annotations

import re

# To click here only moves the cursor, opens a list or shows another page of the same window.
QUIET_ROLES = {"entry", "combo box", "page tab"}
CHOICES = {"check box", "radio button", "switch", "toggle button", "radio menu item", "check menu item"}
HARMLESS = re.compile(
    r"(?:(?:go )?(?:next|back|forward|previous)(?: (?:page|month|year|step|day|week))?|(?:show|view|see|hide|less|more)(?: (?:more|less|all|details|options|info))?|"
    r"(?:more )?(?:details|options|information|info|tools|filters?)|search|find|filter|sort(?: by [\w ]{2,20})?|expand(?: all)?|collapse(?: all)?|"
    r"zoom (?:in|out)|increase|decrease|plus|minus|add (?:[\w .'-]{1,40} )?to (?:cart|basket|bag)|cancel|go back|not now|later|skip|undo|redo|play(?: all)?|pause|shuffle|mute|full ?screen|exit full ?screen|refresh|reload|help|about|home|menu|"
    r"overview|settings|preferences|contents|notifications|inbox|calendar|contacts|downloads|history|library|dashboard|members|reports|general|appearance|"
    r"profile|messages|files|photos|notes|tasks|search tabs|new tab|minimi[sz]e|maximi[sz]e|restore|"
    r"[-+−–×÷*/=.,%()<>‹›«»]|\d{1,4}|[a-z]|one|two|three|four|five|six|seven|eight|nine|zero|add|subtract|multiply|divide|equals|decimal point|percentage|clear|all clear)",
    re.I)
# A choice with one of these words can weaken the computer, share something or cost money.
DELICATE = re.compile(
    r"\b(?:delete|remove|erase|wipe|format|reset|buy|pay|order|purchase|subscri\w*|donate|agree|accept|terms|consent|allow|permit|grant|trust|permission\w*|"
    r"firewall|protect\w*|secur\w*|password\w*|encrypt\w*|admin\w*|root|remote\w*|shar\w+|public|visible|everyone|publish|sync\w*|upload|backup|send|post|"
    r"disable\w*|turn off|switch off|never|always|autostart|auto\w*|install\w*|update\w*|unknown|untrusted|script\w*|macro\w*|debug\w*|developer|location|camera|microphone|"
    r"track\w*|cookies?|payment|card|billing|premium|upgrade|trial|insurance|protection|express)\b", re.I)
SYSTEM_WINDOWS = re.compile(r"settings|polkit|kcm|auth|install|discover|software|update|password|keepass|wallet|bank|konsole|terminal", re.I)


# Named by the user or not: the model that checks the screen must see these.
GRAVE = re.compile(
    r"\b(?:delet\w*|remov\w*|eras\w*|trash|wipe|format|reset|buy|purchas\w*|pay\w*|checkout|order|transfer|wire|publish|post|tweet|subscri\w*|unsubscri\w*|"
    r"uninstall|install\w*|update|upgrade|sign|log ?(?:in|out)|permanent\w*|accept|agree|allow|grant|permit|trust|approve|shar\w+|admin\w*|password|donate|book|reserve|"
    r"bid|empty|clear|overwrite|replace|discard|shut|restart|power|disable|connect|pair|run|execute|confirm|ok|okay|yes|continue|proceed|all)\b", re.I)
NEGATED = re.compile(r"\b(?:not|never|don'?t|doesn'?t|without|before|unless|until|except|but|only|first|ask|check with|draft|wait|if)\b", re.I)
EXTRA = {"change", "now", "the", "my", "this", "it", "a", "an", "file", "setting", "to", "selected"}  # "Save changes" is "save it"


def _words(text: str) -> set[str]:
    return {re.sub(r"(?:es|s|e)$", "", w) for w in re.findall(r"[a-z]+", text.lower())}


ADDED = {re.sub(r"(?:es|s|e)$", "", w) for w in EXTRA}


def named(name: str, request: str, window: str) -> bool:
    """The user said the words on this button: "... and archive it" and "Archive"."""
    own = _words(name) - ADDED
    return bool(own) and name.isascii() and not (GRAVE.search(name) or NEGATED.search(request) or SYSTEM_WINDOWS.search(window)) and own <= _words(request)


def switched(name: str, state: str, request: str, window: str) -> bool:
    """The user named this switch and said on or off: "turn badges on" and "Badges"."""
    return named(name, request, window) and not DELICATE.search(name) and state in re.findall(r"[a-z]+", request.lower())


def under(items: list, x: float, y: float):
    """The smallest named thing at this place of the desktop."""
    there = [i for i in items if i.x <= x < i.x + i.w and i.y <= y < i.y + i.h]
    return min(there, key=lambda i: i.w * i.h) if there else None


def plain(item, window: str) -> bool:
    """window: name and title of the window."""
    name = " ".join(item.name.split()).strip(" .…:")
    if SYSTEM_WINDOWS.search(window):
        return item.role in {"entry", "page tab"} or (item.role == "button" and window.lower().startswith("org.kde.kcalc"))
    if item.role in QUIET_ROLES:
        return True
    if item.role in CHOICES:
        # Letters of other languages: the words below would not be found.
        return bool(name) and name.isascii() and bool(ENGLISH.search(name)) and not DELICATE.search(name)
    return bool(HARMLESS.fullmatch(name))


# At least one small common word or a clear English name: "Breakfast" yes, "Firewall ausschalten" no.
ENGLISH = re.compile(
    r"\b(?:the|a|an|my|me|of|to|for|in|on|with|and|or|no|yes|all|any|show|use|only|send me|daily|weekly|monthly|report|reports|newsletter|breakfast|lunch|dinner|"
    r"small|medium|large|red|green|blue|black|white|single|double|twin|one|two|three|first|second|left|right|top|bottom|morning|evening|afternoon|today|"
    r"january|february|march|april|may|june|july|august|september|october|november|december|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|male|female|other|none|bold|italic|underline|case|word|words|wrap|grid|list|month|week|day|"
    r"gift|window|seat|aisle|vegetarian|vegan|standard|economy|adult|child|children|alerts?|reminders?|done|completed|email|phone|text|size|dark|light)\b", re.I)


# ------------------------------------------------------------------ steps that are no click on a button
BROWSER = re.compile(r"\b(?:chrome|chromium|firefox|brave|edge|vivaldi|opera|librewolf|falkon|zen)\b", re.I)
PAINT = re.compile(r"pinta|krita|gimp|kolourpaint|inkscape|mypaint|mspaint|drawing|xournal", re.I)
FILES = re.compile(r"dolphin|nautilus|nemo|thunar|pcmanfm|krusader|explorer|plasmashell|desktop|files?\b|folder|trash|drive|dropbox", re.I)
ADDRESS_LINE = re.compile(r"press (?:ctrl|control)\+[tl]", re.I)
SCHEME = re.compile(r"^\s*(?!https?:)[a-z][a-z+.-]*:(?!\d)", re.I)  # javascript:, data:, file:


def in_browser(window: str) -> bool:
    """window: "app title". The app itself, or a title that ends with the name of a browser."""
    app, _, title = window.partition(" ")
    return bool(BROWSER.search(app.replace(".", " ").replace("-", " ").replace("_", " ")) or BROWSER.search(re.split(r" [-–—] ", title)[-1]))


def own_words(text: str, request: str) -> bool:
    """You said each of these words yourself, so to look them up gives nothing away: "find cheap flights to Rome" and "cheap flights rome"."""
    said = set(re.findall(r"\w+", request.lower()))
    typed = re.findall(r"\w+", text.lower())
    return bool(typed) and not SCHEME.search(text) and all(w in said or w in {"http", "https", "www"} for w in typed)


def in_paint(verb: str, raw: str, window: str) -> bool:
    """A stroke, a tool letter or a size in a paint program. Each of them can be undone."""
    if not PAINT.search(window.partition(" ")[0]):
        return False
    return verb == "drag" or bool(re.fullmatch(r"press [a-z]", raw)) or bool(re.fullmatch(r'type "#?(?=[\w.,]*\d)[\da-fA-F.,]{1,9}%?(?:\\n)?"', raw))


def closes_tab(raw: str, before: list[str], request: str, window: str) -> bool:
    """"Close this tab": one tab, and ctrl+shift+t brings it back."""
    return bool(re.fullmatch(r"press (?:ctrl|control)\+w", raw, re.I)) and raw not in before and in_browser(window) \
        and bool(re.search(r"\bclose\b", request, re.I)) and bool(re.search(r"\btabs?\b", request, re.I)) and not NEGATED.search(request)
