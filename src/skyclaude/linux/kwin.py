"""Ask KWin for things Wayland does not tell clients: monitors and pointer.

KWin runs a one-line script that calls back to our own D-Bus connection, so
nothing is written to the journal and no helper service is needed.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import uuid
from collections import deque

from ..types import DisplayGeometry

TIMEOUT = 3.0
CLASH_S = 0.15  # a script answers in 1 to 2 ms
_lock = threading.Lock()
_conn = None
_taken: set[int] = set()  # script numbers that belong to somebody else, see _start


class KWinError(RuntimeError):
    pass


def _call(conn, path: str, iface: str, member: str, sig: str | None = None, body: tuple = (), bus="org.kde.KWin"):
    from jeepney import DBusAddress, new_method_call
    from jeepney.wrappers import unwrap_msg

    addr = DBusAddress(path, bus_name=bus, interface=iface)
    return unwrap_msg(conn.send_and_get_reply(new_method_call(addr, member, sig, body), timeout=TIMEOUT))


def _connection():
    global _conn
    if _conn is None:
        from jeepney.io.blocking import open_dbus_connection

        _conn = open_dbus_connection(bus="SESSION")
    return _conn


def _drop_connection() -> None:
    global _conn
    if _conn is not None:
        try:
            _conn.close()
        except Exception:
            pass
        _conn = None


def _start(conn, sid: int, again: bool = False) -> None:
    """Run a script that was just loaded. KWin numbers scripts by how many there are: when another program
    removes an older one, the next number is one that is in use, and "run" reaches the wrong script. Then
    every question waited for TIMEOUT. "start" runs all scripts that do not run yet, whatever their number."""
    if again:
        _taken.add(sid)
    if sid in _taken:
        _call(conn, "/Scripting", "org.kde.kwin.Scripting", "start")
    else:
        _call(conn, f"/Scripting/Script{sid}", "org.kde.kwin.Script", "run")


def evaluate(expression: str):
    """Value of a JavaScript expression inside KWin (must be JSON-safe)."""
    from jeepney import HeaderFields, MatchRule, MessageType, new_method_return

    with _lock:
        try:
            conn = _connection()
            token = uuid.uuid4().hex
            name = f"skyclaude-{token}"
            js = (f'callDBus("{conn.unique_name}", "/skyclaude", "org.skyclaude.Bridge", "Reply", '
                  f'"{token}", JSON.stringify({expression}));\n')
            fd, path = tempfile.mkstemp(suffix=".js", dir=os.environ.get("XDG_RUNTIME_DIR"))
            with os.fdopen(fd, "w") as fh:
                fh.write(js)
            try:
                rule = MatchRule(type="method_call", interface="org.skyclaude.Bridge", member="Reply")
                with conn.filter(rule, queue=deque()) as replies:
                    sid = _call(conn, "/Scripting", "org.kde.kwin.Scripting", "loadScript", "ss", (path, name))[0]
                    if sid < 0:
                        raise KWinError("KWin refused the script")
                    try:
                        _start(conn, sid)
                        deadline, tried = time.monotonic() + TIMEOUT, sid in _taken
                        while True:
                            left = max(0.01, deadline - time.monotonic())
                            try:
                                msg = conn.recv_until_filtered(replies, timeout=left if tried else min(left, CLASH_S))
                            except TimeoutError:
                                if tried:
                                    raise
                                tried = True
                                _start(conn, sid, again=True)
                                continue
                            if msg.header.message_type is MessageType.method_call:
                                conn.send(new_method_return(msg))
                            if HeaderFields.sender in msg.header.fields and msg.body and msg.body[0] == token:
                                return json.loads(msg.body[1])
                    finally:
                        _call(conn, "/Scripting", "org.kde.kwin.Scripting", "unloadScript", "s", (name,))
            finally:
                os.unlink(path)
        except KWinError:
            raise
        except Exception as exc:
            _drop_connection()
            raise KWinError(f"KWin did not answer ({type(exc).__name__}: {exc}). "
                            "SkyClaude on Linux needs KDE Plasma 6.") from exc


def list_displays() -> list[DisplayGeometry]:
    """Monitors in KWin's global logical coordinates, primary first."""
    screens = evaluate(
        "workspace.screens.map(s => [s.name, s.geometry.x, s.geometry.y, s.geometry.width, s.geometry.height, "
        "s.devicePixelRatio])"
    )
    # screenOrder starts with the primary monitor.
    order = evaluate("workspace.screenOrder.map(s => s.name)")
    out = [
        DisplayGeometry(display_id=i + 1, x=float(x), y=float(y), width_pt=float(w), height_pt=float(h),
                        scale=float(scale or 1), is_main=bool(order) and name == order[0])
        for i, (name, x, y, w, h, scale) in enumerate(screens)
    ]
    out.sort(key=lambda d: (not d.is_main, d.x, d.y))
    return out


def cursor_position() -> tuple[float, float]:
    x, y = evaluate("[workspace.cursorPos.x, workspace.cursorPos.y]")
    return float(x), float(y)


def desktop_bounds(displays: list[DisplayGeometry] | None = None) -> tuple[float, float, float, float]:
    """x, y, width, height of the box around all monitors."""
    ds = displays or list_displays()
    if not ds:
        raise KWinError("no active monitor")
    x0, y0 = min(d.x for d in ds), min(d.y for d in ds)
    return x0, y0, max(d.x + d.width_pt for d in ds) - x0, max(d.y + d.height_pt for d in ds) - y0


def active_window() -> tuple[str, str]:
    """(window class, title) of the active window."""
    cls, title = evaluate("workspace.activeWindow ? [String(workspace.activeWindow.resourceClass), "
                          "String(workspace.activeWindow.caption)] : ['', '']")
    return cls, title


def screen_locked() -> bool:
    """True when the lock screen is up. Unknown counts as locked."""
    with _lock:
        try:
            return bool(_call(_connection(), "/ScreenSaver", "org.freedesktop.ScreenSaver", "GetActive",
                              bus="org.freedesktop.ScreenSaver")[0])
        except Exception:
            _drop_connection()
            return True


def keyboard_layouts() -> list[tuple[str, str]]:
    """Configured (layout, variant) pairs, for example [("us", "")]."""
    with _lock:
        try:
            rows = _call(_connection(), "/Layouts", "org.kde.KeyboardLayouts", "getLayoutsList", bus="org.kde.keyboard")[0]
        except Exception as exc:
            _drop_connection()
            raise KWinError(f"cannot read the keyboard layout: {exc}") from exc
    return [(r[0], r[1]) for r in rows]


def windows() -> list[dict]:
    """Normal windows on this desktop, topmost first."""
    return evaluate(
        "workspace.stackingOrder.filter(w => w.normalWindow && !w.skipTaskbar).reverse().map(w => ({"
        "id: String(w.internalId), app: String(w.desktopFileName || w.resourceClass), cls: String(w.resourceClass), "
        "title: String(w.caption), x: w.frameGeometry.x, y: w.frameGeometry.y, w: w.frameGeometry.width, "
        "h: w.frameGeometry.height, minimized: w.minimized, active: w === workspace.activeWindow}))")


def pointer() -> tuple[float, float]:
    return tuple(evaluate("[workspace.cursorPos.x, workspace.cursorPos.y]"))


def active_place() -> dict | None:
    """The active window with the rectangles that its own coordinates start from."""
    return evaluate(
        "(w => w ? {id: String(w.internalId), pid: w.pid, title: String(w.caption), app: String(w.desktopFileName || w.resourceClass), "
        "client: [w.clientGeometry.x, w.clientGeometry.y, w.clientGeometry.width, w.clientGeometry.height], "
        "buffer: [w.bufferGeometry.x, w.bufferGeometry.y, w.bufferGeometry.width, w.bufferGeometry.height]} : null)(workspace.activeWindow)")


def active_id() -> str:
    return evaluate("workspace.activeWindow ? String(workspace.activeWindow.internalId) : ''")


def snapshot() -> tuple[str, tuple[float, float], list[dict]]:
    """Active window id, cursor position, and stacking-order windows in one KWin script call."""
    data = evaluate(
        "({active: workspace.activeWindow ? String(workspace.activeWindow.internalId) : '', "
        "pointer: [workspace.cursorPos.x, workspace.cursorPos.y], "
        "windows: workspace.stackingOrder.filter(w => w.normalWindow && !w.skipTaskbar).reverse().map(w => ({"
        "id: String(w.internalId), app: String(w.desktopFileName || w.resourceClass), cls: String(w.resourceClass), "
        "title: String(w.caption), x: w.frameGeometry.x, y: w.frameGeometry.y, w: w.frameGeometry.width, "
        "h: w.frameGeometry.height, minimized: w.minimized, active: w === workspace.activeWindow}))})")
    px, py = data["pointer"]
    return data["active"], (float(px), float(py)), data["windows"]


def app_window(pid: int, action: str) -> bool:
    """Our own window. hide: the window behind it gets the keyboard. show: back, but it does
    not take the keyboard. secret: the round button and its messages are not in the pictures
    that Claude gets, so that Claude does not react to them. False: nothing to do."""
    if action == "secret":
        return bool(evaluate(f"workspace.stackingOrder.filter(w => w.pid === {int(pid)} && !w.normalWindow)"
                             ".map(w => { w.excludeFromCapture = true; return 1; }).length"))
    return evaluate(f"""(() => {{
        const all = workspace.stackingOrder.filter(w => !w.deleted), own = all.find(w => w.pid === {int(pid)} && w.normalWindow);
        if (!own) return false;
        const next = all.filter(w => w !== own && w.normalWindow && !w.minimized && w.pid !== own.pid).slice(-1)[0] || null;
        const had = workspace.activeWindow;
        switch ({json.dumps(action)}) {{
            case "hide": if (own.minimized) return false; own.minimized = true; if (had === own) workspace.activeWindow = next; break;
            case "show": own.minimized = false; workspace.raiseWindow(own); if (had && had !== own) workspace.activeWindow = had; workspace.raiseWindow(own); break;
        }}
        return true; }})()""")


def dialogs() -> list[dict]:
    """Small windows that belong to another window and have an X: pop-ups."""
    return evaluate(
        "workspace.stackingOrder.filter(w => !w.deleted && !w.minimized && w.closeable && (w.transient || w.dialog || w.modal) && !w.popupWindow && !w.specialWindow && "
        "w.frameGeometry.width * w.frameGeometry.height < 0.4 * w.output.geometry.width * w.output.geometry.height)"
        ".map(w => ({id: String(w.internalId), pid: w.pid, app: String(w.desktopFileName || w.resourceClass), title: String(w.caption), "
        "x: w.frameGeometry.x, y: w.frameGeometry.y, w: w.frameGeometry.width, h: w.frameGeometry.height}))")


def title_at(x: float, y: float) -> dict | None:
    """{title, top: where its content begins} of the topmost window at this place."""
    return evaluate(
        "(w => w ? {title: String(w.caption), top: w.clientGeometry.y} : null)(workspace.stackingOrder.filter(w => !w.deleted && !w.minimized && !w.hidden && !w.desktopWindow && "
        "!w.excludeFromCapture && "
        f"w.frameGeometry.x <= {x:.0f} && {x:.0f} < w.frameGeometry.x + w.frameGeometry.width && w.frameGeometry.y <= {y:.0f} && {y:.0f} < w.frameGeometry.y + w.frameGeometry.height)"
        ".slice(-1)[0])")


def window_at(x: float, y: float) -> dict | None:
    """The topmost window at this place, dialogs and notifications too: {id, pid, note,
    closing: a window above it still fades out, below: ids of the windows under it}. Our own
    pointer (app.Pointer, 72 x 72) does not count: it stands on the button that was clicked."""
    found = evaluate(
        "workspace.stackingOrder.filter(w => !w.minimized && !w.hidden && !w.desktopWindow && !(w.excludeFromCapture && w.frameGeometry.width === 72 && w.frameGeometry.height === 72) && "
        f"w.frameGeometry.x <= {x:.0f} && {x:.0f} < w.frameGeometry.x + w.frameGeometry.width && "
        f"w.frameGeometry.y <= {y:.0f} && {y:.0f} < w.frameGeometry.y + w.frameGeometry.height)"
        ".map(w => ({id: String(w.internalId), pid: w.pid, note: w.notification || w.criticalNotification || false, gone: w.deleted || false}))")
    there = [w for w in found if not w["gone"]]
    if not there:
        return None
    top = there[-1]
    return {"id": top["id"], "pid": top["pid"], "note": top["note"], "closing": found[-1]["gone"], "below": [w["id"] for w in there[:-1]]}



TILES = {  # share of the free screen area: x, y, width, height
    "left": (0, 0, .5, 1), "right": (.5, 0, .5, 1), "top": (0, 0, 1, .5), "bottom": (0, .5, 1, .5),
    "top-left": (0, 0, .5, .5), "top-right": (.5, 0, .5, .5), "bottom-left": (0, .5, .5, .5),
    "bottom-right": (.5, .5, .5, .5),
}
WINDOW_ACTIONS = {"focus", "close", "minimize", "maximize", "restore", "fullscreen", "other-screen", *TILES}


def window_action(window_id: str, action: str) -> bool:
    """Change one window through KWin: no pointer, no animation to wait for."""
    if action not in WINDOW_ACTIONS:
        raise ValueError(f"unknown window action {action!r}")
    body = {
        "focus": "", "close": "w.closeWindow();", "minimize": "w.minimized = true;", "maximize": "w.fullScreen = false; w.setMaximize(true, true);",
        "restore": "w.fullScreen = false; w.setMaximize(false, false);", "fullscreen": "w.fullScreen = true;",
        "other-screen": "const s = workspace.screens; workspace.sendClientToScreen(w, s[(s.indexOf(w.output) + 1) % s.length]);",
    }.get(action)
    if body is None:
        x, y, width, height = TILES[action]
        body = ("w.fullScreen = false; w.setMaximize(false, false); const a = workspace.clientArea(KWin.MaximizeArea, w);"
                f"w.frameGeometry = {{x: a.x + a.width * {x}, y: a.y + a.height * {y}, "
                f"width: a.width * {width}, height: a.height * {height}}};")
    if action not in {"minimize", "close"}:
        body = "w.minimized = false; workspace.activeWindow = w;" + body
    return bool(evaluate(f"(() => {{ const w = workspace.stackingOrder.find(w => String(w.internalId) === "
                         f"{json.dumps(window_id)}); if (!w) return false; {body} return true; }})()"))


class WindowWatch:
    """Calls on_active(window) the moment a window gets the keyboard. A script stays in KWin and calls back to a D-Bus
    connection of its own, so nothing has to ask KWin again and again."""

    def __init__(self, on_active) -> None:
        self.on_active, self.conn, self.name, self._stop = on_active, None, f"skyclaude-watch-{uuid.uuid4().hex}", threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> "WindowWatch":
        from jeepney import MatchRule, new_method_return
        from jeepney.io.blocking import open_dbus_connection

        self.conn = open_dbus_connection(bus="SESSION")
        js = ("workspace.windowActivated.connect(function (w) { if (!w) return; "
              f'callDBus("{self.conn.unique_name}", "/skyclaude", "org.skyclaude.Bridge", "Active", JSON.stringify('
              "{id: String(w.internalId), pid: w.pid, title: String(w.caption), dialog: !!(w.dialog || w.modal || w.transient), "
              "client: [w.clientGeometry.x, w.clientGeometry.y, w.clientGeometry.width, w.clientGeometry.height]})); });\n"
              f'callDBus("{self.conn.unique_name}", "/skyclaude", "org.skyclaude.Bridge", "Ready", "");\n')
        fd, path = tempfile.mkstemp(suffix=".js", dir=os.environ.get("XDG_RUNTIME_DIR"))
        with os.fdopen(fd, "w") as fh:
            fh.write(js)
        try:
            sid = _call(self.conn, "/Scripting", "org.kde.kwin.Scripting", "loadScript", "ss", (path, self.name))[0]
            if sid < 0:
                raise KWinError("KWin refused the script")
            known = sid in _taken
            with self.conn.filter(MatchRule(type="method_call", interface="org.skyclaude.Bridge", member="Ready"), queue=deque()) as hello:
                _start(self.conn, sid)
                try:
                    self.conn.send(new_method_return(self.conn.recv_until_filtered(hello, timeout=CLASH_S)))
                except TimeoutError:
                    if not known:
                        _start(self.conn, sid, again=True)
        finally:
            os.unlink(path)
        self._thread = threading.Thread(target=self._run, name="skyclaude-windows", daemon=True)
        self._thread.start()
        return self

    def _run(self) -> None:
        from jeepney import HeaderFields, MessageType, new_method_return

        while not self._stop.is_set():
            try:
                msg = self.conn.receive(timeout=0.5)
            except TimeoutError:
                continue
            except Exception:
                return
            if msg.header.message_type is not MessageType.method_call:
                continue
            try:
                self.conn.send(new_method_return(msg))
            except Exception:
                return
            if msg.body and msg.header.fields.get(HeaderFields.member) == "Active":
                try:
                    self.on_active(json.loads(msg.body[0]) | {"t": time.monotonic()})
                except Exception:
                    pass

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(1.0)  # it reads the line: then nobody else may
        if self.conn is not None:
            try:
                _call(self.conn, "/Scripting", "org.kde.kwin.Scripting", "unloadScript", "s", (self.name,))
            except Exception:
                pass
            self.conn.close()
            self.conn = None
