"""Listen-only watch of real keyboards and mice in /dev/input.

Feeds UserInputMonitor.handle(): Esc twice stops the agent and any other
input pauses it. Keys are not stored or logged, and devices are not grabbed.
"""
from __future__ import annotations

import select
import time

from .uinput import DEVICE_PREFIX

RESCAN_S = 2.0
MOVE_UNITS = 6  # ignore sensor jitter smaller than this ...
MOVE_WINDOW_S = 0.3  # ... within this time
KEY_NAMES = {97: "rightctrl", 100: "rightalt"}  # evdev KEY_RIGHTCTRL, KEY_RIGHTALT


def user_devices(known: dict | None = None) -> dict:
    """path -> InputDevice for keyboards, mice and touchpads that are not ours."""
    from evdev import InputDevice, list_devices
    from evdev import ecodes as e

    known = known if known is not None else {}
    paths = set(list_devices())
    for path in set(known) - paths:
        known.pop(path).close()
    for path in paths - set(known):
        try:
            dev = InputDevice(path)
        except OSError:
            continue
        keys = set(dev.capabilities().get(e.EV_KEY, []))
        if dev.name.startswith(DEVICE_PREFIX) or not keys & {e.KEY_ESC, e.BTN_LEFT, e.BTN_TOUCH}:
            dev.close()
            continue
        known[path] = dev
    return known


def can_see_keyboard(devices: dict) -> bool:
    from evdev import ecodes as e

    return any(e.KEY_ESC in d.capabilities().get(e.EV_KEY, []) for d in devices.values())


class Jitter:
    """True once pointer motion in the window adds up to a real movement."""

    def __init__(self) -> None:
        self.start = 0.0
        self.total = 0

    def moved(self, amount: int, now: float) -> bool:
        if now - self.start > MOVE_WINDOW_S:
            self.start, self.total = now, 0
        self.total += abs(amount)
        return self.total >= MOVE_UNITS


def run(monitor, esc_keycode: int) -> None:
    """Thread body for UserInputMonitor on Linux."""
    try:
        from evdev import ecodes as e

        devices = user_devices()
        if not can_see_keyboard(devices):
            monitor.error = ("cannot read the keyboard in /dev/input (add yourself to the input group: "
                             "sudo usermod -aG input $USER, then log out and in)")
    except Exception as exc:
        monitor.error = f"evdev unavailable: {exc}"
        devices = {}
    if monitor.error:
        for dev in devices.values():
            dev.close()
        monitor._ready.set()
        return
    monitor._ready.set()
    jitter = Jitter()
    scanned = time.monotonic()
    while not monitor._stop.is_set():
        if time.monotonic() - scanned > RESCAN_S:
            user_devices(devices)
            scanned = time.monotonic()
        by_fd = {d.fd: p for p, d in devices.items()}
        ready, _, _ = select.select(list(by_fd), [], [], 0.2)
        for fd in ready:
            path = by_fd[fd]
            try:
                events = list(devices[path].read())
            except OSError:  # unplugged
                devices.pop(path).close()
                monitor.held = {h for h in monitor.held if h[0] != path}
                continue
            for ev in events:
                kind, code = None, None
                if ev.type == e.EV_KEY and ev.code < e.BTN_MISC and ev.value in (0, 1):
                    monitor.key(KEY_NAMES.get(ev.code, "other"), bool(ev.value))
                if ev.type == e.EV_KEY and ev.code >= e.BTN_MISC:
                    (monitor.held.add if ev.value else monitor.held.discard)((path, ev.code))
                if ev.type == e.EV_KEY and ev.value == 1:
                    if ev.code < e.BTN_MISC:
                        kind, code = "key_down", esc_keycode if ev.code == e.KEY_ESC else -1
                    else:
                        kind = "mouse_down"
                elif ev.type == e.EV_REL:
                    if ev.code in (e.REL_X, e.REL_Y):
                        kind = "mouse_move" if jitter.moved(ev.value, time.monotonic()) else None
                    elif ev.code in (e.REL_WHEEL, e.REL_HWHEEL):
                        kind = "scroll"
                if kind:
                    try:
                        monitor.handle(kind, code, False)
                    except Exception:
                        pass
    for dev in devices.values():
        dev.close()
