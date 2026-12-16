"""Names and places of buttons through UI Automation. Same protocol as linux/names_worker.py,
with "id" = the window. Contents of text fields are never read, only names."""
import ctypes
import json
import os
import sys
import time

ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
import comtypes.client  # noqa: E402

comtypes.client.gen_dir = None  # keep the generated module in memory only
comtypes.client.GetModule("UIAutomationCore.dll")
from comtypes.gen import UIAutomationClient as U  # noqa: E402

ROLES = {50000: "button", 50002: "check box", 50013: "radio button", 50007: "list item", 50011: "menu item", 50019: "page tab", 50005: "link",
         50024: "tree item", 50003: "combo box", 50004: "entry", 50031: "push button menu", 50029: "table cell"}
RECT, KIND, NAME, ENABLED, OFFSCREEN, HELP, CLASS = 30001, 30003, 30005, 30010, 30022, 30013, 30012
TOGGLES, TOGGLED, SELECTED, HAS_VALUE, READ_ONLY = 30041, 30086, 30079, 30043, 30046
EDIT, DOCUMENT = 50004, 50030
WRITERS = ("RichEdit", "_WwG", "Scintilla", "TermControl", "ConsoleWindowClass")  # text fields that do not say that they are one
MAX_ITEMS = 400


class Reader:
    def __init__(self):
        self.uia = uia = comtypes.client.CreateObject("{e22ad333-b25f-460c-83d0-0581107395c9}", interface=U.IUIAutomation)  # CUIAutomation8
        try:
            two = uia.QueryInterface(U.IUIAutomation2)
            two.ConnectionTimeout, two.TransactionTimeout = 500, 1200  # an application that hangs must not hang us
        except (comtypes.COMError, AttributeError):
            pass
        kinds = [uia.CreatePropertyCondition(KIND, k) for k in ROLES]
        any_kind = kinds[0]
        for k in kinds[1:]:
            any_kind = uia.CreateOrCondition(any_kind, k)
        seen = uia.CreateAndCondition(uia.CreatePropertyCondition(ENABLED, True), uia.CreatePropertyCondition(OFFSCREEN, False))
        self.wanted = uia.CreateAndCondition(any_kind, seen)
        self.cache = uia.CreateCacheRequest()
        for p in (RECT, KIND, NAME, HELP, TOGGLES, TOGGLED, SELECTED):
            self.cache.AddProperty(p)
        self.keyboard = uia.CreateCacheRequest()
        for p in (KIND, CLASS, HAS_VALUE, READ_ONLY):
            self.keyboard.AddProperty(p)
        self.keyboard.AutomationElementMode = 0
        self.cache.AutomationElementMode = 0  # only the copied values, no live connection

    def focus(self):
        """"text" if a text field has the keyboard. Its text is not read."""
        try:
            e = self.uia.GetFocusedElementBuildCache(self.keyboard)
            kind, cls = e.CachedControlType, e.CachedClassName or ""
            field = kind == EDIT or (kind == DOCUMENT and e.GetCachedPropertyValue(HAS_VALUE))
            return "text" if cls.startswith(WRITERS) or (field and not e.GetCachedPropertyValue(READ_ONLY)) else "other"
        except (comtypes.COMError, ValueError):
            return ""

    @staticmethod
    def state(e, kind):
        if kind == 50013:
            return "on" if e.GetCachedPropertyValue(SELECTED) else "off"
        if kind == 50002 or e.GetCachedPropertyValue(TOGGLES):
            return "on" if e.GetCachedPropertyValue(TOGGLED) == 1 else "off"
        return ""

    def read(self, msg):
        began, out = time.monotonic(), []
        found = self.uia.ElementFromHandle(int(msg["id"])).FindAllBuildCache(4, self.wanted, self.cache)  # TreeScope_Descendants
        x0, y0, w0, h0 = msg["buffer"]
        for n in range(min(found.Length, 2 * MAX_ITEMS)):
            e = found.GetElement(n)
            kind = e.CachedControlType
            r, name = e.CachedBoundingRectangle, " ".join((e.CachedName or (kind in {50003, EDIT} and e.CachedHelpText) or "").split())[:80]
            w, h = r.right - r.left, r.bottom - r.top
            if (name or kind in {50003, EDIT}) and w > 3 and h > 3 and x0 <= r.left + w / 2 < x0 + w0 and y0 <= r.top + h / 2 < y0 + h0:
                state = self.state(e, kind)
                out.append(["toggle button" if state and kind == 50000 else ROLES.get(kind, "button"), name, r.left, r.top, w, h, state])
                if len(out) >= MAX_ITEMS:
                    break
        return {"n": msg["n"], "items": out, "focus": self.focus(), "ms": round((time.monotonic() - began) * 1000)}


def main():
    reader = Reader()
    os.write(1, b'{"ready": 1}\n')
    for line in sys.stdin:
        msg = json.loads(line)
        try:
            reply = reader.read(msg)
        except Exception as exc:
            reply = {"n": msg["n"], "items": [], "error": str(exc)[:200]}
        try:
            os.write(1, json.dumps(reply).encode() + b"\n")
        except OSError:
            return


if __name__ == "__main__":
    main()
