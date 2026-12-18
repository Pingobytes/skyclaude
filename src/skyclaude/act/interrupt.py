"""Listen-only CGEvent tap: real user input interrupts the agent, Esc x2 kills.

The tap never modifies or blocks events (kCGEventTapOptionListenOnly). Our own
injected events carry OUR_TAG and are ignored. Needs Input Monitoring
permission; without it the tap cannot be created and we warn instead.
"""
from __future__ import annotations

import threading
import time
from typing import Callable

from ..desktop import IS_WINDOWS
from ..linux import IS_LINUX
from ..safety.killswitch import KillSwitch
from .quartz import OUR_TAG

ESC_KEYCODE = 53


class UserInputMonitor:
    def __init__(
        self,
        killswitch: KillSwitch,
        on_user_input: Callable[[str], None] | None = None,
        on_kill: Callable[[], None] | None = None,
    ):
        self.killswitch = killswitch
        self.on_user_input = on_user_input
        self.on_kill = on_kill
        self.last_user_input: float | None = None  # time.monotonic
        self.last_press: float | None = None  # the same, without mere mouse movement
        self.held: set = set()  # mouse buttons that the user holds down now
        self.user_events = 0
        self.error: str | None = None
        self._loop = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._stop = threading.Event()
        self.paused = False  # a confirmation dialog is open: only Esc twice counts
        self.on_key: Callable[[str, bool], None] | None = None  # quick write: ("rightctrl" | "rightalt" | "other", down)

    # Exposed for tests: feed a synthetic event description.
    def handle(self, kind: str, keycode: int | None, tagged: bool, now: float | None = None) -> None:
        if tagged:
            return
        now = time.monotonic() if now is None else now
        if kind == "key_down" and keycode == ESC_KEYCODE:
            if self.killswitch.on_escape(now) and self.on_kill:
                self.on_kill()
                return
        if self.paused:
            return
        self.last_user_input = now
        if kind != "mouse_move":
            self.last_press = now
        self.user_events += 1
        if self.on_user_input:
            self.on_user_input(kind)

    def key(self, name: str, down: bool) -> None:
        """A real key went down or up. Only the two quick write keys get a name; the rest is "other"."""
        if self.on_key is not None:
            self.on_key(name, down)

    def idle_for(self) -> float:
        if self.last_user_input is None:
            return float("inf")
        return time.monotonic() - self.last_user_input

    def hands_off_for(self) -> float:
        """Time since the last key, click or scroll. A mouse that only moves does not count."""
        if self.held:
            return 0.0
        return float("inf") if self.last_press is None else time.monotonic() - self.last_press

    def _run(self) -> None:
        if IS_LINUX or IS_WINDOWS:
            from ..desktop import part

            try:
                part("monitor").run(self, ESC_KEYCODE)
            except Exception as exc:
                self.error = f"cannot listen to the keyboard: {exc}"
                self._ready.set()
            return
        try:
            import Quartz as Q
        except Exception as exc:
            self.error = f"pyobjc Quartz unavailable: {exc}"
            self._ready.set()
            return
        kinds = {
            Q.kCGEventKeyDown: "key_down",
            Q.kCGEventLeftMouseDown: "mouse_down",
            Q.kCGEventRightMouseDown: "mouse_down",
            Q.kCGEventOtherMouseDown: "mouse_down",
            Q.kCGEventScrollWheel: "scroll",
            Q.kCGEventMouseMoved: "mouse_move",
            Q.kCGEventLeftMouseDragged: "mouse_drag",
        }
        mask = 0
        for t in kinds:
            mask |= Q.CGEventMaskBit(t)
        holder: dict = {}

        def callback(proxy, etype, event, refcon):
            if etype in (Q.kCGEventTapDisabledByTimeout, Q.kCGEventTapDisabledByUserInput):
                if holder.get("tap") is not None:
                    Q.CGEventTapEnable(holder["tap"], True)
                return event
            kind = kinds.get(etype)
            if kind:
                tagged = Q.CGEventGetIntegerValueField(event, Q.kCGEventSourceUserData) == OUR_TAG
                keycode = (
                    Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode) if kind == "key_down" else None
                )
                try:
                    self.handle(kind, keycode, tagged)
                except Exception:
                    pass
            return event

        tap = Q.CGEventTapCreate(
            Q.kCGSessionEventTap, Q.kCGHeadInsertEventTap, Q.kCGEventTapOptionListenOnly, mask, callback, None
        )
        if tap is None:
            self.error = "could not create event tap (grant Input Monitoring to your terminal app)"
            self._ready.set()
            return
        holder["tap"] = tap
        src = Q.CFMachPortCreateRunLoopSource(None, tap, 0)
        self._loop = Q.CFRunLoopGetCurrent()
        Q.CFRunLoopAddSource(self._loop, src, Q.kCFRunLoopCommonModes)
        Q.CGEventTapEnable(tap, True)
        self._ready.set()
        Q.CFRunLoopRun()

    def start(self) -> "UserInputMonitor":
        self._thread = threading.Thread(target=self._run, name="skyclaude-input-tap", daemon=True)
        self._thread.start()
        self._ready.wait(2.0)
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._loop is not None:
            import Quartz as Q

            Q.CFRunLoopStop(self._loop)
            self._loop = None
