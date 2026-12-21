"""Volume, media, brightness, colors, screenshot and lock on KDE, without a click.

Each action raises an error if it is not possible here. Then Claude does it by hand.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

from . import kwin

SINK, SOURCE = "@DEFAULT_AUDIO_SINK@", "@DEFAULT_AUDIO_SOURCE@"
UNIT = "skyclaude-remind-"  # our timers
_lock = threading.Lock()
_conn = None
PLAYER, PROPS = "org.mpris.MediaPlayer2.Player", "org.freedesktop.DBus.Properties"


def _run(*cmd: str, wait: bool = True) -> str:
    if shutil.which(cmd[0]) is None:
        raise RuntimeError(f"{cmd[0]} is not installed")
    if not wait:
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return ""
    done = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5, check=False)
    if done.returncode:
        raise RuntimeError(f"{cmd[0]} failed: {done.stderr.strip()[:200]}")
    return done.stdout


def _dbus(bus: str, path: str, iface: str, member: str, sig: str | None = None, body: tuple = ()):
    global _conn
    with _lock:  # not KWin's connection: a player that hangs must not stop all questions about windows
        try:
            if _conn is None:
                from jeepney.io.blocking import open_dbus_connection

                _conn = open_dbus_connection(bus="SESSION")
            return kwin._call(_conn, path, iface, member, sig, body, bus=bus)
        except Exception as exc:
            if _conn is not None:
                _conn.close()
            _conn = None
            raise RuntimeError(f"{bus} did not answer ({type(exc).__name__})") from exc


def _get(bus: str, path: str, iface: str, name: str):
    return _dbus(bus, path, PROPS, "Get", "ss", (iface, name))[0][1]


def volume(value: str) -> None:
    amount = {"up": "8%+", "down": "8%-"}.get(value) or f"{min(100, int(value))}%"
    _run("wpctl", "set-volume", "-l", "1.0", SINK, amount)
    if value != "down":
        _run("wpctl", "set-mute", SINK, "0", wait=False)


def sound(value: str) -> None:
    _run("wpctl", "set-mute", SINK, "0" if value == "on" else "1")


def microphone(value: str) -> None:
    _run("wpctl", "set-mute", SOURCE, "0" if value == "on" else "1")


def brightness(value: str) -> None:
    bus, root = "org.kde.Solid.PowerManagement", "/org/kde/ScreenBrightness"
    if value in {"up", "down"}:
        _dbus(bus, root, "org.kde.ScreenBrightness", "AdjustBrightnessRatio", "du", (0.15 if value == "up" else -0.15, 0))
        return
    for name in _get(bus, root, "org.kde.ScreenBrightness", "DisplaysDBusNames"):
        path, iface = f"{root}/{name}", "org.kde.ScreenBrightness.Display"
        top = _get(bus, path, iface, "MaxBrightness")
        _dbus(bus, path, iface, "SetBrightness", "iu", (round(top * min(100, max(1, int(value))) / 100), 0))


def _players() -> dict[str, str]:
    names = [n for n in _dbus("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "ListNames")[0]
             if n.startswith("org.mpris.MediaPlayer2.") and not n.endswith(".playerctld")]
    states = {}
    for n in names:
        try:
            states[n] = _get(n, "/org/mpris/MediaPlayer2", PLAYER, "PlaybackStatus")
        except RuntimeError:
            continue
    return states


def video_titles() -> list[str]:
    """Titles of what plays or is paused now, what plays first."""
    found = []
    for n, state in sorted(_players().items(), key=lambda x: x[1] != "Playing"):
        if state in {"Playing", "Paused"}:
            try:
                title = _get(n, "/org/mpris/MediaPlayer2", PLAYER, "Metadata").get("xesam:title", (None, ""))[1]
            except RuntimeError:
                continue
            if title:
                found.append(title)
    return found


def playing(_value: str) -> str:
    for n, state in _players().items():
        if state == "Playing":
            data = {k: v[1] for k, v in _get(n, "/org/mpris/MediaPlayer2", PLAYER, "Metadata").items()}
            who, title = ", ".join(data.get("xesam:artist") or []), data.get("xesam:title", "")
            if title:
                return f"{title}, by {who}" if who else title
    return "Nothing plays now."


def media(value: str, seconds: int = 0) -> None:
    states = _players()
    playing, paused = ([n for n, s in states.items() if s == want] for want in ("Playing", "Paused"))
    if value == "pause":
        who = playing
    elif value == "play":
        who = [] if playing else paused[:1]
        if playing:
            return
    else:
        who = (playing or paused)[:1]
    if not who:
        raise RuntimeError("no program plays anything")
    for n in who:
        if value in {"forward", "back"}:
            _dbus(n, "/org/mpris/MediaPlayer2", PLAYER, "Seek", "x", ((seconds or 10) * (1_000_000 if value == "forward" else -1_000_000),))
        else:
            _dbus(n, "/org/mpris/MediaPlayer2", PLAYER, {"next": "Next", "previous": "Previous", "play": "Play", "pause": "Pause", "toggle": "PlayPause"}[value])


def theme(value: str) -> None:
    _run("plasma-apply-colorscheme", "BreezeDark" if value == "dark" else "BreezeLight")


def nightlight(value: str) -> None:
    where = "org.kde.KWin.NightLight", "/org/kde/KWin/NightLight", "org.kde.KWin.NightLight"
    if not _get(*where, "enabled"):
        raise RuntimeError("Night Light is not set up in System Settings")
    if _get(*where, "inhibited") == (value == "on"):
        _dbus("org.kde.kglobalaccel", "/component/kwin", "org.kde.kglobalaccel.Component", "invokeShortcut", "s", ("Toggle Night Color",))


_PICTURES_DIR: str | None = None


def screenshot(value: str) -> str:
    global _PICTURES_DIR
    if _PICTURES_DIR is None:
        _PICTURES_DIR = subprocess.run(["xdg-user-dir", "PICTURES"], capture_output=True, text=True, check=False).stdout.strip() or str(Path.home())
    folder = _PICTURES_DIR
    path = Path(folder) / "Screenshots" / time.strftime("Screenshot_%Y%m%d_%H%M%S.png")
    path.parent.mkdir(parents=True, exist_ok=True)
    _run("spectacle", "-b", "-n", "-a" if value == "window" else "-f", "-o", str(path), wait=False)
    return f"The screenshot is in {path.parent}."


def desktop(_value: str) -> None:
    """Show the desktop. A second time changes nothing."""
    kwin.evaluate("workspace.stackingOrder.filter(w => w.normalWindow && w.minimizable && !w.minimized && "
                  "(w.onAllDesktops || w.desktops.includes(workspace.currentDesktop))).map(w => { w.minimized = true; return 1; }).length")


def lock(_value: str) -> None:
    _run("loginctl", "lock-session")


def remind(seconds: int, text: str) -> bool:
    """A reminder that also comes if SkyClaude is closed. False: not possible here."""
    try:
        _run("systemd-run", "--user", "--quiet", "--collect", f"--unit={UNIT}{time.time_ns()}", f"--on-active={seconds}s", "--timer-property=AccuracySec=1s",
             "notify-send", "-a", "SkyClaude", "-u", "critical", "-h", "string:sound-name:alarm-clock-elapsed", "--", "SkyClaude", text[:200])
        return True
    except (RuntimeError, subprocess.TimeoutExpired):
        return False


def _units() -> list[dict]:
    return json.loads(_run("systemctl", "--user", "list-timers", f"{UNIT}*", "-o", "json") or "[]")


def timers() -> list[float]:
    """Seconds until each reminder of SkyClaude."""
    return [u["next"] / 1e6 - time.time() for u in _units() if u.get("next")]


def cancel_timers() -> int:
    units = [u["unit"] for u in _units() if u["unit"].startswith(UNIT)]
    if units:
        _run("systemctl", "--user", "stop", *units)
    return len(units)


def shortcut(name: str) -> None:
    """A shortcut of KWin by its name, so it also works if you changed its keys."""
    _dbus("org.kde.kglobalaccel", "/component/kwin", "org.kde.kglobalaccel.Component", "invokeShortcut", "s", (name,))


def virtual_desktop(to: str, window: bool) -> bool:
    """Go to another desktop, or send the active window there. False: it does not exist."""
    at = {"next": "i + 1", "previous": "i - 1"}.get(to) or str(int(to) - 1)
    do = "workspace.activeWindow.desktops = [d];" if window else "workspace.currentDesktop = d;"
    return bool(kwin.evaluate("(() => { const all = workspace.desktops, i = all.findIndex(x => x.id === workspace.currentDesktop.id); "
                              f"const d = all[{at}]; if (!d || {'!workspace.activeWindow' if window else 'false'}) return false; {do} return true; }})()"))


def keep_above() -> bool:
    return bool(kwin.evaluate("(w => { if (!w) return false; w.keepAbove = true; return true; })(workspace.activeWindow)"))


def bluetooth(on: bool) -> None:
    _run("bluetoothctl", "--timeout", "4", "power", "on" if on else "off")


_silence: list = []  # (connection, number): KDE ends "do not disturb" when the connection closes


def quiet(on: bool) -> None:
    from jeepney import DBusAddress, new_method_call
    from jeepney.io.blocking import open_dbus_connection

    while not on and _silence:
        _silence.pop()[0].close()
    if on and not _silence:
        conn = open_dbus_connection(bus="SESSION")
        there = DBusAddress("/org/freedesktop/Notifications", bus_name="org.freedesktop.Notifications", interface="org.freedesktop.Notifications")
        reply = conn.send_and_get_reply(new_method_call(there, "Inhibit", "ssa{sv}", ("skyclaude", "You asked for it", {})), timeout=3)
        if reply.header.message_type.name != "method_return":
            conn.close()
            raise RuntimeError("the desktop refused it")
        _silence.append((conn, reply.body[0]))


def private_window(app) -> None:
    """Start the "new private window" entry of a browser."""
    import shlex

    section, found = "", None
    for line in Path(app.path).read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("["):
            section = line.lower()
        elif line.startswith("Exec=") and "private" in section.replace("incognito", "private"):
            found = [a for a in shlex.split(line[5:]) if not a.startswith("%")]
    if not found:
        raise RuntimeError(f"{app.name} has no entry for a private window")
    _run(*found, wait=False)
