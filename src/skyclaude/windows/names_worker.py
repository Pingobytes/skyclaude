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
RECT, KIND, NAME, ENABLED, OFFSCREEN = 30001, 30003, 30005, 30010, 30022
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
        for p in (RECT, KIND, NAME):
            self.cache.AddProperty(p)
        self.cache.AutomationElementMode = 0  # only the copied values, no live connection

    def read(self, msg):
        began, out = time.monotonic(), []
        found = self.uia.ElementFromHandle(int(msg["id"])).FindAllBuildCache(4, self.wanted, self.cache)  # TreeScope_Descendants
        x0, y0, w0, h0 = msg["buffer"]
        for n in range(min(found.Length, 2 * MAX_ITEMS)):
            e = found.GetElement(n)
            r, name = e.CachedBoundingRectangle, " ".join((e.CachedName or "").split())[:80]
            w, h = r.right - r.left, r.bottom - r.top
            if name and w > 3 and h > 3 and x0 <= r.left + w / 2 < x0 + w0 and y0 <= r.top + h / 2 < y0 + h0:
                out.append([ROLES.get(e.CachedControlType, "button"), name, r.left, r.top, w, h])
                if len(out) >= MAX_ITEMS:
                    break
        return {"n": msg["n"], "items": out, "ms": round((time.monotonic() - began) * 1000)}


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
