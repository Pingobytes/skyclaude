"""Names and places of buttons from the accessibility tree (AT-SPI). Runs in the
system Python (python3-gi, gir1.2-atspi-2.0).

stdin, JSON lines: {"n": id, "pid": P, "title": "...", "client": [x, y, w, h], "buffer": [x, y, w, h]}.
stdout: {"ready": 1}, {"n": id, "items": [[role, name, x, y, w, h, state], ...], "focus": "text", "ms": M,
"texts": [[text, x, y, w, h], ...], "dialogs": N, "typed": [true, ...], "fields": N}; desktop coordinates.
state: "on" or "off" for a check box and the like, the selected option for a drop-down list. A text field can have an empty name.
texts: labels and other fixed text of the window. typed: the question can have "typed": [text, ...], what SkyClaude
typed itself; the answer is only whether it stands in a text field now.

Applications know only the place inside their own window. KWin knows where the
window is. A window is used only if its size fits exactly one KWin window;
kwin-mcp (MIT, github.com/isac322/kwin-mcp) showed that this is the safe way.
Contents of text fields are never passed on.
"""
import json
import os
import sys
import time

import gi

gi.require_version("Atspi", "2.0")
gi.require_version("Gio", "2.0")
from gi.repository import Atspi, Gio, GLib  # noqa: E402

ROLES = {"push button", "button", "toggle button", "check box", "radio button", "list item", "menu item", "check menu item", "radio menu item",
         "menu", "page tab", "link", "tree item", "combo box", "entry", "push button menu", "switch", "icon", "table cell"}
STATES = {"check box", "switch", "toggle button", "radio button", "check menu item", "radio menu item"}
FIXED = {"static", "label", "heading", "status bar"}  # text that the program shows
LIMIT_S = 0.4
BROWSER_WAKES_S = 0.35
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

    def __init__(self, typed=()):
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


def walk(node, out, end, page, depth=0, web=False, inside=False):
    if depth > MAX_DEPTH or len(out) >= MAX_ITEMS or time.monotonic() > end:
        return
    try:
        states = node.get_state_set()
        if depth and not states.contains(Atspi.StateType.SHOWING):
            return
        if states.contains(Atspi.StateType.FOCUSED) and focus[0] != "text":  # Kate also reports a menu button
            focus[0] = "text" if states.contains(Atspi.StateType.EDITABLE) or node.get_role_name() == "terminal" else node.get_role_name()
        role, name = node.get_role_name(), (node.get_name() or "").strip()
        if states.contains(Atspi.StateType.EDITABLE) and not inside:
            inside = True  # what stands in a field is no text of the program
            if node.get_text_iface() is not None:
                page.field(node, role)
        if role in {"dialog", "alert"}:
            page.dialogs += 1
        if role in FIXED and name and not inside and len(page.texts) < MAX_TEXTS:
            e = node.get_extents(Atspi.CoordType.WINDOW)
            if e.width > 3 and e.height > 3 and (not page.texts or page.texts[-1][0] != name[:120]):  # a heading and its text
                page.texts.append([" ".join(name.split())[:120], e.x, e.y, e.width, e.height])
        if role in {"entry", "combo box"} and not name:
            name = (node.get_attributes() or {}).get("placeholder-text", "") or (node.get_description() or "")
        web = web or role == "document web"
        if role in ROLES and not (web and role == "table cell") and (name or role in {"entry", "combo box"}) and node.get_state_set().contains(Atspi.StateType.ENABLED):
            e = node.get_extents(Atspi.CoordType.WINDOW)
            if e.width > 3 and e.height > 3:
                state = ""
                if role in STATES:
                    state = "on" if node.get_state_set().contains(Atspi.StateType.CHECKED) else "off"
                elif role == "combo box" and web:
                    state = chosen(node)
                out.append([role, " ".join(name.split())[:80], e.x, e.y, e.width, e.height, state])
        if role in {"tree table", "terminal", "document text"} or (role == "table" and not web):
            return  # can have thousands of cells
        for i in range(min(node.get_child_count(), MAX_CHILDREN)):
            child = node.get_child_at_index(i)
            if child is not None:
                walk(child, out, end, page, depth + 1, web, inside)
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
    out, found, page = [], top(msg), Page(msg.get("typed", ()))
    focus[0] = ""
    if found is not None:
        node, dx, dy = found
        walk(node, out, began + LIMIT_S, page)
        while not out and msg["pid"] not in awake and time.monotonic() - began < BROWSER_WAKES_S:
            time.sleep(0.03)
            page = Page(msg.get("typed", ()))
            walk(node, out, began + LIMIT_S, page)
        awake.add(msg["pid"])
        x0, y0, w0, h0 = msg["client"]
        out = [[r, n, x + dx, y + dy, w, h, s] for r, n, x, y, w, h, s in out
               if x0 <= x + dx + w / 2 < x0 + w0 and y0 <= y + dy + h / 2 < y0 + h0]
        page.texts = [[t, x + dx, y + dy, w, h] for t, x, y, w, h in page.texts]
    return {"n": msg["n"], "items": out, "focus": focus[0], "texts": page.texts, "dialogs": page.dialogs, "fields": page.fields,
            "typed": list(page.typed.values()), "ms": round((time.monotonic() - began) * 1000)}


def main():
    Atspi.init()
    Atspi.set_timeout(250, 500)  # an application that hangs must not hang us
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
