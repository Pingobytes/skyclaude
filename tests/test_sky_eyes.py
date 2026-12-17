"""Local eyes: standing rules, "click the word", and their guards."""
from __future__ import annotations

import asyncio
import ctypes
import time
from types import SimpleNamespace

import pytest

from skyclaude import sky
from skyclaude.commands import Command, parse_line
from skyclaude.instant import InstantLane


@pytest.fixture(autouse=True)
def _sky(monkeypatch):
    monkeypatch.setattr("skyclaude.commands.sky_enabled", True)
    sky.enable_commands()


def test_whenever_is_parsed_and_checked():
    cmd = parse_line('whenever "Later" with "Update" click')
    assert (cmd.verb, cmd.args["text"], cmd.args["with"], cmd.args["do"]) == ("whenever", "Later", "Update", "click")
    assert parse_line('whenever "Build: finished" say "It is done."').args["say"] == "It is done."
    assert not isinstance(parse_line('whenever "xy" press nokey'), Command) and not isinstance(parse_line('whenever "xy" type "y"'), Command)
    chain = parse_line('tap "Next" "Details", "Later"')
    assert chain.args["texts"] == ["Next", "Details", "Later"] and not isinstance(parse_line('tap "Next" 5 5'), Command)
    gate = sky.SkyGate(None, mode="mutating", live=True)
    assert gate.needs_risk_check(cmd) and gate.needs_risk_check(parse_line('whenever "xy" press Enter'))
    assert not gate.needs_risk_check(parse_line('whenever "xy" say "y"'))
    assert gate.needs_risk_check(chain)
    assert gate.needs_risk_check(parse_line("press space"))  # it presses the button with the focus
    assert not gate.needs_risk_check(Command("tap", {"text": "Later"}, 'tap "Later"'))


def test_only_plain_labels_are_clicked_without_claude():
    lane = InstantLane(SimpleNamespace(find=lambda _t: None, find_open=lambda _t: None))
    for text, label in {"click Later": "Later", "tap on the Details button": "Details", "Please press the Save button.": "Save",
                        "click on Network settings": "Network settings"}.items():
        assert lane.split(text)[0][0].command.args["text"] == label, text
    for text in ("click send", "click Delete", "click it", "click the red one", "click OK", "tap Install now",
                 "click the second link", "click Place order", "click on the button next to the name", "press the Buy button", "click the x",
                 "click Close"):
        assert lane.split(text)[0] == [], text


class FakeEyes:
    size = (1920, 1080)

    def __init__(self, found=()):
        self.rules, self.found, self.asked_again = {}, list(found), 0

    def arm(self, rule):
        rule.id = len(self.rules) + 1
        self.rules[rule.id] = rule

    def again(self, _rule):
        self.asked_again += 1

    def forget(self, _rule):
        self.forgotten = True

    async def find(self, _text):
        return self.found, time.monotonic()


@pytest.fixture
def desk(monkeypatch):
    """(make an executor, list of clicks, the window under the pointer)"""
    clicks, over = [], {"id": "dialog", "pid": 1, "note": False}
    monkeypatch.setattr("skyclaude.desktop.kwin.window_at", lambda x, y: dict(over))
    monkeypatch.setattr("skyclaude.desktop.kwin.pointer", lambda: (7, 8))
    backend = SimpleNamespace(click_at=lambda x, y: clicks.append((x, y)), move_to=lambda x, y: clicks.append(("back", x, y)),
                              post=lambda ev: clicks.append(ev))

    def make(found=()):
        display = SimpleNamespace(x=100, y=0, width_pt=960, height_pt=540)  # scaled 200 %
        video = SimpleNamespace(eyes=FakeEyes(found), display=display)
        return sky.SkyExecutor(backend, SimpleNamespace(now=time.monotonic), SimpleNamespace(stopped=False), True, video, None)

    return make, clicks, over


def arm(ex, line='whenever "Later" click'):
    asyncio.run(ex._whenever(parse_line(line), None))
    return list(ex.video.eyes.rules.values())[-1].fire


def test_a_rule_clicks_and_gives_the_pointer_back(desk):
    make, clicks, over = desk
    ex, news = make(), []
    ex.on_rule = lambda *a: news.append(a)
    fire = arm(ex)
    fire(1000, 500, 40, 20, time.monotonic(), 0)
    assert clicks == [(100 + 510, 255), ("back", 7, 8)] and len(news) == 1
    fire(1000, 500, 40, 20, time.monotonic(), 1)  # the same window is still there: click again
    assert len(clicks) == 4
    over["id"] = "what was behind"
    fire(1000, 500, 40, 20, time.monotonic(), 2)
    assert len(clicks) == 4


def test_a_moving_window_gets_one_click(desk):
    make, clicks, _ = desk
    fire = arm(make())
    fire(1000, 500, 40, 20, time.monotonic(), 0)
    fire(1004, 508, 40, 20, time.monotonic(), 0)
    assert len(clicks) == 2  # one click, and the pointer back
    fire(300, 200, 40, 20, time.monotonic(), 0)  # another one, at another place
    assert len(clicks) == 4


def test_the_same_rule_again_is_one_rule(desk):
    ex = desk[0]()
    arm(ex), arm(ex)
    assert len(ex.video.eyes.rules) == 1
    arm(ex, 'whenever "Skip" click')
    assert len(ex.video.eyes.rules) == 2


def test_a_closing_window_gets_no_click(desk, monkeypatch):
    make, clicks, over = desk
    monkeypatch.setattr(sky, "GHOST_S", 0.1)
    ex = make()
    fire = arm(ex)
    over.update(id="pop-up", below=["main"])
    fire(1000, 500, 40, 20, time.monotonic(), 0)
    clicks.clear()
    over.update(id="main", below=[], closing=True)  # it fades out: its text is still there
    fire(1300, 800, 40, 20, time.monotonic(), 0)
    over["closing"] = False  # the window is gone, but the picture is old
    fire(1300, 800, 40, 20, time.monotonic(), 0)
    assert not [c for c in clicks if c[0] != "back"]
    time.sleep(0.5)
    assert ex.video.eyes.asked_again  # it asks for a new picture
    fire(1300, 800, 40, 20, time.monotonic(), 0)  # still there: a real button of the window behind
    assert len([c for c in clicks if c[0] != "back"]) == 1


def test_a_rule_leaves_our_own_window_and_your_hands_alone(desk):
    make, clicks, over = desk
    ex = make()
    fire = arm(ex)
    over["pid"] = next(iter(sky.OWN))
    fire(1, 1, 9, 9, time.monotonic(), 0)
    over["pid"], ex.user_idle = 1, lambda: 0.1
    fire(1, 1, 9, 9, time.monotonic(), 0)
    time.sleep(0.25)
    assert not clicks and ex.video.eyes.asked_again == 1  # it looks again when your hands are off
    ex.user_idle = lambda: 9.0
    ex.should_stop = lambda: True
    fire(1, 1, 9, 9, time.monotonic(), 0)
    assert not clicks


def test_tap_needs_exactly_one_place(desk):
    make, clicks, _ = desk
    for found, good in (([], False), ([[0, 0, 20, 20]], True), ([[0, 0, 20, 20], [90, 90, 20, 20]], False)):
        clicks.clear()
        res = asyncio.run(make(found).execute(Command("tap", {"text": "Later"}, 'tap "Later"'), None))
        assert bool(clicks) == good and bool(res.error) != good


def test_a_tap_that_fails_goes_to_claude():
    class S:
        ring = SimpleNamespace(newest=lambda: SimpleNamespace(width=1280, height=720))
        lane, busy, ran = InstantLane(SimpleNamespace(find=lambda _t: None, find_open=lambda _t: None)), False, []

        async def instant(self, step, _t):
            self.ran.append(step.command.raw)
            return None if step.command.args["text"] == "Details" else "ok"

    async def go():
        s = S()
        ear = sky.Listener(s, None)
        want = "click Details and then click More"
        assert await ear.heard("Claude, click Later, click Details and click More.", final=True) == want
        assert await ear.heard("Claude, click Later, click Details and click More.", final=True) == want
        assert s.ran == ['tap "Later"', 'tap "Details"'] and ear.done == ["ok"]

    asyncio.run(go())


def test_invented_speech_is_ignored():
    assert sky.invented("Claude, open the calculator and then calculate 12 times 34.", 1.0)
    assert sky.invented("Claude, thank you.", 0.9)
    assert not sky.invented("Claude, open the calculator.", 1.3) and not sky.invented("Claude.", 0.4)
    assert not sky.invented("Claude, what time is it?", 1.8)
    assert InstantLane(SimpleNamespace(find=lambda t: t, find_open=lambda t: t)).split(sky.VOICE_PROMPT)[0] == []


# ---------------------------------------------------------------- the reader itself
@pytest.fixture(scope="module")
def eyes_mod():
    pytest.importorskip("cv2")
    try:
        ctypes.CDLL("libtesseract.so.5")
    except OSError:
        pytest.skip("no Tesseract")
    from skyclaude.linux import eyes_worker

    return eyes_worker


def screen(*texts):
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont

    im = Image.new("L", (1200, 700), 240)
    for x, y, text in texts:
        ImageDraw.Draw(im).text((x, y), text, fill=20, font=ImageFont.load_default(22))
    return np.array(im)


def rule(text, label=True, near="", n=1):
    return {"id": n, "text": text, "with": near, "label": label}


def test_reader_finds_buttons_again_and_again(eyes_mod):
    hits = []
    eyes = eyes_mod.Eyes(lambda **m: hits.append(m["hit"]))
    eyes.rules = [rule("Later")]
    empty, popup = screen((40, 40, "Build: running")), screen((40, 40, "Build: running"), (600, 400, "Later"))
    eyes.look(screen((40, 40, "We do this later today")), 0.0)
    eyes.look(empty, 1.0)
    assert hits == []  # a word in a sentence is not a button
    eyes.look(popup, 2.0)
    assert len(hits) == 1 and abs(hits[0][1] - 600) < 8 and hits[0][5:] == [2.0, 0]
    eyes.look(empty, 3.0)
    eyes.look(popup, 3.1)
    assert len(hits) == 1  # it flickers while it closes
    time.sleep(eyes_mod.SETTLE_S)
    eyes.look(empty, 4.0)
    eyes.look(popup, 5.0)
    assert len(hits) == 2
    time.sleep(eyes_mod.RETRY_S)
    eyes.retry(popup, 6.0)
    assert len(hits) == 3 and hits[-1][-1] == 1


def test_a_word_of_a_sentence_is_not_the_button(eyes_mod):
    find = eyes_mod.Eyes.locate
    line = [("it", 957, 524, 14, 7), ("later.", 1005, 522, 23, 9)]  # "or" between them was not read
    button = ("Later", 849, 559, 24, 7)
    assert find([*line, button], "Later", True) == [button[1:]]
    assert find(line, "Later", True) == [] and find(line, "Later", True, False) and find(line, "later", True)
    assert find([("save", 849, 559, 24, 7)], "Save", True)  # s and S look the same
    assert not find([("to", 815, 559, 12, 7), ("save.", 849, 559, 24, 7)], "Save", True)


def test_reader_reads_the_whole_line_and_the_condition(eyes_mod):
    hits = []
    eyes = eyes_mod.Eyes(lambda **m: hits.append(m["hit"][0]))
    eyes.rules = [rule("Build: finished", label=False), rule("Later", near="Update", n=2)]
    eyes.look(screen((40, 40, "Build: running 10 %")), 0.0)
    eyes.look(screen((40, 40, "Build: finished, 3 warnings")), 1.0)
    assert hits == [1]
    eyes.look(screen((40, 40, "Build: finished, 3 warnings"), (600, 400, "Later"), (560, 330, "Meeting at nine")), 2.0)
    assert hits == [1]
    eyes.look(screen((40, 40, "Build: finished, 3 warnings")), 3.0)
    eyes.look(screen((40, 40, "Build: finished, 3 warnings"), (600, 400, "Later"), (560, 330, "Update ready")), 4.0)
    assert hits == [1, 2]


# ---------------------------------------------------------------- chains
class Pages(FakeEyes):
    """Shows one label after the other; a click opens the next page."""

    def __init__(self, video, clicks, labels):
        super().__init__()
        self.video, self.clicks, self.labels = video, clicks, labels

    async def find(self, text):
        n = sum(1 for c in self.clicks if c[0] != "back")
        return ([[0, 0, 20, 20]] if n < len(self.labels) and self.labels[n] == text else []), time.monotonic()


def chain(make, clicks, labels, line):
    ex = make()
    ex.video.changed_at, ex.video.quiet_for = time.monotonic() + 1e6, lambda: 1.0
    ex.video.eyes = Pages(ex.video, clicks, labels)
    return ex, asyncio.run(ex.execute(parse_line(line), SimpleNamespace(width=960, height=540)))


def test_a_chain_clicks_each_button_when_it_is_there(desk, monkeypatch):
    make, clicks, _ = desk
    monkeypatch.setattr(sky, "CHAIN_STEP_S", 0.2)
    ex, res = chain(make, clicks, ["One", "Two", "Two", "Six"], 'tap "One" "Two" "Two" "Six"')
    assert not res.error and ex.taps == 4 and clicks[-1] == ("back", 7, 8)
    clicks.clear()
    ex, res = chain(make, clicks, ["One", "Other"], 'tap "One" "Two" "Six"')
    assert ex.taps == 1 and "0 places with the text 'Two'; clicked before it: One" in res.error


def test_two_places_are_reported_in_pixels_of_the_picture(desk, monkeypatch):
    make, clicks, _ = desk
    monkeypatch.setattr(sky, "CHAIN_STEP_S", 0.0)
    ex = make([[0, 0, 20, 20], [200, 100, 20, 20]])
    ex.video.changed_at, ex.video.quiet_for = 0.0, lambda: 0.0
    res = asyncio.run(ex.execute(parse_line('tap "Edit"'), SimpleNamespace(width=960, height=540)))
    assert not clicks and "2 places" in res.error and "5 5, 105 55" in res.error


def test_find_reads_only_what_changed(eyes_mod):
    eyes = eyes_mod.Eyes(lambda **_m: None)
    first, second = screen((40, 40, "Options"), (600, 400, "Later")), screen((40, 40, "Options"), (600, 400, "Details"))
    assert len(eyes.find(first, "Later")) == 1
    read, words = [], eyes.words
    eyes.words = lambda gray, box, zoom=1: read.append(box) or words(gray, box, zoom)
    assert len(eyes.find(second, "Details")) == 1 and all(w * h < 60_000 for _x, _y, w, h in read)
    n = len(read)
    assert len(eyes.find(second, "Options")) == 1 and len(read) == n


def test_no_click_if_another_button_is_there_now(desk):
    make, clicks, over = desk
    ex = make()
    fire = arm(ex, "whenever dismiss click")
    item = SimpleNamespace(name="Allow", role="button", x=600, y=245, w=40, h=20)
    ex.names = SimpleNamespace(items=[item], read=lambda: None)
    over["id"] = "a new pop-up"
    fire(1000, 500, 40, 20, time.monotonic() - 1.0, 0)  # the old picture shows "Dismiss" there
    assert clicks == []
    item.name = "Not now"
    fire(1000, 500, 40, 20, time.monotonic(), 0)
    assert clicks[0] == (610, 255)


def test_two_places_on_a_still_screen_do_not_wait(desk, monkeypatch):
    """It waited 4 s after a scroll, with the same button in each row."""
    make, clicks, _ = desk
    monkeypatch.setattr(sky, "CHAIN_STEP_S", 4.0)
    ex = make([[0, 0, 20, 20], [200, 100, 20, 20]])
    ex.last_action, ex.video.changed_at, ex.video.quiet_for = (time.monotonic(),) * 2, 0.0, lambda: 1.0
    began = time.monotonic()
    res = asyncio.run(ex.execute(parse_line('tap "Edit"'), SimpleNamespace(width=960, height=540)))
    assert not clicks and "2 places" in res.error and time.monotonic() - began < 1
