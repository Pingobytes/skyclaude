"""Names and places of buttons from the accessibility tree (AT-SPI). Runs in the
system Python (python3-gi, gir1.2-atspi-2.0).

stdin, JSON lines: {"n": id, "pid": P, "title": "...", "client": [x, y, w, h], "buffer": [x, y, w, h]}.
stdout: {"ready": 1}, {"n": id, "items": [[role, name, x, y, w, h, state], ...], "focus": "text", "ms": M,
"texts": [[text, x, y, w, h], ...], "dialogs": N, "typed": [true, ...], "fields": N}; desktop coordinates.
state: "on" or "off" for a check box and the like, the selected option for a drop-down list. A text field can have an empty name.
texts: labels and other fixed text of the window. typed: the question can have "typed": [text, ...], what SkyClaude
typed itself; the answer is only whether it stands in a text field now.

hidden: the part of a web page that is not on the screen, in rows: [[[text], [text, id, role, state], ...], ...];
{"n": id, ..., "list": [x, y], "option": "text"}: gives the keyboard to this closed drop-down list, {"n": id, "option": "Blue", "key": "b"}.
{"n": id, "press": id} presses one of these buttons, {"n": id, "ok": true} or {"n": id, "error": "..."}.

Applications know only the place inside their own window. KWin knows where the
window is. A window is used only if its size fits exactly one KWin window;
kwin-mcp (MIT, github.com/isac322/kwin-mcp) showed that this is the safe way.
Contents of text fields are never passed on.
"""
import itertools
import json
import os
import sys
import time
from collections import OrderedDict

import gi

gi.require_version("Atspi", "2.0")
gi.require_version("Gio", "2.0")
from gi.repository import Atspi, Gio, GLib  # noqa: E402

ROLES = {"push button", "button", "toggle button", "check box", "radio button", "list item", "menu item", "check menu item", "radio menu item",
         "menu", "page tab", "link", "tree item", "combo box", "entry", "push button menu", "switch", "icon", "table cell"}
STATES = {"check box", "switch", "toggle button", "radio button", "check menu item", "radio menu item"}
FIXED = {"static", "label", "heading", "status bar"}  # text that the program shows
LIMIT_S = 0.2
FAR_S = 0.12  # for the part of a web page that is not in the window
BROWSER_WAKES_S = 0.35
MAX_HIDDEN, KEPT = 240, 3000
MAX_ITEMS, MAX_TEXTS, MAX_CHILDREN, MAX_DEPTH = 400, 200, 200, 40


def status(value=None):
    """Read or set the switch that lets applications show their tree."""
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    args = ("org.a11y.Bus", "/org/a11y/bus", "org.freedesktop.DBus.Properties")
    if value is None:
        r = bus.call_sync(*args, "Get", GLib.Variant("(ss)", ("org.a11y.Status", "IsEnabled")), None, 0, 1000, None)
        return bool(r.unpack()[0])
    bus.call_sync(*args, "Set", GLib.Variant("(ssv)", ("org.a11y.Status", "IsEnabled", GLib.Variant("b", value))), None, 0, 1000, None)


focus = [""]  # "text" if a text field has the keyboard, else the role of what has it


def chosen(node):
    """The selected option of a drop-down list of a web page."""
    menu = node.get_child_at_index(0) if node.get_child_count() else None
    for i in range(min(menu.get_child_count(), 60) if menu is not None else 0):
        option = menu.get_child_at_index(i)
        if option is not None and option.get_state_set().contains(Atspi.StateType.SELECTED):
            return " ".join((option.get_name() or "").split())[:40]
    return ""


class Page:
    """What the window shows besides its buttons."""

    def __init__(self, typed=(), far=False):
        self.web = False  # there is a web page, and it has content
        self.bars, self.body = [], None  # (top, bottom) of alerts outside the web page, and of the page
        self.later = [] if far else None  # parts of a web page outside the window; None: not asked
        self.far = []  # their texts
        self.hidden = []  # (node, role, name, x, y, w, h, state) in a web page, maybe outside the window
        self.texts, self.dialogs, self.fields, self.typed = [], 0, 0, {t: False for t in typed}

    def field(self, node, role):
        """A text field: compare it with what we typed. Passwords are not touched."""
        self.fields += 1
        if not self.typed or "password" in role:
            return
        size = Atspi.Text.get_character_count(node)
        caret = Atspi.Text.get_caret_offset(node) if size > 4000 else size
        for t in self.typed:
            has = Atspi.Text.get_text(node, max(0, caret - 4000), min(size, caret + 4000))
            self.typed[t] = self.typed[t] or " ".join(t.split()) in " ".join(has.split())


def over_page(bars, body):
    """A bar of the browser above the page ("You use an unsupported flag") covers nothing and asks nothing about the page."""
    return sum(body is None or top < body[1] and bottom > body[0] for top, bottom in bars)


def walk(node, out, end, page, depth=0, web=False, inside=False, far=False):
    if depth > MAX_DEPTH or len(out) >= MAX_ITEMS or time.monotonic() > end:
        return
    try:
        states = node.get_state_set()
        showing = states.contains(Atspi.StateType.SHOWING)
        if depth and not showing and not far:
            if web and page.later is not None:
                page.later.append((node, depth, inside))  # after everything that you can see
            return
        if not far and states.contains(Atspi.StateType.FOCUSED) and focus[0] != "text":  # Kate also reports a menu button
            focus[0] = "text" if states.contains(Atspi.StateType.EDITABLE) or node.get_role_name() == "terminal" else node.get_role_name()
        role, name = node.get_role_name(), (node.get_name() or "").strip()
        if states.contains(Atspi.StateType.EDITABLE) and not inside:
            inside = True  # what stands in a field is no text of the program
            if not far and node.get_text_iface() is not None:
                page.field(node, role)
        if role in {"dialog", "alert"} and not far:
            if role == "alert" and not web:
                e = node.get_extents(Atspi.CoordType.WINDOW)
                page.bars.append((e.y, e.y + e.height))
            else:
                page.dialogs += 1
        if role in FIXED and name and not inside and len(page.far if far else page.texts) < MAX_TEXTS:
            e = node.get_extents(Atspi.CoordType.WINDOW)
            if e.width > 3 and e.height > 3 and (not (texts := page.far if far else page.texts) or texts[-1][0] != name[:120]):  # a heading and its text
                texts.append([" ".join(name.split())[:120], e.x, e.y, e.width, e.height])
                if web:
                    page.hidden.append((node, "", texts[-1][0], e.x, e.y, e.width, e.height, "", showing))
        if role in {"entry", "combo box"} and not name:
            name = (node.get_attributes() or {}).get("placeholder-text", "") or (node.get_description() or "")
        if role == "document web" and not web:
            e = node.get_extents(Atspi.CoordType.WINDOW)
            page.body = page.body or (e.y, e.y + e.height)
        web = web or role == "document web"
        page.web = page.web or (role == "document web" and node.get_child_count() > 0)
        if role in ROLES and not (web and role == "table cell") and (name or role in {"entry", "combo box"}) and node.get_state_set().contains(Atspi.StateType.ENABLED):
            e = node.get_extents(Atspi.CoordType.WINDOW)
            if e.width > 3 and e.height > 3:
                state = ""
                if role in STATES:
                    state = "on" if node.get_state_set().contains(Atspi.StateType.CHECKED) else "off"
                elif role == "combo box" and web:
                    state = chosen(node)
                name = " ".join(name.split())[:80]
                if not far:
                    out.append([role, name, e.x, e.y, e.width, e.height, state])
                if web:
                    page.hidden.append((node, role, name, e.x, e.y, e.width, e.height, state, showing))
        if role in {"tree table", "terminal", "document text"} or (role == "table" and not web):
            return  # can have thousands of cells
        if role == "combo box" and web:
            if far:
                return
            later, page.later = page.later, None  # the options of a closed list are not a part of the page
            try:
                for i in range(min(node.get_child_count(), MAX_CHILDREN)):
                    if (child := node.get_child_at_index(i)) is not None:
                        walk(child, out, end, page, depth + 1, web, inside)
            finally:
                page.later = later
            return
        for i in range(min(node.get_child_count(), MAX_CHILDREN)):
            child = node.get_child_at_index(i)
            if child is not None:
                walk(child, out, end, page, depth + 1, web, inside, far)
    except GLib.Error:
        return  # it went away


def top(msg):
    """(node of this window, its place on the desktop) or None."""
    desktop, fits = Atspi.get_desktop(0), []
    for i in range(desktop.get_child_count()):
        try:
            app = desktop.get_child_at_index(i)
            if app is None or app.get_process_id() != msg["pid"]:
                continue
            for k in range(app.get_child_count()):
                node = app.get_child_at_index(k)
                if node is None or not node.get_state_set().contains(Atspi.StateType.SHOWING):
                    continue
                node.get_attributes()  # Chrome and Electron show their pages only after this question
                e = node.get_extents(Atspi.CoordType.WINDOW)
                for x, y, w, h in (msg["client"], msg["buffer"]):
                    if abs(e.width - w) <= 2 and abs(e.height - h) <= 2:
                        fits.append((node, x - e.x, y - e.y))
                        break
        except GLib.Error:
            continue
    if len(fits) > 1:
        fits = [f for f in fits if (f[0].get_name() or "") == msg["title"]]
    return fits[0] if len(fits) == 1 else None


awake = set()  # programs that were asked before


def read(msg):
    began = time.monotonic()
    out, found, page = [], top(msg), Page(msg.get("typed", ()), msg.get("far", False))
    focus[0] = ""
    if found is not None:
        node, dx, dy = found
        walk(node, out, began + LIMIT_S, page)
        # A browser builds the list of a new page only after the first question, and before that it has only its own buttons.
        browser = node.get_toolkit_name() in {"Chromium", "Gecko"}
        while (not out or browser and not page.web) and (msg["pid"], msg["title"]) not in awake and time.monotonic() - began < BROWSER_WAKES_S:
            time.sleep(0.015)
            page = Page(msg.get("typed", ()), msg.get("far", False))
            walk(node, out, began + LIMIT_S, page)
        awake.add((msg["pid"], msg["title"]))
        x0, y0, w0, h0 = msg["client"]
        out = [[r, n, x + dx, y + dy, w, h, s] for r, n, x, y, w, h, s in out
               if x0 <= x + dx + w / 2 < x0 + w0 and y0 <= y + dy + h / 2 < y0 + h0]
        page.texts = [[t, x + dx, y + dy, w, h] for t, x, y, w, h in page.texts]
        end = time.monotonic() + FAR_S
        for far, depth, inside in page.later or ():
            walk(far, out, end, page, depth, True, inside, True)
        seen, rest = [], []
        for h in page.hidden:
            (seen if h[8] and y0 <= h[4] + dy + h[6] / 2 < y0 + h0 else rest).append(h[:8])
        hidden = rows(rest)
        shown = rows(seen, False) if hidden else []  # a table in one piece is easier to compare
    else:
        hidden, shown = [], []
    return {"n": msg["n"], "items": out, "focus": focus[0], "texts": page.texts, "dialogs": page.dialogs + over_page(page.bars, page.body), "fields": page.fields,
            "typed": list(page.typed.values()), "hidden": hidden, "shown": shown, "far": [[t, x, y, w, h] for t, x, y, w, h in page.far] if page.later is not None else None, "ms": round((time.monotonic() - began) * 1000)}


kept = OrderedDict()  # id -> (node, role, name, the texts of its row)
ids = {}
count = itertools.count(1)


def rows(found, numbers=True):
    """Texts and buttons of the same height stand in one row, as on the page."""
    lines = []
    for h in sorted(found[:MAX_HIDDEN], key=lambda h: h[4] + h[6] / 2):
        middle = h[4] + h[6] / 2
        if lines and middle - lines[-1][0] < 9:
            lines[-1][1].append(h)
        else:
            lines.append((middle, [h]))
    out = []
    for _, line in lines:
        line.sort(key=lambda h: h[3])
        names, row = [(h[0], h[2]) for h in line if not h[1]][:8], []
        own = {h[2] for h in line if h[1]}
        for node, role, name, *_, state in line:
            if not role:
                if name not in own:  # the label of a button is also a text
                    row.append([name])
                continue
            if not numbers:
                row.append([name, 0, role, state])
                continue
            n = ids.get(node)
            if n is None:
                n = ids[node] = next(count)
            kept[n] = (node, role, name, names)
            kept.move_to_end(n)
            row.append([name, n, role, state])
        if row:
            out.append(row)
    while len(kept) > KEPT:
        _, (node, *_) = kept.popitem(last=False)
        ids.pop(node, None)
    return out


def ready_list(msg):
    """Give the keyboard to a closed drop-down list of a web page, if one letter is enough to choose the option.

    More letters would choose other options on the way, and the page would react to each of them."""
    (x, y), want, found, page = msg["list"], msg["option"].casefold(), top(msg), Page()
    if found is None:
        return {"error": "window"}
    node, dx, dy = found
    walk(node, [], time.monotonic() + LIMIT_S, page)
    here = [h for h in page.hidden if h[1] == "combo box" and h[8] and h[3] <= x - dx < h[3] + h[5] and h[4] <= y - dy < h[4] + h[6]]
    menu = here[0][0].get_child_at_index(0) if len(here) == 1 and here[0][0].get_child_count() else None
    options = [title(menu.get_child_at_index(i)) for i in range(min(menu.get_child_count(), 60))] if menu is not None else []
    hits = [o for o in options if o.casefold() == want] or [o for o in options if o.casefold().startswith(want)]
    if len(hits) != 1 or not hits[0][:1].isalnum() or not hits[0][:1].isascii() or sum(o[:1].casefold() == hits[0][:1].casefold() for o in options) != 1:
        return {"error": "option"}
    if hits[0] == here[0][7]:
        return {"option": hits[0], "key": ""}
    return {"option": hits[0], "key": hits[0][0].lower()} if here[0][0].grab_focus() else {"error": "focus"}


def title(node):
    return " ".join((node.get_name() or "").split())


def press(n, called):
    """Press a button that is not on the screen. Only if it and its row are still the same: lists use their rows again."""
    if n not in kept:
        return "this number is not known"
    node, role, name, row = kept[n]
    if name != called:
        return "the list is old"  # this program was started again and counts from 1
    if node.get_role_name() != role or not node.get_state_set().contains(Atspi.StateType.ENABLED) \
            or (title(node) and title(node)[:80] != name) or any(title(t)[:120] != was for t, was in row):
        return "it is another button now"
    node.scroll_to(Atspi.ScrollType.ANYWHERE)  # you see what happens
    if role in {"entry", "combo box"}:
        return "" if node.grab_focus() else "it does not take the keyboard"
    actions = [(node.get_action_name(i) or "").lower() for i in range(node.get_n_actions())]
    for good in ("press", "click", "jump", "activate", "toggle", "check", "uncheck", "select", "open"):
        if good in actions:
            return "" if node.do_action(actions.index(good)) else "the program refused it"
    return "it has no press action"


def main():
    Atspi.init()
    Atspi.set_timeout(120, 250)  # an application that hangs must not hang us
    was = True
    try:
        was = status()
        if not was:
            status(True)
    except GLib.Error:
        pass
    try:
        os.write(1, b'{"ready": 1}\n')
        for line in sys.stdin:
            msg = json.loads(line)
            try:
                if "press" in msg:
                    why = press(msg["press"], msg["name"])
                    reply = {"n": msg["n"], **({"error": why} if why else {"ok": True})}
                elif "list" in msg:
                    reply = {"n": msg["n"], **ready_list(msg)}
                else:
                    reply = read(msg)
            except Exception as exc:
                reply = {"n": msg["n"], "items": [], "error": str(exc)[:200]}
            os.write(1, json.dumps(reply).encode() + b"\n")
    except BrokenPipeError:
        pass
    finally:
        if not was:
            try:
                status(False)  # as you had it
            except GLib.Error:
                pass


if __name__ == "__main__":
    main()
