"""Paste a text, then put the old clipboard back. Only for programs that lose fast keys (desk.slow_with_keys)."""
from __future__ import annotations

import ctypes as C
import threading
import time
from ctypes import wintypes as W

from . import desk

TEXT = 13  # CF_UNICODETEXT
NOT_MEMORY = {2, 3, 9, 14, 0x80, 0x82, 0x83, 0x8E}  # bitmaps and others that are not plain memory; Windows makes them again from the rest
MOST = 64 << 20
READ_S = 0.25  # the program reads the clipboard after the key press


def _api():
    u, k = desk.user, desk.kernel
    u.OpenClipboard.argtypes = [W.HWND]
    u.GetClipboardData.argtypes, u.GetClipboardData.restype = [W.UINT], W.HANDLE
    u.SetClipboardData.argtypes, u.SetClipboardData.restype = [W.UINT, W.HANDLE], W.HANDLE
    k.GlobalAlloc.argtypes, k.GlobalAlloc.restype = [W.UINT, C.c_size_t], W.HGLOBAL
    k.GlobalLock.argtypes, k.GlobalLock.restype = [W.HGLOBAL], C.c_void_p
    k.GlobalUnlock.argtypes, k.GlobalSize.argtypes, k.GlobalSize.restype = [W.HGLOBAL], [W.HGLOBAL], C.c_size_t
    return u, k


class _Open:
    """Another program can hold the clipboard for a moment."""

    def __enter__(self):
        u, _ = _api()
        for _try in range(25):
            if u.OpenClipboard(None):
                return self
            time.sleep(0.01)
        raise OSError("the clipboard is busy")

    def __exit__(self, *exc):
        desk.user.CloseClipboard()


def _read() -> list[tuple[int, bytes]]:
    u, k = _api()
    out, kind, size = [], 0, 0
    while kind := u.EnumClipboardFormats(kind):
        if kind in NOT_MEMORY or 0x0300 <= kind <= 0x03FF:
            continue
        h = u.GetClipboardData(kind)
        n = k.GlobalSize(h) if h else 0
        p = k.GlobalLock(h) if n else None
        if p:
            size += n
            if size > MOST:
                k.GlobalUnlock(h)
                raise OSError("the clipboard holds too much to put it back")
            out.append((kind, C.string_at(p, n)))
            k.GlobalUnlock(h)
    return out


def _write(items: list[tuple[int, bytes]]) -> None:
    u, k = _api()
    u.EmptyClipboard()
    for kind, data in items:
        h = k.GlobalAlloc(2, max(1, len(data)))
        p = k.GlobalLock(h)
        C.memmove(p, data, len(data))
        k.GlobalUnlock(h)
        u.SetClipboardData(kind, h)


_restoring: threading.Thread | None = None


def _restore(old: list[tuple[int, bytes]], mine: int) -> None:
    time.sleep(READ_S)
    try:
        with _Open():
            if desk.user.GetClipboardSequenceNumber() == mine:  # nobody copied something new
                _write(old)
    except OSError:
        pass


def paste(text: str, press) -> bool:
    """press() sends Ctrl+V. The old clipboard comes back a moment later. False: nothing was done, type the text."""
    global _restoring
    if _restoring is not None:
        _restoring.join()  # first the text before this one
    try:
        with _Open():
            old = _read()
            private = [(desk.user.RegisterClipboardFormatW(n), b"\0\0\0\0")  # not for the clipboard history or the cloud
                       for n in ("ExcludeClipboardContentFromMonitorProcessing", "CanIncludeInClipboardHistory", "CanUploadToCloudClipboard")]
            _write([(TEXT, (text + "\0").encode("utf-16-le")), *private])
        mine = desk.user.GetClipboardSequenceNumber()
    except OSError:
        return False
    try:
        press()
    finally:
        _restoring = threading.Thread(target=_restore, args=(old, mine), name="skyclaude-clipboard")
        _restoring.start()
    return True


def settled() -> None:
    """Wait until the clipboard is the user's again: before Ctrl+C, Ctrl+X and Ctrl+V."""
    if _restoring is not None:
        _restoring.join()
