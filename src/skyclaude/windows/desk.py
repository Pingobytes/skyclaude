"""Monitors, pointer and windows through user32. Same functions as linux/kwin.py."""
from __future__ import annotations

import ctypes as C
import os
import sys
import threading
import time
from ctypes import wintypes as W
from pathlib import PureWindowsPath

from ..linux.kwin import TILES, WINDOW_ACTIONS
from ..types import DisplayGeometry

TAG = 0x05C7D1FE  # marks our own input events
SHELL = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}  # desktop and task bar
MENUS = {"startmenuexperiencehost", "searchhost", "searchapp"}
names: dict[str, str] = {}  # AppUserModelID -> name in the Start menu (apps.py fills it)
_about: dict[str, str] = {}  # path of a program -> its description
_lock = threading.Lock()


class MONITORINFO(C.Structure):
    _fields_ = [("cbSize", W.DWORD), ("rcMonitor", W.RECT), ("rcWork", W.RECT), ("dwFlags", W.DWORD)]


class PROCESSENTRY(C.Structure):
    _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("pid", W.DWORD), ("heap", C.c_size_t), ("module", W.DWORD), ("threads", W.DWORD),
                ("parent", W.DWORD), ("pri", W.LONG), ("flags", W.DWORD), ("exe", W.WCHAR * 260)]


def _load():
    u, k, dwm, shcore, ver = (C.WinDLL(n, use_last_error=True) for n in ("user32", "kernel32", "dwmapi", "shcore", "version"))
    P = C.POINTER
    for f, res, *args in (
        (u.GetForegroundWindow, W.HWND), (u.GetWindowTextW, C.c_int, W.HWND, W.LPWSTR, C.c_int),
        (u.GetClassNameW, C.c_int, W.HWND, W.LPWSTR, C.c_int), (u.GetWindowThreadProcessId, W.DWORD, W.HWND, P(W.DWORD)),
        (u.IsWindowVisible, W.BOOL, W.HWND), (u.IsWindow, W.BOOL, W.HWND), (u.IsIconic, W.BOOL, W.HWND), (u.GetWindow, W.HWND, W.HWND, W.UINT),
        (u.GetWindowLongW, W.LONG, W.HWND, C.c_int), (u.GetWindowRect, W.BOOL, W.HWND, P(W.RECT)), (u.GetClientRect, W.BOOL, W.HWND, P(W.RECT)),
        (u.ClientToScreen, W.BOOL, W.HWND, P(W.POINT)), (u.GetAncestor, W.HWND, W.HWND, W.UINT), (u.WindowFromPoint, W.HWND, W.POINT),
        (u.FindWindowW, W.HWND, W.LPCWSTR, W.LPCWSTR), (u.FindWindowExW, W.HWND, W.HWND, W.HWND, W.LPCWSTR, W.LPCWSTR), (u.ShowWindow, W.BOOL, W.HWND, C.c_int),
        (u.SetForegroundWindow, W.BOOL, W.HWND), (u.BringWindowToTop, W.BOOL, W.HWND), (u.AttachThreadInput, W.BOOL, W.DWORD, W.DWORD, W.BOOL),
        (u.SetWindowPos, W.BOOL, W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT),
        (u.MonitorFromWindow, W.HMONITOR, W.HWND, W.DWORD), (u.GetMonitorInfoW, W.BOOL, W.HMONITOR, P(MONITORINFO)),
        (u.GetKeyboardLayout, W.HKL, W.DWORD), (u.VkKeyScanExW, C.c_short, W.WCHAR, W.HKL), (u.MapVirtualKeyExW, W.UINT, W.UINT, W.UINT, W.HKL),
        (u.OpenInputDesktop, W.HANDLE, W.DWORD, W.BOOL, W.DWORD), (u.CloseDesktop, W.BOOL, W.HANDLE),
        (u.GetUserObjectInformationW, W.BOOL, W.HANDLE, C.c_int, C.c_void_p, W.DWORD, P(W.DWORD)),
        (k.OpenProcess, W.HANDLE, W.DWORD, W.BOOL, W.DWORD), (k.CloseHandle, W.BOOL, W.HANDLE), (k.GetCurrentThreadId, W.DWORD),
        (k.QueryFullProcessImageNameW, W.BOOL, W.HANDLE, W.DWORD, W.LPWSTR, P(W.DWORD)),
        (k.GetApplicationUserModelId, W.LONG, W.HANDLE, P(W.UINT), W.LPWSTR),
        (k.CreateToolhelp32Snapshot, W.HANDLE, W.DWORD, W.DWORD),
        (k.Process32FirstW, W.BOOL, W.HANDLE, P(PROCESSENTRY)), (k.Process32NextW, W.BOOL, W.HANDLE, P(PROCESSENTRY)),
        (dwm.DwmGetWindowAttribute, W.LONG, W.HWND, W.DWORD, C.c_void_p, W.DWORD),
        (shcore.GetDpiForMonitor, W.LONG, W.HMONITOR, C.c_int, P(W.UINT), P(W.UINT)),
        (ver.GetFileVersionInfoSizeW, W.DWORD, W.LPCWSTR, P(W.DWORD)), (ver.GetFileVersionInfoW, W.BOOL, W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p),
        (ver.VerQueryValueW, W.BOOL, C.c_void_p, W.LPCWSTR, P(C.c_void_p), P(W.UINT)),
    ):
        f.restype, f.argtypes = res, args
    return u, k, dwm, shcore, ver


if sys.platform == "win32":
    user, kernel, dwm, shcore, version = _load()
    ENUM_WINDOWS = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    ENUM_MONITORS = C.WINFUNCTYPE(W.BOOL, W.HMONITOR, W.HDC, C.POINTER(W.RECT), W.LPARAM)
    user.EnumWindows.argtypes = [ENUM_WINDOWS, W.LPARAM]
    user.EnumDisplayMonitors.argtypes = [W.HDC, C.c_void_p, ENUM_MONITORS, W.LPARAM]


def aware() -> None:
    """Real pixels everywhere, also on a screen with 150 % scaling."""
    user.SetProcessDpiAwarenessContext.argtypes = [C.c_void_p]
    user.SetProcessDpiAwarenessContext(C.c_void_p(-4))


if sys.platform == "win32":
    aware()


# ------------------------------------------------------------------ monitors
def _monitors() -> list[tuple[int, MONITORINFO]]:
    found: list[int] = []
    user.EnumDisplayMonitors(None, None, ENUM_MONITORS(lambda h, _dc, _r, _p: found.append(h) or True), 0)
    out = []
    for h in found:
        info = MONITORINFO(C.sizeof(MONITORINFO))
        if user.GetMonitorInfoW(h, C.byref(info)):
            out.append((h, info))
    return out


def list_displays() -> list[DisplayGeometry]:
    """Monitors in real pixels, primary first."""
    out = []
    for n, (h, i) in enumerate(_monitors(), 1):
        dpi, _y = W.UINT(96), W.UINT(96)
        shcore.GetDpiForMonitor(h, 0, C.byref(dpi), C.byref(_y))
        r = i.rcMonitor
        out.append(DisplayGeometry(n, float(r.left), float(r.top), float(r.right - r.left), float(r.bottom - r.top), dpi.value / 96, bool(i.dwFlags & 1)))
    return sorted(out, key=lambda d: (not d.is_main, d.x, d.y))


def desktop_bounds() -> tuple[int, int, int, int]:
    """x, y, width, height of the box around all monitors."""
    return tuple(user.GetSystemMetrics(n) for n in (76, 77, 78, 79))


def pointer() -> tuple[float, float]:
    p = W.POINT()
    user.GetCursorPos(C.byref(p))
    return float(p.x), float(p.y)


cursor_position = pointer


def screen_locked() -> bool:
    """True while the lock screen or a UAC question (its own desktop) is up. Unknown counts as locked."""
    desk = user.OpenInputDesktop(0, False, 1)  # DESKTOP_READOBJECTS
    if not desk:
        return True
    try:
        name, need = C.create_unicode_buffer(64), W.DWORD()
        return not user.GetUserObjectInformationW(desk, 2, name, C.sizeof(name), C.byref(need)) or name.value != "Default"
    finally:
        user.CloseDesktop(desk)


# ------------------------------------------------------------------- windows
def _text(f, hwnd, n: int = 512) -> str:
    buf = C.create_unicode_buffer(n)
    f(hwnd, buf, n)
    return buf.value


def _pid(hwnd) -> int:
    pid = W.DWORD()
    user.GetWindowThreadProcessId(hwnd, C.byref(pid))
    return pid.value


def _program(pid: int) -> tuple[str, str]:
    """(path of the program, AppUserModelID of a store app or "")."""
    h = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return "", ""
    try:
        path, n = C.create_unicode_buffer(1024), W.DWORD(1024)
        kernel.QueryFullProcessImageNameW(h, 0, path, C.byref(n))
        aumid, m = C.create_unicode_buffer(256), W.UINT(256)
        ok = kernel.GetApplicationUserModelId(h, C.byref(m), aumid) == 0
        return path.value, aumid.value if ok else ""
    finally:
        kernel.CloseHandle(h)


def _description(path: str) -> str:
    """The name that the program gives itself, for example "Google Chrome"."""
    if path not in _about:
        text, size = "", version.GetFileVersionInfoSizeW(path, None)
        data = C.create_string_buffer(size or 1)
        if size and version.GetFileVersionInfoW(path, 0, size, data):
            p, n = C.c_void_p(), W.UINT()
            if version.VerQueryValueW(data, r"\VarFileInfo\Translation", C.byref(p), C.byref(n)) and n.value >= 4:
                lang, page = C.cast(p, C.POINTER(W.WORD))[0:2]
                if version.VerQueryValueW(data, rf"\StringFileInfo\{lang:04x}{page:04x}\FileDescription", C.byref(p), C.byref(n)) and n.value:
                    text = C.wstring_at(p).strip()
        _about[path] = text if text and not text.lower().endswith(".exe") else PureWindowsPath(path).stem
    return _about[path]


def _owner(hwnd) -> tuple[int, str, str]:
    """(pid, path, id) of the app in this window. Store apps draw inside a frame of another program."""
    pid = _pid(hwnd)
    path, aumid = _program(pid)
    if path.lower().endswith("applicationframehost.exe"):
        core = user.FindWindowExW(hwnd, None, "Windows.UI.Core.CoreWindow", None)
        if core:
            pid = _pid(core)
            path, aumid = _program(pid)
    return pid, path, aumid


def _rect(hwnd) -> tuple[int, int, int, int]:
    """What you see of the window: without the invisible border that it can be dragged with."""
    r = W.RECT()
    if dwm.DwmGetWindowAttribute(hwnd, 9, C.byref(r), C.sizeof(r)):  # DWMWA_EXTENDED_FRAME_BOUNDS
        user.GetWindowRect(hwnd, C.byref(r))
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def _cloaked(hwnd) -> bool:
    """On another virtual desktop, or a store app that sleeps."""
    v = W.DWORD()
    return dwm.DwmGetWindowAttribute(hwnd, 14, C.byref(v), 4) == 0 and v.value != 0


def _all() -> list[int]:
    """Visible top-level windows, topmost first."""
    out: list[int] = []
    user.EnumWindows(ENUM_WINDOWS(lambda h, _p: (user.IsWindowVisible(h) and not _cloaked(h) and out.append(h)) or True), 0)
    return out


def _normal(hwnd) -> bool:
    ex = user.GetWindowLongW(hwnd, -20)
    return (not ex & 0x80 and (not user.GetWindow(hwnd, 4) or bool(ex & 0x40000)) and not ex & 0x08000000  # tool window, owned, never active
            and _text(user.GetClassNameW, hwnd) not in SHELL and bool(_text(user.GetWindowTextW, hwnd)))


def _describe(hwnd) -> dict:
    pid, path, aumid = _owner(hwnd)
    exe = PureWindowsPath(path).stem
    if exe.lower() == "explorer" and not aumid:
        aumid = "Microsoft.Windows.Explorer"  # its name in the Start menu; the program calls itself "Windows Explorer"
    return {"id": str(hwnd), "pid": pid, "app": names.get(aumid.lower()) or _description(path) or exe, "cls": exe, "aumid": aumid, "path": path,
            "title": _text(user.GetWindowTextW, hwnd)}


def windows() -> list[dict]:
    """Normal windows on this desktop, topmost first."""
    active, out = active_id(), []
    for h in _all():
        if _normal(h):
            x, y, w, hh = _rect(h)
            out.append({**_describe(h), "x": x, "y": y, "w": w, "h": hh, "minimized": bool(user.IsIconic(h)), "active": str(h) == active})
    return out


def _active() -> int | None:
    h = user.GetForegroundWindow()
    return (user.GetAncestor(h, 2) or h) if h else None


def active_id() -> str:
    return str(_active() or "")


def active_window() -> tuple[str, str]:
    """(program, title) of the active window."""
    h = _active()
    return (_describe(h)["cls"], _text(user.GetWindowTextW, h)) if h else ("", "")


def active_place() -> dict | None:
    h = _active()
    if not h:
        return None
    r, p = W.RECT(), W.POINT(0, 0)
    user.GetClientRect(h, C.byref(r))
    user.ClientToScreen(h, C.byref(p))
    d = _describe(h)
    return {k: d[k] for k in ("id", "pid", "title", "app")} | {"client": [p.x, p.y, r.right, r.bottom], "buffer": list(_rect(h))}


def window_at(x: float, y: float) -> dict | None:
    """The topmost window at this place: {id, pid, note, closing, below}."""
    hit = user.WindowFromPoint(W.POINT(round(x), round(y)))
    top = user.GetAncestor(hit, 2) if hit else None
    if not top:
        return None
    under = []
    for h in _all():
        r = W.RECT()
        if h != top and not user.IsIconic(h) and user.GetWindowRect(h, C.byref(r)) and r.left <= x < r.right and r.top <= y < r.bottom:
            under.append(str(h))
    pid, path, _ = _owner(top)
    note = PureWindowsPath(path).stem.lower() == "shellexperiencehost"
    return {"id": str(top), "pid": pid, "note": note, "closing": False, "below": under}


def _focus(h: int) -> bool:
    """Windows lets only the program in front give the keyboard away. Joined to its input queue, we count as it."""
    if user.IsIconic(h):
        user.ShowWindow(h, 9)
    for attempt in range(3):
        front = user.GetForegroundWindow()
        if front and (user.GetAncestor(front, 2) or front) == h:
            return True
        if front and PureWindowsPath(_program(_pid(front))[0]).stem.lower() in MENUS:
            from .sendinput import tap

            tap("escape")  # the open Start menu does not give the keyboard away
            time.sleep(0.05)
            front = user.GetForegroundWindow()
        me, other = kernel.GetCurrentThreadId(), user.GetWindowThreadProcessId(front, None) if front else 0
        joined = other and other != me and user.AttachThreadInput(me, other, True)
        try:
            if attempt:  # an input event from us also gives the right to do it; this key does nothing
                from .sendinput import tap_nothing

                tap_nothing()
            user.BringWindowToTop(h)
            user.SetForegroundWindow(h)
        finally:
            if joined:
                user.AttachThreadInput(me, other, False)
        end = time.monotonic() + 0.15
        while time.monotonic() < end:
            if _active() == h:
                return True
            time.sleep(0.005)
    return _active() == h


def _work_area(monitor: int) -> tuple[int, int, int, int]:
    info = MONITORINFO(C.sizeof(MONITORINFO))
    user.GetMonitorInfoW(monitor, C.byref(info))
    r = info.rcWork
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def _place(h: int, x: float, y: float, w: float, hh: float) -> None:
    """Put what you see of the window there. The invisible border lies around it."""
    r = W.RECT()
    user.GetWindowRect(h, C.byref(r))
    vx, vy, vw, vh = _rect(h)
    user.SetWindowPos(h, None, round(x - (vx - r.left)), round(y - (vy - r.top)), round(w + (r.right - r.left - vw)), round(hh + (r.bottom - r.top - vh)),
                      0x0014)  # no change of the order, no activation


def window_action(window_id: str, action: str) -> bool:
    if action not in WINDOW_ACTIONS:
        raise ValueError(f"unknown window action {action!r}")
    h = int(window_id)
    if not user.IsWindow(h):
        return False
    if action == "minimize":
        user.ShowWindow(h, 6)
        return True
    if action == "close":  # like the X button: the program may ask to save
        return bool(user.PostMessageW(h, 0x0010, 0, 0))
    if not _focus(h):
        raise RuntimeError("Windows did not let the window come to the front")
    if action == "maximize":
        user.ShowWindow(h, 3)
    elif action == "restore":
        user.ShowWindow(h, 9)
    elif action == "fullscreen":  # each program does this itself, nearly all with F11
        from .sendinput import tap

        tap("f11")
    elif action == "other-screen":
        screens = [m for m, _ in _monitors()]
        here = user.MonitorFromWindow(h, 2)
        there = screens[(screens.index(here) + 1) % len(screens)] if here in screens else here
        (ax, ay, aw, ah), (bx, by, bw, bh) = _work_area(here), _work_area(there)
        big = bool(user.GetWindowLongW(h, -16) & 0x01000000)
        if big:
            user.ShowWindow(h, 9)
        x, y, w, hh = _rect(h)
        _place(h, bx + (x - ax) * bw / aw, by + (y - ay) * bh / ah, min(w, bw), min(hh, bh))
        if big:
            user.ShowWindow(h, 3)
    elif action in TILES:
        user.ShowWindow(h, 9)
        x, y, w, hh = TILES[action]
        ax, ay, aw, ah = _work_area(user.MonitorFromWindow(h, 2))
        _place(h, ax + aw * x, ay + ah * y, aw * w, ah * hh)
    return True


def app_window(pid: int, action: str) -> bool:
    """Our own window: see kwin.app_window. "secret": linux/app.py does it itself on Windows."""
    own = next((h for h in _all() if _pid(h) == pid and _normal(h)), None)
    if own is None or action == "secret":
        return False
    if action == "hide":
        if user.IsIconic(own):
            return False
        user.ShowWindow(own, 6)  # the next window gets the keyboard
    elif action == "show":
        user.ShowWindow(own, 4)  # back, but without the keyboard
    return True


def parent_of(pid: int) -> int:
    snap = kernel.CreateToolhelp32Snapshot(2, 0)
    e = PROCESSENTRY(C.sizeof(PROCESSENTRY))
    try:
        ok = kernel.Process32FirstW(snap, C.byref(e))
        while ok:
            if e.pid == pid:
                return e.parent
            ok = kernel.Process32NextW(snap, C.byref(e))
        return 0
    finally:
        kernel.CloseHandle(snap)


def slow_with_keys() -> bool:
    """Is the window in front made with WinUI? Such a program loses keys that come fast."""
    front = _active()
    return bool(front) and (_text(user.GetClassNameW, front) == "ApplicationFrameWindow"
                            or any(user.FindWindowExW(front, None, c, None) for c in ("Microsoft.UI.Content.DesktopChildSiteBridge", "Windows.UI.Core.CoreWindow")))


def keyboard_layout():
    """Of the window in front: each one can have its own."""
    front = user.GetForegroundWindow()
    return user.GetKeyboardLayout(user.GetWindowThreadProcessId(front, None) if front else 0)


def language() -> str:
    """Language of this user, for the speech recognition: "en"."""
    buf = C.create_unicode_buffer(85)
    kernel.GetUserDefaultLocaleName(buf, 85)
    return buf.value[:2].lower() or os.environ.get("LANG", "")[:2].lower()
