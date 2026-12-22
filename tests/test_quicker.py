"""No wait that is not needed: strokes, guessed waits, a busy program, and safety questions with a clear answer."""
import asyncio
import time
from types import SimpleNamespace

import pytest
from PIL import Image
from test_sky_live import make, run_job

from skyclaude import sky
from skyclaude.act.events import HeldState, plan_events
from skyclaude.commands import Command, parse_line
from skyclaude.linux.names import Item
from skyclaude.safety.plain import closes_tab, in_browser, in_paint, own_words
from skyclaude.sky_live import ASKS_WAIT, Words

WEB = "google-chrome Harbour Radio - Google Chrome"
MAIL = "thunderbird Inbox"


@pytest.fixture(autouse=True)
def verbs():
    sky.enable_commands()


def test_browser_by_name():
    assert in_browser(WEB) and in_browser("org.mozilla.firefox Boats") and in_browser("x Boats – Google Chrome for Testing")
    assert not in_browser(MAIL) and not in_browser("kate chrome tips.txt - Kate")


@pytest.mark.parametrize("text, request_, ok", [
    ("train times\n", "such for train times in a new tab", True),
    ("https://www.harbour-radio.example/live\n", "open harbour radio example live", True),
    ("train times 4711-secret\n", "search for train times", False),
    ("evil.example/?q=inbox\n", "read my inbox", False),
    ("javascript:alert(1)\n", "type javascript alert 1", False),
    ("\n", "search for boats", False),
])
def test_only_your_own_words_go_to_the_address_line(text, request_, ok):
    assert own_words(text, request_) is ok


@pytest.mark.parametrize("raw, before, request_, window, ok", [
    ("press ctrl+w", [], "close this tab", WEB, True),
    ("press ctrl+w", ['tap "Boats"'], "please close the boats tab", WEB, True),
    ("press ctrl+w", ["press ctrl+w"], "close the tabs", WEB, False),
    ("press ctrl+w", [], "close all tabs except the first", WEB, False),
    ("press ctrl+w", [], "show me the tab", WEB, False),
    ("press ctrl+w", [], "close this tab", MAIL, False),
    ("press ctrl+shift+w", [], "close this tab", WEB, False),
])
def test_closing_one_tab(raw, before, request_, window, ok):
    assert closes_tab(raw, before, request_, window) is ok


@pytest.mark.parametrize("line, ok", [("drag 1 2 3 4", True), ("press b", True), (r'type "50\n"', True), (r'type "#D2A0C1FF\n"', True), (r'type "hello\n"', False),
                                      ("press return", False), ("press forwarddelete", False), ("press ctrl+s", False), (r'type "face\n"', False)])
def test_only_drawing_in_a_paint_program(line, ok):
    cmd = parse_line(line)
    assert in_paint(cmd.verb, cmd.raw, "com.github.PintaProject.Pinta Boat") is ok
    assert not in_paint(cmd.verb, cmd.raw, "dolphin Pinta")


def test_more_strokes_are_quick_and_the_first_is_not():
    flat = SimpleNamespace(to_global=lambda x, y: (x, y))
    slow = plan_events(parse_line("drag 0 0 80 40"), flat, HeldState())
    cmd = parse_line("drag 0 0 80 40")
    cmd.args["stroke"] = True
    quick = plan_events(cmd, flat, HeldState())
    wait = lambda evs: sum(e.ms for e in evs if e.kind == "sleep")  # noqa: E731
    assert wait(slow) == 146 and wait(quick) < 30
    assert [(e.kind, e.x, e.y) for e in quick if e.kind != "sleep"][-2:] == [("mouse_drag", 80, 40), ("mouse_up", 80, 40)]


class Names:
    window, t = "a", float("inf")

    def __init__(self, place, items):
        self.place, self.items = place, items
        self.seen = None


def brain(place, items=(), task="draw a boat"):
    b = make([])
    b.names, b.active, b.task, b.asked = Names(place, list(items)), "a", task, []

    async def risk(cmd, frame, context):
        b.asked.append(cmd.raw)
        return sky.Verdict("allow", "", 0.0, 1.0, "haiku")

    b._risk = risk
    return b


async def strokes(b, n=5):
    frame = SimpleNamespace(width=320, height=200, display=None, scale=1.0)
    b._named_item = lambda *_: None
    return [await b._assess(parse_line(f"drag {10 + i} 10 {60 + i} 60"), frame, "Task") for i in range(n)]


@pytest.fixture
def flat(monkeypatch):
    monkeypatch.setattr("skyclaude.sky_live.Mapping", SimpleNamespace(for_frame=lambda f: SimpleNamespace(to_global=lambda x, y: (x, y))))


def test_one_question_for_all_strokes(flat):
    board = brain(WEB, [Item("button", "Undo", 200, 0, 40, 20)])
    assert all(v.action == "allow" for v in asyncio.run(strokes(board))) and len(board.asked) == 1
    paint = brain("com.github.PintaProject.Pinta Boat")
    asyncio.run(strokes(paint))
    assert not paint.asked


@pytest.mark.parametrize("place, items, task", [
    ("org.kde.dolphin Holiday", [Item("button", "Back", 200, 0, 40, 20)], "tidy up"),  # it moves files
    (WEB, [Item("list item", "Report.pdf", 0, 0, 100, 40)], "tidy up"),  # a row is under it
    (WEB, [Item("button", "Undo", 200, 0, 40, 20)], "delete these"),
    ("systemsettings Display", [Item("button", "Undo", 200, 0, 40, 20)], "make it nicer"),
    (WEB, [], "draw a boat"),  # it is not known what is there
])
def test_each_drag_is_asked_if_it_can_move_something(flat, place, items, task):
    b = brain(place, items, task)
    asyncio.run(strokes(b, 3))
    assert len(b.asked) == 3


class Video:
    def __init__(self, *changes):
        """changes: (after s, share of the screen)"""
        self.t0, self.all = time.monotonic(), changes

    def _now(self):
        return [(i + 1, self.t0 + at, share) for i, (at, share) in enumerate(self.all) if self.t0 + at <= time.monotonic()]

    @property
    def changes(self):
        out = []
        for n, t, share in self._now():
            mask = Image.new("L", (100, 10))
            mask.paste(255, (0, 0, round(100 * share), 10))
            out.append((n, t, mask))
        return out

    def quiet_for(self):
        return time.monotonic() - max([t for _n, t, _s in self._now()], default=self.t0 - 9)


def waited(video, limit=1.0):
    me = SimpleNamespace(video=video, last_action=(video.t0, video.t0), should_stop=lambda: False)
    began = time.monotonic()
    asyncio.run(sky.SkyExecutor._wait(me, limit))
    return time.monotonic() - began


def test_a_guessed_wait_ends_when_the_page_is_there():
    assert 0.45 < waited(Video((0.1, 0.6))) < 0.8
    assert waited(Video((0.1, 0.01))) > 0.95  # only the button moved
    assert waited(Video()) > 0.95
    assert waited(Video(*[(i / 10, 0.3) for i in range(12)])) > 0.95  # it still moves


@pytest.mark.parametrize("words, exact", [("wait ten seconds and then press it", True), ("press it after 5 secs", True), ("open the settings", False), ("play the second song", False)])
def test_a_time_that_you_named_counts(words, exact):
    assert bool(ASKS_WAIT.search(words)) is exact
    b = make(['done "ok"', 'done "ok"'])
    asyncio.run(run_job(b, Words(words)))
    assert b.executor.exact_wait is exact


def places(sure, find):
    async def look(text):
        await asyncio.sleep(find[0])
        if find[1] is None:
            raise asyncio.TimeoutError
        return find[1], 1.0

    def named(_text):
        time.sleep(sure[0])
        return sure[1] if isinstance(sure[1], list) else next(sure[1])

    me = SimpleNamespace(names=object(), _sure=named, _named=lambda _t: [], video=SimpleNamespace(eyes=SimpleNamespace(find=look)), _global=lambda x, y: (x, y))
    began = time.monotonic()

    async def go():
        got = await sky.SkyExecutor._places(me, "Boats")
        return got[0], time.monotonic() - began

    return asyncio.run(go())


def test_a_busy_program_does_not_stop_the_click(monkeypatch):
    monkeypatch.setattr(sky, "SURE_S", 0.05)
    monkeypatch.setattr(sky.kwin, "window_at", lambda x, y: {"id": "a", "pid": -1})
    box = [1, 2, 3, 4]
    assert places((0.0, [box]), (0.0, []))[0] == [box]
    found, s = places((0.6, []), (0.05, [box]))  # the picture answers first
    assert found == [box] and s < 0.4
    assert places((0.2, [box]), (0.0, []))[0] == [box]  # the picture has nothing: wait for the program
    assert places((0.2, [box]), (0.0, None))[0] == [box]
    assert places((0.0, []), (0.0, None))[0] == []  # neither: no crash
    late = iter([[], [], [box]])
    found, s = places((0.0, late), (2.0, None))  # the page comes while the picture is still read
    assert found == [box] and s < 1.0


@pytest.mark.parametrize("texts, asked", [(["Boats", "Pause"], 0), (["Boats", "Play all"], 0), (["Boats", "Send"], 1), (["Boats", "Unmute"], 1), (["Report", "Pause"], 1)])
def test_a_tab_and_pause_need_no_question(flat, texts, asked):
    b = brain(WEB, [Item("page tab", "Boats", 0, 0, 90, 20), Item("page tab", "Report", 90, 0, 90, 20), Item("button", "Report", 0, 90, 90, 20)], "pose it")

    async def go():
        b.active = "a"
        return await b._assess(Command("tap", {"texts": texts, "text": texts[0]}, "tap"), SimpleNamespace(width=320, height=200, display=None), "Task")

    assert asyncio.run(go()).action == "allow" and len(b.asked) == asked


@pytest.mark.parametrize("cells, still", [(2, True), (40, False)])
def test_a_blinking_cursor_is_no_change(cells, still):
    def mask(n):
        m = Image.new("L", (160, 90))
        for i in range(n):
            m.putpixel((i % 160, i // 160), 255)
        return m

    now = time.monotonic()
    changes = [(1, now - 5.0, mask(9000))] + [(2 + i, now - 4.0 + i * 0.5, mask(cells)) for i in range(8)]
    me = SimpleNamespace(video=SimpleNamespace(changes=changes, quiet_for=lambda: 0.5))
    assert (sky.SkyExecutor._still_for(me) >= sky.GIVE_UP_S) is still
    assert sky.SkyExecutor._still_for(SimpleNamespace(video=SimpleNamespace(quiet_for=lambda: 0.5))) == 0.5  # Windows
