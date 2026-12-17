import asyncio

import pytest
from PIL import Image

from skyclaude.act.interrupt import ESC_KEYCODE, UserInputMonitor
from skyclaude.act.keys import KEY_CODES
from skyclaude.brain.prompt import SYSTEM_PROMPT
from skyclaude.commands import parse_line
from skyclaude.linux import IS_LINUX
from skyclaude.linux.confirm import accepted
from skyclaude.linux.monitor import Jitter
from skyclaude.linux.screen import SpectacleBackend, crop_display
from skyclaude.linux.uinput import char_key, clipboard_type, key_name, notches, text_runs
from skyclaude.safety.gate import SafetyGate
from skyclaude.safety.killswitch import KillSwitch
from skyclaude.types import DisplayGeometry

linux_only = pytest.mark.skipif(not IS_LINUX, reason="Linux only")


@linux_only
def test_every_key_exists_in_evdev():
    from evdev import ecodes

    for key in set(KEY_CODES) - {"fn"}:
        assert key_name(key) in ecodes.ecodes, key
    with pytest.raises(ValueError):
        key_name("fn")


def test_characters():
    assert char_key("a") == ("a", False) and char_key("A") == ("a", True)
    assert char_key("?") == ("/", True) and char_key("-") == ("-", False)
    assert char_key("\n") == ("return", False)
    assert all(char_key(chr(c)) for c in range(32, 127))
    assert char_key("é") is None and char_key("²") is None
    assert text_runs("café ok") == [(True, "caf"), (False, "é"), (True, " ok")]


def test_scroll_notches():
    assert notches(0) == 0 and notches(-1) == -1 and notches(1) == 1
    assert notches(-10) == -4  # 400 px


def test_crop_uses_the_monitor_offset_and_picture_scale():
    full = Image.new("RGB", (400, 200))
    full.paste((255, 0, 0), (200, 100, 400, 200))
    d = DisplayGeometry(1, 100, 50, 100, 50, 1.0)
    out = crop_display(full, d, (0, 0, 200, 100))
    assert out.size == (200, 100) and out.getpixel((0, 0)) == (255, 0, 0)


def test_hidden_apps_are_refused_not_ignored():
    with pytest.raises(RuntimeError, match="exclude-app"):
        SpectacleBackend(["org.example"])


def test_confirm_needs_a_deliberate_yes():
    assert accepted(1, 2.0)
    assert not accepted(1, 0.05)  # kdialog failed
    assert not any(accepted(code, 2.0) for code in (0, 2, -6, None))


def test_jitter():
    j = Jitter()
    assert not j.moved(1, 10.0) and not j.moved(-1, 10.1)
    assert not j.moved(1, 11.0)
    assert j.moved(9, 11.1)


def test_paused_monitor_still_stops_on_escape():
    seen, ks = [], KillSwitch()
    m = UserInputMonitor(ks, on_user_input=seen.append)
    m.paused = True
    m.handle("mouse_down", None, False, now=1.0)
    assert seen == []
    m.handle("key_down", ESC_KEYCODE, False, now=1.1)
    m.handle("key_down", ESC_KEYCODE, False, now=1.5)
    assert ks.stopped


@linux_only
def test_linux_prompt_and_gate():
    assert "macOS" not in SYSTEM_PROMPT and "Spotlight" not in SYSTEM_PROMPT and "KRunner" in SYSTEM_PROMPT
    for line in ("press alt+f4", "press ctrl+q", "press shift+forwarddelete", "press ctrl+shift+v"):
        assert asyncio.run(SafetyGate(None).assess(parse_line(line))).action == "confirm", line


def test_clipboard_type_prefers_text_then_picture():
    assert clipboard_type(["text/html", "text/plain"]) == "text/plain"
    assert clipboard_type(["application/x-foo", "image/png"]) == "image/png"
    assert clipboard_type(["application/x-foo"]) == "application/x-foo"
    assert clipboard_type([]) is None


def test_locked_screen_blocks_input_but_not_release(monkeypatch):
    from types import SimpleNamespace

    from skyclaude.act.events import OSEvent
    from skyclaude.linux import uinput

    b = uinput.UInputBackend.__new__(uinput.UInputBackend)
    b.e, b._unlocked_at, keys = SimpleNamespace(), float("-inf"), []
    b._key = lambda name, down: keys.append((name, down))
    monkeypatch.setattr(uinput, "screen_locked", lambda: True)
    for ev in (OSEvent("key_down", key="a"), OSEvent("unicode", text="secret"), OSEvent("mouse_down")):
        with pytest.raises(RuntimeError, match="locked"):
            b.post(ev)
    b.post(OSEvent("key_up", key="shift"))
    assert keys == [("shift", False)]


def test_equal_digits_in_a_calculation_are_not_lost(monkeypatch):
    import time

    from skyclaude.linux import uinput

    b = uinput.UInputBackend.__new__(uinput.UInputBackend)
    b._tapped, taps = {}, []
    monkeypatch.setattr(b, "_caps_lock", lambda: False)
    monkeypatch.setattr(b, "_refuse_when_locked", lambda: None)
    monkeypatch.setattr(b, "_tap", lambda name, shift=False: taps.append((name, time.monotonic())))
    b._type("77*29=")
    sevens = [t for name, t in taps if name == "7"]
    assert len(taps) == 6 and sevens[1] - sevens[0] >= uinput.SAME_KEY_S * 0.95
    taps.clear()
    b._type("hello 77")  # normal text stays fast
    assert taps[-1][1] - taps[0][1] < 0.1


def test_numbers_in_a_text_field_are_typed_fast(monkeypatch):
    import time

    from skyclaude.linux import uinput

    b = uinput.UInputBackend.__new__(uinput.UInputBackend)
    b._tapped, b.in_field, taps = {}, True, []
    monkeypatch.setattr(b, "_caps_lock", lambda: False)
    monkeypatch.setattr(b, "_refuse_when_locked", lambda: None)
    monkeypatch.setattr(b, "_tap", lambda name, shift=False: taps.append((name, time.monotonic())))
    b._type("500.00")
    assert len(taps) == 6 and taps[-1][1] - taps[0][1] < 0.1
