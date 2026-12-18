"""Listen-only watch of the real keyboard and mouse through raw input.

Feeds UserInputMonitor.handle(): Esc twice stops the agent and any other
input pauses it. Raw input gets a copy of each event. It cannot change or
delay one, as a keyboard hook could. Keys are not stored or logged.
"""
from __future__ import annotations

import ctypes as C
import time
from ctypes import wintypes as W

from ..linux.monitor import Jitter
from . import desk

WM_INPUT, WM_QUIT, SINK = 0x00FF, 0x0012, 0x100
VK_ESCAPE = 0x1B


class RAWINPUTDEVICE(C.Structure):
    _fields_ = [("page", W.USHORT), ("usage", W.USHORT), ("flags", W.DWORD), ("target", W.HWND)]


class RAWINPUTHEADER(C.Structure):
    _fields_ = [("type", W.DWORD), ("size", W.DWORD), ("device", W.HANDLE), ("wparam", W.WPARAM)]


class RAWMOUSE(C.Structure):
    _fields_ = [("flags", W.USHORT), ("_pad", W.USHORT), ("buttons", W.USHORT), ("data", W.USHORT), ("raw", W.ULONG), ("x", W.LONG), ("y", W.LONG),
                ("extra", W.ULONG)]


class RAWKEYBOARD(C.Structure):
    _fields_ = [("code", W.USHORT), ("flags", W.USHORT), ("_r", W.USHORT), ("vk", W.USHORT), ("message", W.UINT), ("extra", W.ULONG)]


class _D(C.Union):
    _fields_ = [("mouse", RAWMOUSE), ("key", RAWKEYBOARD), ("room", C.c_byte * 64)]


class RAWINPUT(C.Structure):
    _fields_ = [("head", RAWINPUTHEADER), ("data", _D)]


def held_key(raw: RAWINPUT) -> tuple[str, bool] | None:
    """Quick write: (name, down) of a real key. Right Ctrl and Right Alt come with the E0 flag."""
    if raw.head.type != 1:
        return None
    k = raw.data.key
    if k.extra == desk.TAG or k.vk in (0xFF, 0xE8):
        return None
    right = bool(k.flags & 2)
    name = "rightctrl" if k.vk in (0x11, 0xA3) and (right or k.vk == 0xA3) else "rightalt" if k.vk in (0x12, 0xA5) and (right or k.vk == 0xA5) else "other"
    if name == "other" and k.vk in (0x11, 0xA2) and k.code == 0x1D and not right:
        name = "ignore"  # AltGr sends a left Ctrl, too, and repeats it while you hold the key
    return name, not k.flags & 1


def events(raw: RAWINPUT, jitter: Jitter, now: float, held: set, at: list) -> list[tuple[str, int | None]]:
    """(kind, virtual key) for UserInputMonitor. Our own events give nothing."""
    out: list[tuple[str, int | None]] = []
    if raw.head.type == 1:
        k = raw.data.key
        if k.extra != desk.TAG and not k.flags & 1 and k.vk not in (0xFF, 0xE8):
            out.append(("key_down", k.vk))
    elif raw.head.type == 0:
        m = raw.data.mouse
        if m.extra == desk.TAG:
            return out
        for button, (down, up) in enumerate(((0x1, 0x2), (0x4, 0x8), (0x10, 0x20), (0x40, 0x80), (0x100, 0x200))):
            if m.buttons & down:
                held.add(button)
                out.append(("mouse_down", None))
            if m.buttons & up:
                held.discard(button)
        if m.buttons & 0xC00:
            out.append(("scroll", None))
        if m.flags & 1:  # absolute: a tablet, or a virtual machine
            by = abs(m.x - at[0]) + abs(m.y - at[1]) if at else 0
            at[:] = [m.x, m.y]
            by //= 64
        else:
            by = abs(m.x) + abs(m.y)
        if by and jitter.moved(by, now):
            out.append(("mouse_move", None))
    return out


def run(monitor, esc_keycode: int) -> None:
    """Thread body for UserInputMonitor on Windows."""
    u, k = desk.user, desk.kernel
    k.GetModuleHandleW.restype, k.GetModuleHandleW.argtypes = W.HMODULE, [W.LPCWSTR]
    u.CreateWindowExW.restype = W.HWND
    u.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, C.c_int, C.c_int, C.c_int, C.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
    u.RegisterRawInputDevices.argtypes = [C.c_void_p, W.UINT, W.UINT]
    u.GetRawInputData.argtypes, u.GetRawInputData.restype = [C.c_void_p, W.UINT, C.c_void_p, C.POINTER(W.UINT), W.UINT], W.UINT
    u.PeekMessageW.argtypes = [C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT]
    u.DispatchMessageW.argtypes = [C.POINTER(W.MSG)]
    u.MsgWaitForMultipleObjects.argtypes = [W.DWORD, C.c_void_p, W.BOOL, W.DWORD, W.DWORD]
    hwnd = u.CreateWindowExW(0, "STATIC", "skyclaude input", 0, 0, 0, 0, 0, W.HWND(-3), None, k.GetModuleHandleW(None), None)
    want = (RAWINPUTDEVICE * 2)(RAWINPUTDEVICE(1, 2, SINK, hwnd), RAWINPUTDEVICE(1, 6, SINK, hwnd))
    if not hwnd or not u.RegisterRawInputDevices(want, 2, C.sizeof(RAWINPUTDEVICE)):
        monitor.error = f"cannot listen to the keyboard (Windows error {C.get_last_error()})"
        monitor._ready.set()
        return
    monitor._ready.set()
    jitter, at, msg, raw = Jitter(), [], W.MSG(), RAWINPUT()
    while not monitor._stop.is_set():
        u.MsgWaitForMultipleObjects(0, None, False, 200, 0x04FF)
        while u.PeekMessageW(C.byref(msg), None, 0, 0, 1):
            if msg.message == WM_INPUT:
                size = W.UINT(C.sizeof(raw))
                if u.GetRawInputData(msg.lParam, 0x10000003, C.byref(raw), C.byref(size), C.sizeof(RAWINPUTHEADER)) != 0xFFFFFFFF:
                    if (held := held_key(raw)) is not None:
                        try:
                            monitor.key(*held)
                        except Exception:
                            pass
                    for kind, key in events(raw, jitter, time.monotonic(), monitor.held, at):
                        try:
                            monitor.handle(kind, esc_keycode if key == VK_ESCAPE else -1 if kind == "key_down" else None, False)
                        except Exception:
                            pass
            u.DispatchMessageW(C.byref(msg))
    u.DestroyWindow(W.HWND(hwnd))
