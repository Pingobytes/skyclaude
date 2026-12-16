"""Volume, media, brightness, colors, screenshot and lock on Windows, without a click.

Each action raises an error if it is not possible here. Then Claude does it by hand.
"""
from __future__ import annotations

import ctypes as C
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes as W
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path, PureWindowsPath

from . import desk
from .sendinput import _key, _send

NEXT, PREVIOUS = 0xB0, 0xB1
SPEAKERS, MICROPHONE = 0, 1  # EDataFlow
_thread = threading.local()


def _com() -> None:
    """Each thread that uses Windows objects must say so once."""
    if not getattr(_thread, "ready", False):
        import comtypes

        try:
            comtypes.CoInitializeEx(0)  # no window messages needed
        except OSError:
            pass  # this thread has chosen before
        _thread.ready = True


# --------------------------------------------------------------------- sound
def _endpoint(flow: int):
    """IAudioEndpointVolume of the default speakers or microphone."""
    _com()
    import comtypes
    from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

    class Volume(IUnknown):
        _iid_ = GUID("{5CDF2C82-841E-4546-9722-0CF74078229A}")
        _methods_ = [
            COMMETHOD([], HRESULT, "RegisterControlChangeNotify", (["in"], C.c_void_p)),
            COMMETHOD([], HRESULT, "UnregisterControlChangeNotify", (["in"], C.c_void_p)),
            COMMETHOD([], HRESULT, "GetChannelCount", (["out"], C.POINTER(W.UINT))),
            COMMETHOD([], HRESULT, "SetMasterVolumeLevel", (["in"], C.c_float), (["in"], C.c_void_p)),
            COMMETHOD([], HRESULT, "SetMasterVolumeLevelScalar", (["in"], C.c_float), (["in"], C.c_void_p)),
            COMMETHOD([], HRESULT, "GetMasterVolumeLevel", (["out"], C.POINTER(C.c_float))),
            COMMETHOD([], HRESULT, "GetMasterVolumeLevelScalar", (["out"], C.POINTER(C.c_float))),
            COMMETHOD([], HRESULT, "SetChannelVolumeLevel", (["in"], W.UINT), (["in"], C.c_float), (["in"], C.c_void_p)),
            COMMETHOD([], HRESULT, "SetChannelVolumeLevelScalar", (["in"], W.UINT), (["in"], C.c_float), (["in"], C.c_void_p)),
            COMMETHOD([], HRESULT, "GetChannelVolumeLevel", (["in"], W.UINT), (["out"], C.POINTER(C.c_float))),
            COMMETHOD([], HRESULT, "GetChannelVolumeLevelScalar", (["in"], W.UINT), (["out"], C.POINTER(C.c_float))),
            COMMETHOD([], HRESULT, "SetMute", (["in"], W.BOOL), (["in"], C.c_void_p)),
            COMMETHOD([], HRESULT, "GetMute", (["out"], C.POINTER(W.BOOL))),
        ]

    class Device(IUnknown):
        _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
        _methods_ = [COMMETHOD([], HRESULT, "Activate", (["in"], C.POINTER(GUID)), (["in"], W.DWORD), (["in"], C.c_void_p),
                               (["out"], C.POINTER(C.POINTER(IUnknown))))]

    class Devices(IUnknown):
        _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        _methods_ = [COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], W.DWORD), (["in"], W.DWORD), (["out"], C.POINTER(C.c_void_p))),
                     COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], W.DWORD), (["in"], W.DWORD), (["out"], C.POINTER(C.POINTER(Device))))]

    try:
        all_ = comtypes.CoCreateInstance(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"), interface=Devices, clsctx=comtypes.CLSCTX_ALL)
        return all_.GetDefaultAudioEndpoint(flow, 1).Activate(C.byref(Volume._iid_), comtypes.CLSCTX_ALL, None).QueryInterface(Volume)
    except (OSError, comtypes.COMError) as exc:
        raise RuntimeError("Windows has no " + ("speakers" if flow == SPEAKERS else "microphone")) from exc


def volume(value: str) -> None:
    v = _endpoint(SPEAKERS)
    step = {"up": 0.08, "down": -0.08}.get(value)
    v.SetMasterVolumeLevelScalar(min(1.0, max(0.0, v.GetMasterVolumeLevelScalar() + step if step else int(value) / 100)), None)
    if value != "down":
        v.SetMute(False, None)


def sound(value: str) -> None:
    _endpoint(SPEAKERS).SetMute(value != "on", None)


def microphone(value: str) -> None:
    _endpoint(MICROPHONE).SetMute(value != "on", None)


# --------------------------------------------------------------------- media
def _mta() -> None:
    if os.name == "nt":
        C.WinDLL("ole32").CoInitializeEx(None, 0)


_jumps: dict[str, tuple[datetime, float]] = {}  # program -> when we moved it, and to which second
_players = ThreadPoolExecutor(1, "skyclaude-media", _mta)  # waiting for an answer is allowed only in such a thread


def _there(f):
    return wraps(f)(lambda *a, **k: _players.submit(f, *a, **k).result(5))


def _sessions() -> list:
    """Programs that play something, the one that Windows shows first."""
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager

    manager = Manager.request_async().get()
    first, every = manager.get_current_session(), list(manager.get_sessions())
    return ([first] if first else []) + [s for s in every if not first or s.source_app_user_model_id != first.source_app_user_model_id]


def _by_state() -> tuple[list, list]:
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status

    states = [(s, s.get_playback_info().playback_status) for s in _sessions()]
    return [s for s, n in states if n == Status.PLAYING], [s for s, n in states if n == Status.PAUSED]


@_there
def playing(_value: str) -> str:
    for s in _by_state()[0]:
        about = s.try_get_media_properties_async().get()
        if about.title:
            return f"{about.title}, by {about.artist}" if about.artist else about.title
    return "Nothing plays now."


@_there
def media(value: str, seconds: int = 0) -> None:
    on, paused = _by_state()
    if value == "pause":
        who = on
    elif value == "play":
        if on:
            return
        who = paused[:1]
    else:
        who = (on or paused)[:1]
    if not who:
        raise RuntimeError("no program plays anything")
    for s in who:
        if value in {"forward", "back"}:
            line, clock = s.get_timeline_properties(), datetime.now(timezone.utc)
            told, place = line.last_updated_time, line.position.total_seconds()
            ours = _jumps.get(s.source_app_user_model_id)
            if ours and ours[0] > told:  # the program tells its place only now and then
                told, place = ours
            if on:
                place += max(0.0, (clock - told).total_seconds())
            to = place + (seconds or 10) * (1 if value == "forward" else -1)
            to = min(max(to, 0), line.end_time.total_seconds() or to)
            ok = s.try_change_playback_position_async(round(to * 10_000_000)).get()
            if ok:
                _jumps[s.source_app_user_model_id] = clock, to
        else:
            ok = {"next": s.try_skip_next_async, "previous": s.try_skip_previous_async,
                  "play": s.try_play_async, "pause": s.try_pause_async}[value]().get()
        if not ok:
            if value not in {"next", "previous"}:
                raise RuntimeError("the player did not do it")
            code = NEXT if value == "next" else PREVIOUS
            _send(_key(code, True), _key(code, False))


# -------------------------------------------------------------------- screen
class _Monitor(C.Structure):
    _fields_ = [("handle", W.HANDLE), ("name", W.WCHAR * 128)]


def _wanted(value: str, now: float) -> int:
    return round(min(100, max(1, now + {"up": 15, "down": -15}[value] if value in {"up", "down"} else int(value))))


def _laptop(value: str) -> bool:
    """The built-in screen."""
    _com()
    import comtypes
    import comtypes.client

    try:
        wmi = comtypes.client.CoGetObject(r"winmgmts:{impersonationLevel=impersonate}!\\.\root\wmi", dynamic=True)
        now = [s.CurrentBrightness for s in wmi.ExecQuery("SELECT CurrentBrightness FROM WmiMonitorBrightness WHERE Active=TRUE")]
        for m in wmi.ExecQuery("SELECT * FROM WmiMonitorBrightnessMethods WHERE Active=TRUE"):
            m.WmiSetBrightness(0, _wanted(value, now[0]))
        return bool(now)
    except (OSError, comtypes.COMError, AttributeError, TypeError):
        return False


def _cable(value: str) -> bool:
    """Screens on a cable, if they listen (DDC/CI)."""
    dx, done = C.WinDLL("dxva2"), False
    dx.GetMonitorBrightness.argtypes = [W.HANDLE] + [C.POINTER(W.DWORD)] * 3
    dx.SetMonitorBrightness.argtypes, dx.DestroyPhysicalMonitor.argtypes = [W.HANDLE, W.DWORD], [W.HANDLE]
    for h, _ in desk._monitors():
        n = W.DWORD()
        if not dx.GetNumberOfPhysicalMonitorsFromHMONITOR(W.HMONITOR(h), C.byref(n)) or not n.value:
            continue
        found = (_Monitor * n.value)()
        if not dx.GetPhysicalMonitorsFromHMONITOR(W.HMONITOR(h), n, found):
            continue
        for m in found:
            low, now, top = W.DWORD(), W.DWORD(), W.DWORD()
            if dx.GetMonitorBrightness(m.handle, C.byref(low), C.byref(now), C.byref(top)) and top.value > low.value:
                span = top.value - low.value
                to = low.value + round(span * _wanted(value, 100 * (now.value - low.value) / span) / 100)
                done = bool(dx.SetMonitorBrightness(m.handle, to)) or done
            dx.DestroyPhysicalMonitor(m.handle)
    return done


def brightness(value: str) -> None:
    one, two = _laptop(value), _cable(value)
    if not one and not two:
        raise RuntimeError("no screen here lets a program change its brightness")


def theme(value: str) -> None:
    import winreg

    light = int(value != "dark")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
        for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, light)
    tell = desk.user.SendMessageTimeoutW
    tell.argtypes = [W.HWND, W.UINT, C.c_size_t, W.LPCWSTR, W.UINT, W.UINT, C.c_void_p]
    tell(0xFFFF, 0x001A, 0, "ImmersiveColorSet", 2, 100, None)  # WM_SETTINGCHANGE to all windows; one that hangs is left out


def screenshot(value: str) -> str:
    import mss
    import mss.tools

    from .apps import folder

    x, y, w, h = desk.desktop_bounds()
    if value == "window":
        active = next((i for i in desk.windows() if i["active"]), None)
        if active is None:
            raise RuntimeError("no window is active")
        right, bottom = min(x + w, active["x"] + active["w"]), min(y + h, active["y"] + active["h"])
        x, y = max(x, active["x"]), max(y, active["y"])
        w, h = right - x, bottom - y
    path = Path(folder("pictures") or Path.home()) / "Screenshots" / time.strftime("Screenshot_%Y%m%d_%H%M%S.png")
    path.parent.mkdir(parents=True, exist_ok=True)
    with mss.MSS() as camera:
        picture = camera.grab({"left": x, "top": y, "width": w, "height": h})
    mss.tools.to_png(picture.rgb, picture.size, output=str(path))
    return f"The screenshot is in {path.parent}."


def desktop(_value: str) -> None:
    """Show the desktop. A second time changes nothing."""
    for w in desk.windows():
        if not w["minimized"]:
            desk.user.ShowWindowAsync(W.HWND(int(w["id"])), 6)  # do not wait for each one


def lock(_value: str) -> None:
    desk.user.LockWorkStation()


def remind(seconds: int, text: str) -> bool:
    return False  # SkyClaude keeps the time itself


PRIVATE = {"chrome": "--incognito", "msedge": "--inprivate", "brave": "--incognito", "vivaldi": "--incognito", "opera": "--private",
           "firefox": "-private-window", "librewolf": "-private-window"}


def private_window(app) -> None:
    option = PRIVATE.get(PureWindowsPath(app.target).stem.lower()) if app.target else None
    if option is None or not os.path.isfile(app.target):
        raise RuntimeError(f"{app.name} has no known option for a private window")
    subprocess.Popen([app.target, option], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def warm() -> None:
    """Load what the first request needs: it is then as fast as the others."""
    for f in (lambda: _endpoint(SPEAKERS), lambda: playing("now")):
        try:
            f()
        except Exception:
            pass  # no speakers, no player: the request itself tells it


def nightlight(_value: str) -> None:
    raise RuntimeError("Windows lets only its own settings change the night light")
