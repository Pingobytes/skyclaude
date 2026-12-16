"""Find and start installed apps on Windows. No shell, no arguments.

The list is the one of the Start menu (the folder "shell:AppsFolder"), so it
has store apps and normal programs.
"""
from __future__ import annotations

import ctypes as C
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from ..linux import apps as base
from ..linux.apps import link, search, website, words
from . import desk

JUNK = re.compile(r"\buninstall|\breadme\b|\bdocumentation\b|\brelease notes\b|\bwebsite\b|\bhelp$", re.I)
KINDS = {"browser": "https", "web browser": "https", "internet browser": "https", "internet": "https", "web": "https",
         "email": "mailto", "mail": "mailto", "emails": "mailto", "inbox": "mailto"}
NAMED = {"files": "microsoft.windows.explorer", "file manager": "microsoft.windows.explorer", "file explorer": "microsoft.windows.explorer",
         "explorer": "microsoft.windows.explorer", "settings": "windows.immersivecontrolpanel_cw5n1h2txyewy!microsoft.windows.immersivecontrolpanel",
         "system settings": "windows.immersivecontrolpanel_cw5n1h2txyewy!microsoft.windows.immersivecontrolpanel",
         "text editor": "microsoft.windowsnotepad_8wekyb3d8bbwe!app", "terminal": "microsoft.windowsterminal_8wekyb3d8bbwe!app"}
FOLDERS = {"downloads": "374DE290-123F-4565-9164-39C4925E467B", "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
           "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB", "music": "4BD8D571-6D19-48D3-BE97-422220080E43",
           "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC", "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641"}


@dataclass
class App(base.App):  # path: the AppUserModelID
    target: str = ""  # the program file, if it has one


def start_menu() -> list[tuple[str, str, str]]:
    """[(name, id, program file)]"""
    import comtypes
    import comtypes.client

    comtypes.CoInitialize()
    items = comtypes.client.CreateObject("Shell.Application", dynamic=True).NameSpace("shell:AppsFolder").Items()
    out = []
    for n in range(items.Count):
        i = items.Item(n)
        out.append((str(i.Name), str(i.Path), str(i.ExtendedProperty("System.Link.TargetParsingPath") or "")))
    return out


def make(name: str, aumid: str, target: str) -> App:
    stem = PureWindowsPath(target).stem if target else ""
    short = re.sub(r"^(?:microsoft|google|mozilla|windows)\s+|\s+\d+(?:\.\d+)*$", "", name, flags=re.I)
    exact = {" ".join(words(n)) for n in (name, short, stem)} - {""}
    return App(name, aumid, frozenset(exact), frozenset(words(name)), target)


class AppIndex(base.AppIndex):
    def __init__(self, items: list[tuple[str, str, str]] | None = None):
        self.apps = [make(*i) for i in (start_menu() if items is None else items)
                     if i[0] and not JUNK.search(i[0]) and not re.match(r"https?:", i[1]) and not re.search(r"\.(?:url|txt|html?|chm|pdf)$", i[2], re.I)]
        desk.names.update({a.path.lower(): a.name for a in self.apps})

    def usual(self, name: str) -> App | None:
        if name in NAMED:
            return next((a for a in self.apps if a.path.lower() == NAMED[name]), None)
        if name not in KINDS:
            return None
        program = _program_for(KINDS[name]).lower()
        if not program:
            return None
        return next((a for a in self.apps if program in (a.target.lower(), a.path.lower())), None) or next(
            (a for a in self.apps if a.target and PureWindowsPath(a.target).name.lower() == PureWindowsPath(program).name), None)


def _program_for(protocol: str) -> str:
    """Program file, or id of the store app, that opens https or mailto links."""
    shlwapi = C.WinDLL("shlwapi")
    for what in (2, 21):  # ASSOCSTR_EXECUTABLE, ASSOCSTR_APPID
        buf, n = C.create_unicode_buffer(1024), C.c_ulong(1024)
        if shlwapi.AssocQueryStringW(0x1000, what, protocol, None, buf, C.byref(n)) == 0 and buf.value \
                and "openwith" not in buf.value.lower():
            return buf.value
    return ""


def _same(w: dict, app: App) -> bool:
    return bool((w.get("aumid") and w["aumid"].lower() == app.path.lower()) or (app.target and w.get("path", "").lower() == app.target.lower())
                or app.name.lower() == w["app"].lower() or w["cls"].lower() in app.exact)


def window_of(app: App | None, text: str, windows: list[dict]) -> dict | None:
    """The topmost open window of this app."""
    name = " ".join(words(text))
    for w in windows:
        if text.strip().lower() == w["app"].lower() or (app is not None and _same(w, app)) \
                or (name and name in {w["app"].lower(), w["cls"].lower()}):
            return w
    return None


def _bring(before: set[str], app: App | None) -> None:
    """Windows can open a program behind the others if we are not the program in front."""
    end = time.monotonic() + 6
    while time.monotonic() < end:
        time.sleep(0.05)
        new = [w for w in desk.windows() if w["id"] not in before and not w["minimized"] and (app is None or _same(w, app))]
        if new:
            if not any(w["active"] for w in new):
                try:
                    desk.window_action(new[0]["id"], "focus")
                except RuntimeError:
                    continue  # try again until the time is over
            return


def _start(target: str, app: App | None) -> None:
    before = {w["id"] for w in desk.windows()}
    os.startfile(target)  # type: ignore[attr-defined]
    threading.Thread(target=_bring, args=(before, app), name="skyclaude-bring").start()


def launch(app: App) -> None:
    _start("shell:AppsFolder\\" + app.path, app)


def folder(text: str) -> str | None:
    w = [x for x in words(text) if x not in {"folder", "directory"}]
    if w == ["home"]:
        return str(Path.home())
    if len(w) != 1 or w[0] not in FOLDERS:
        return None
    from uuid import UUID

    p, shell, ole = C.c_void_p(), C.WinDLL("shell32"), C.WinDLL("ole32")
    ole.CoTaskMemFree.argtypes = [C.c_void_p]
    shell.SHGetKnownFolderPath.argtypes = [C.c_char_p, C.c_ulong, C.c_void_p, C.POINTER(C.c_void_p)]
    if shell.SHGetKnownFolderPath(UUID(FOLDERS[w[0]]).bytes_le, 0, None, C.byref(p)):
        return None
    try:
        return C.wstring_at(p)
    finally:
        ole.CoTaskMemFree(p)


def open_target(target: str) -> None:
    """A folder path or an https address made by folder(), website(), search() or link()."""
    if not re.match(r"https?://", target) and not os.path.isdir(target):
        raise ValueError(f"not a folder or web address: {target!r}")
    _start(target, None)


__all__ = ["App", "AppIndex", "folder", "launch", "link", "open_target", "search", "website", "window_of", "words"]
