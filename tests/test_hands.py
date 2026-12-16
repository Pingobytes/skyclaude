"""Direct control by voice: what is understood, and that it does not touch the wrong thing."""
import asyncio
import time
from types import SimpleNamespace as NS

import pytest

from skyclaude import commands, hands
from skyclaude.commands import parse_line
from skyclaude.hands import Hands, State, Told
from skyclaude.instant import InstantLane
from skyclaude.linux.names import Item
from skyclaude.sky import SPOKEN, Listener, enable_commands

LANE = InstantLane(NS(find=lambda _n: None, find_open=lambda _n: None, is_browser=lambda _a: False, usual=lambda _k: None))


@pytest.fixture(autouse=True)
def sky_commands():
    before = set(commands.MUTATING)
    enable_commands()
    yield
    commands.sky_enabled = False
    commands.MUTATING.clear()
    commands.MUTATING.update(before)


def one(text, **now):
    LANE.now = lambda: State(**now)
    try:
        steps, rest = LANE.split(text)
        return (steps[0].command.raw, steps[0]) if len(steps) == 1 and not rest else (None, None)
    finally:
        LANE.now = State


@pytest.mark.parametrize("words, want", [
    ("Paste that.", "press ctrl+v"), ("close tab", "press ctrl+w"), ("new line", "press shift+return"), ("minimize", "window minimize"),
    ("go full screen", "window fullscreen"), ("scroll down three times", "scroll 640 360 0 600 x3"), ("press tab five times", "press tab x5"),
    ("scroll right", "scroll 640 360 600 0"), ("scroll down a lot", "scroll 640 360 0 1800"), ("scroll up a bit", "scroll 640 360 0 -240"),
    ("click", "left click x1 at the pointer"), ("double click here", "left click x2 at the pointer"), ("right click", "right click x1 at the pointer"),
    ("Double click Documents", 'double click "Documents"'), ("right-click on the file budget", 'right click "file budget"'),
    ("show numbers", "numbers"), ("mouse grid", "grid"), ("start scrolling down", "roll down"), ("keep scrolling up", "roll up"),
    ("select the last word", "press ctrl+shift+left"), ("delete the previous word", "press ctrl+backspace"), ("go to the end of the line", "press end"),
    ("make that bold", "press ctrl+b"), ("go to tab three", "tab 3"), ("the first tab", "tab 1"), ("duplicate this tab", "press ctrl+l; press option+return"),
    ("find salt and pepper on this page", 'press ctrl+f; type "salt and pepper"'), ("go to the address bar", "press ctrl+l"), ("bookmark this page", "press ctrl+d"),
    ("press the down arrow", "press down"), ("press control shift t", "press ctrl+shift+t"), ("press down five times", "press down x5"),
    ("stop listening", "mic off"), ("what can I say?", "help"), ("show all windows", "overview"), ("next desktop", "desktop next"),
    ("go to desktop two", "desktop 2"), ("move this window to the next desktop", "send next"), ("cancel the timer", "timers off"),
    ("how much time is left on my timer", "timers"), ("turn bluetooth off", "bluetooth off"), ("turn on do not disturb", "quiet on"),
    ("keep this window on top", "above"), ("start dictation", "dictate"), ("scratch that", "scratch"),
    ("tell me when the word finished appears", 'tell me when "finished" appears'), ("let me know when it says Copy complete", 'tell me when "Copy complete" appears'),
    ("go back three times", "press alt+left x3"), ("raise the volume twice", "system volume up x2"),
])
def test_runs_here(words, want):
    assert one(words)[0] == want


@pytest.mark.parametrize("words", [
    "again", "a little more", "faster", "five", "click 5", "number seven", "click it", "click send", "click on the red one", "double click on it",
    "press the buy button", "press send twice", "close this window five times", "press enter three times", "press a", "press charges against him",
    "find my keys on this page", "tell me when the build is done", "tell me when Anna writes", "paste the link in the chat", "cut the video at two minutes",
    "go to desktop ninety", "delete that", "new line of shoes", "help me write an email", "show me the numbers for last month", "type this again",
    "find out what is in this file", "select the second line", "bookmark the hotel for me on booking", "tab 12", "scroll to the comments",
])
def test_needs_claude(words):
    assert one(words)[0] is None


def test_short_words_count_only_if_they_refer_to_something():
    assert one("Five.", marks=20)[0] == "number 5" and one("twenty one", marks=20)[0] is None
    assert one("four five", marks=99)[0] == one("forty-five", marks=99)[0] == one("45", marks=99)[0] == "number 45"
    assert one("four thirty", marks=99)[0] is None
    assert one("double click seven", marks=9)[0] == "double number 7" and one("to", marks=9)[0] == "number 2"
    assert one("do that again", again=True)[0] == "again" and one("repeat that three times", again=True)[0] == "again x3"
    assert one("a little more", again=True)[0] is None and one("a little more", more=True)[0] == "again"
    assert one("faster", rolling=True)[0] == "faster"


def test_keys_that_can_send_or_lose_something_get_the_safety_check():
    for words in ("press enter", "press space", "press delete", "press alt f4", "press control q"):
        raw, step = one(words)
        assert raw and not step.plain, words
    for words in ("press the down arrow", "press control c", "press control z"):
        assert one(words)[1].plain, words


class Backend:
    def __init__(self):
        self.log = []

    def click_at(self, x, y, pause=0):
        self.log.append(("click", x, y))

    def move_to(self, x, y):
        self.log.append(("move", x, y))

    def post(self, ev):
        self.log.append((ev.kind, ev.text if ev.kind == "unicode" else ev.button if "mouse" in ev.kind else ev.dy))

    def _tap(self, key):
        self.log.append(("tap", key))


@pytest.fixture
def desk(monkeypatch):
    items = [Item("button", "Save", 10, 10, 40, 20, "w"), Item("button", "Delete all", 100, 10, 40, 20, "w"), Item("link", "News", 10, 50, 40, 20, "w")]
    checks = []

    async def check(cmd, frame, context):
        checks.append((cmd.raw, context))
        return NS(action="deny", reason="no")

    async def in_text_field():
        return True
    s = NS(live=True, backend=Backend(), names=NS(read=lambda: s.items, place="org.kde.kate note", window="w"), items=items, checks=checks, in_text_field=in_text_field,
           gate=NS(check=check), executor=NS(should_stop=lambda: False, last_action=None, alarms=[]), killswitch=NS(stopped=False),
           monitor=NS(hands_off_for=lambda: float("inf")), video=NS(quiet_for=lambda: 0.0, eyes=None),
           ring=NS(newest=lambda: NS(width=1000, height=1000, display=NS(x=0, y=0, width_pt=1000, height_pt=1000))))
    monkeypatch.setattr(hands, "kwin", NS(pointer=lambda: (500, 500), active_id=lambda: "w", active_window=lambda: ("kate", "")))
    monkeypatch.setenv("SKYCLAUDE_APP", "1")
    s.hands = Hands(s)
    return s


def run(*steps):
    async def go():
        return [await x for x in steps]
    return asyncio.run(go())


def cmd(text, **now):
    LANE.now = lambda: State(**now)
    try:
        return LANE.split(text)[0][0].command
    finally:
        LANE.now = State


def test_a_number_clicks_its_button_and_the_numbers_go_away(desk, capsys):
    run(desk.hands.do(cmd("show numbers")), desk.hands.do(cmd("three", marks=3)))
    assert ("click", 30, 60) in desk.backend.log and not desk.hands.marks and not desk.checks
    assert capsys.readouterr().out.strip().endswith("@marks []")


def test_a_number_on_a_serious_button_asks_first(desk):
    run(desk.hands.do(cmd("show numbers")))
    with pytest.raises(hands.Denied):
        run(desk.hands.do(cmd("two", marks=3)))
    assert desk.checks and "Delete all" in desk.checks[0][1] and not [x for x in desk.backend.log if x[0] == "click"]


def test_a_page_that_moved_gets_new_numbers_and_no_click(desk):
    run(desk.hands.do(cmd("show numbers")))
    desk.items = [Item(i.role, i.name, i.x, i.y + 30, i.w, i.h, "w") for i in desk.items]
    with pytest.raises(Told):
        run(desk.hands.do(cmd("one", marks=3)))
    assert not desk.backend.log and desk.hands.marks[0].y == 40


def test_a_click_on_something_unknown_asks_the_safety_check(desk):
    with pytest.raises(hands.Denied):
        run(desk.hands.do(cmd("click")))
    assert desk.checks[0][0] == "click 500 500"


def test_scratch_that_removes_only_its_own_text(desk):
    h = desk.hands
    h.did(parse_line('type "hello"'))
    run(h.do(cmd("scratch that")))
    assert desk.backend.log == [("tap", "delete")] * 5
    h.did(parse_line('type "hello"'))
    desk.monitor.hands_off_for = lambda: 0.0  # you typed since then
    with pytest.raises(RuntimeError):
        run(h.do(cmd("scratch that")))


def test_again_repeats_the_last_step_but_never_a_risky_one(desk):
    h = desk.hands
    h.did(parse_line("scroll 1 1 0 600"))
    assert h.state().again and h.state().more
    for raw in ("press return", "press ctrl+w", "window close", 'type "a"'):
        h.did(parse_line(raw))
        assert not h.state().again, raw


def test_scrolling_goes_on_until_you_say_stop_or_use_your_hands(desk):
    async def go():
        h = desk.hands
        h.notch_s = .3
        await h.do(cmd("start scrolling down"))
        h.notch_s = .01
        await asyncio.sleep(.1)
        assert h.state().rolling and h.stop()
        await asyncio.sleep(.02)
        n = len(desk.backend.log)
        await asyncio.sleep(.05)
        assert 0 < n == len(desk.backend.log) and desk.backend.log[0] == ("scroll", -1)
    asyncio.run(go())


def test_dictation_writes_corrects_and_obeys(desk):
    said = []

    async def instant(step, _asked):
        said.append(step.command.raw)
        if step.command.verb == "hands":
            await desk.hands.do(step.command)
    desk.instant, desk.out = instant, print

    async def go():
        h = desk.hands
        await h.do(cmd("start dictation"))
        ear = Listener(desk, None)
        h._press = lambda _l: asyncio.sleep(0)
        await ear.write("I like red")
        await ear.write("I like bread.")  # a better transcript of the same sentence
        text = [x for x in desk.backend.log]
        ear.reset()
        await ear.write("New line. And then stop dictation")
        return text, h.dictating
    log, on = asyncio.run(go())
    assert log == [("unicode", "I like red ")] + [("tap", "delete")] * 4 + [("unicode", "bread. ")]
    assert said == ["press shift+return", "dictate off"] and not on and ("unicode", "And then ") in desk.backend.log


def test_a_new_line_of_shoes_is_text():
    assert SPOKEN.split("we have a new line of shoes") == ["we have a new line of shoes"]
    assert SPOKEN.split("Dear Anna, new paragraph. I hope") == ["Dear Anna,", "new paragraph", "I hope"]


def test_the_timer_tells_how_long(desk, monkeypatch):
    monkeypatch.setattr(hands, "system", NS(timers=lambda: [125.4], cancel_timers=lambda: 1))
    desk.executor.alarms = [(time.time() + 4000, NS(cancel=lambda: None))]
    assert run(desk.hands.do(cmd("how much time is left on the timer")), desk.hands.do(cmd("cancel all timers"))) == ["2 min 5 s left.", "2 timers are cancelled."]
