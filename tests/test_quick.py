"""The quick mind (linux/quick.py) and the reactor (linux/react.py), with stand-ins for the model and the desktop."""
import http.client
import threading
import time

import pytest

from skyclaude.commands import parse_line
from skyclaude.linux import quick, react
from skyclaude.linux.eyes_worker import lines
from skyclaude.linux.quick import Choice, Line, Quick, decide, serious
from skyclaude.linux.react import News, Reactor
from skyclaude.sky import enable_commands


@pytest.fixture(autouse=True)
def all_commands():
    enable_commands()


def test_the_command():
    ok = parse_line('expect "the database is down" press "sound the alarm"')
    assert ok.args == {"when": "the database is down", "press": "sound the alarm"}
    assert parse_line('expect "somebody else calls" nothing').args["press"] == "nothing"
    assert parse_line('expect "a password is needed" press ASK').args["press"] == "ask"
    assert getattr(parse_line('expect "the database is down"'), "verb", "") != "expect"


def answers(truth=1.0, means=1.0, best=0):
    """A model that always finds the first line and the button number `best`."""
    def pick(state, text, options):
        at = 0 if text.startswith("What happened") else best
        return [0.97 if i == at else 0.01 for i in range(len(options))]
    return (lambda state, text: means if text.startswith("Does pressing") else truth), pick


ALARM = [Line("the database is down", "sound the alarm"), Line("a disk is nearly full", "acknowledge")]


def test_decide():
    buttons = ["Acknowledge", "Sound alarm"]
    got = decide(*answers(best=1), ALARM, "CRITICAL", "db-main is not responding", buttons)
    assert (got.do, got.button, got.line) == ("press", 1, ALARM[0])
    assert decide(*answers(truth=0.2, best=1), ALARM, "", "hello", buttons).do == "unsure"
    assert decide(*answers(means=0.1, best=1), ALARM, "", "hello", buttons).do == "unsure"
    assert decide(*answers(), [Line("somebody else calls", "nothing")], "", "Bob", buttons).do == "nothing"
    assert decide(*answers(), [Line("a password is needed", "ask")], "", "Password", buttons).do == "ask"
    assert decide(*answers(), ALARM, "", "no buttons here", []).do == "unsure"


def test_only_the_questions_that_can_change_the_answer():
    asked = []
    yes, pick = answers(best=1)
    count = lambda state, text: asked.append(text) or yes(state, text)  # noqa: E731
    got = decide(count, pick, ALARM, "CRITICAL", "db-main is not responding", ["Acknowledge", "Sound alarm"])
    assert got.do == "press" and len(asked) == 2  # the second line cannot win: its chance is below the score of the first
    asked.clear()
    # the second line is as likely as the first one, and the truth question is better for it: it wins
    def tied(state, text, options):
        return [0.5, 0.5, 0.0] if text.startswith("What happened") else pick(state, text, options)
    swap = lambda state, text: 0.2 if "database" in text else 1.0  # noqa: E731
    got = decide(swap, tied, ALARM, "", "x", ["Acknowledge", "Sound alarm"])
    assert got.line == ALARM[1]
    # "Does pressing" is not asked if the button is wrong or about money anyway
    asked.clear()
    pick = answers(best=0)[1]
    decide(count, pick, [Line("the game asks something", "go on")], "Out of chips", "Get more", ["Buy chips", "Leave table"])
    assert not [t for t in asked if t.startswith("Does pressing")]


def test_no_money_if_claude_did_not_say_so():
    line = Line("the game asks something", "go on")
    assert decide(*answers(), [line], "Out of chips", "Get more", ["Buy chips", "Leave table"]).do == "unsure"
    assert serious(line, "Continue", "Trial", "Then €5.99 a month")
    assert not serious(line, "No thanks", "Trial", "Then €5.99 a month")
    assert not serious(Line("the seller asks for payment", "pay now"), "Pay now", "", "")


def test_no_means_a_button_that_says_no():
    got = decide(*answers(best=0), [Line("the app asks for a rating", "close")], "Do you like it?", "", ["Rate now", "Not now"])
    assert got.button == 1


def test_lines_of_text():
    words = [("world", 60, 10, 50, 12, "world"), ("Hello", 5, 11, 50, 12, "Hello"), ("Below", 5, 40, 50, 12, "Below")]
    assert [t for t, _ in lines(words)] == ["Hello world", "Below"]


class Connection:
    """Closed by the server after a silence."""

    def __init__(self, fails):
        self.fails, self.closed = fails, 0

    def request(self, *_):
        if self.fails:
            self.fails -= 1
            raise http.client.RemoteDisconnected("silent too long")

    def getresponse(self):
        return self

    def read(self):
        return b'{"answers": {"a": {"noul": 0.9}}}'

    def close(self):
        self.closed += 1


class Process:
    def poll(self):
        return None

    def kill(self):
        pass

    wait = kill


def test_a_closed_connection_is_opened_again():
    q = Quick()
    q.proc, q.line = Process(), Connection(1)
    assert q.yes("x", "y?") == 0.9 and q.ready()
    q.line.fails = 2
    with pytest.raises(RuntimeError, match="stopped"):
        q.yes("x", "y?")
    assert not q.ready()


class Mind:
    def __init__(self, got):
        self.got, self.asked = got, []

    def decide(self, lines, title, text, buttons):
        self.asked.append((title, text, buttons))
        return self.got


@pytest.fixture
def desktop(monkeypatch):
    here = {"id": "w1", "pid": 1, "below": [], "closing": False, "title": "Alert", "top": 30}
    monkeypatch.setattr(react.kwin, "window_at", lambda x, y: here)
    monkeypatch.setattr(react.kwin, "title_at", lambda x, y: here if here["id"] else None)
    return here


def reactor(mind, **kw):
    clicks, said = [], []
    parts = {"stopped": lambda: False, "idle": lambda: 9.0} | kw
    r = Reactor(mind, None, lambda x, y: (x, y), lambda x, y: clicks.append((x, y)), parts["stopped"], parts["idle"], lambda *a: said.append(a))
    r.lines = {n.when: n for n in ALARM}
    return r, clicks, said


def news(**kw):
    """A dialog with a title bar that the text reader also read."""
    rows = [("Alert vA xX", (10, 8, 200, 14)), ("db-main is down", (10, 50, 200, 14)), ("Acknowledge Sound alarm", (10, 100, 200, 14))]
    labels = [("Alert", (10, 8, 50, 14)), ("vA xX", (160, 8, 50, 14)), ("Acknowledge", (10, 100, 90, 14)), ("Sound alarm", (110, 100, 90, 14))]
    return News(**({"lines": rows, "labels": labels, "box": (0, 0, 220, 120), "t": time.monotonic()} | kw))


def test_it_clicks_once_and_not_the_title_bar(desktop):
    mind = Mind(Choice("press", 1, ALARM[0], 0.9, 50))
    r, clicks, said = reactor(mind)
    r.handle(news())
    r.handle(news())
    assert mind.asked == [("Alert", "db-main is down", ["Acknowledge", "Sound alarm"])]
    assert clicks == [(155, 107)] and len(said) == 1


def test_it_leaves_the_unclear_to_claude_and_asks_once(desktop):
    mind = Mind(Choice("unsure", -1, ALARM[0], 0.4, 50))
    r, clicks, said = reactor(mind)
    r.handle(news())
    r.handle(news())
    assert len(mind.asked) == 1 and not clicks and not said


@pytest.mark.parametrize("change", [{"id": None}, {"closing": True}, {"title": "Password required"}])
def test_it_does_not_click_there(desktop, change):
    desktop.update(change)
    r, clicks, _ = reactor(Mind(Choice("press", 1, ALARM[0], 0.9, 50)))
    r.handle(news())
    assert not clicks


def test_your_stop_and_your_hands_come_first(desktop):
    mind = Mind(Choice("press", 1, ALARM[0], 0.9, 50))
    r, clicks, _ = reactor(mind, stopped=lambda: True)
    r.handle(news())
    r, more, _ = reactor(mind, idle=lambda: 0.0)
    r.handle(news(t=time.monotonic() - 4))
    assert not clicks and not more


def test_no_lines_no_thread(desktop):
    r, _, _ = reactor(Mind(Choice("unsure")))
    r.add(ALARM[0])
    assert r._thread.is_alive()
    r.clear()
    r._thread.join(2)
    assert not r._thread.is_alive() and threading.active_count() >= 1


def test_not_installed(monkeypatch, tmp_path):
    monkeypatch.setattr(quick, "SERVER", tmp_path / "none")
    assert "not installed" in quick.why_not()
    with pytest.raises(RuntimeError, match="not installed"):
        Quick().start()


def test_the_exception_wins():
    rules = [Line("a browser tab starts playing audio", "mute tab"), Line("the recording studio tab makes sound", "nothing")]
    assert decide(*answers(best=1), rules, "Tab playing sound", "Recording Studio: live", ["Go to tab", "Mute tab"]).do == "unsure"
    assert decide(*answers(best=1), rules, "Tab playing sound", "StreamHub: rain", ["Go to tab", "Mute tab"]).do == "press"


def test_fast_brain_parse_and_safety():
    from skyclaude.linux.fast_brain import parse_response

    def fake_resp(why, act, btn, logprob=-0.01):
        return {
            "choices": [{
                "message": {"content": f'{{"why": "{why}", "act": {str(act).lower()}, "btn": "{btn}"}}'},
                "logprobs": {"content": [{"token": str(act).lower(), "logprob": logprob}]},
            }]
        }

    # Confident match -> press
    c = parse_response(fake_resp("Friday matches", True, "Decline"), "Decline Friday meetings", "Calendar", "Vendor demo, Friday 15:00", ["Accept", "Decline"], 120.0)
    assert c.do == "press" and c.button == 1
    # Low confidence -> unsure (escalates to Claude)
    c = parse_response(fake_resp("maybe", True, "Decline", logprob=-0.5), "Decline Friday meetings", "Calendar", "Vendor demo, Friday 15:00", ["Accept", "Decline"], 120.0)
    assert c.do == "unsure"
    # Serious button (money/payment not in goal) -> unsure (escalates to Claude)
    c = parse_response(fake_resp("buy", True, "Buy chips"), "Play poker", "Out of chips", "Buy for $4.99", ["Buy chips", "Leave"], 120.0)
    assert c.do == "unsure"
    # Condition not met -> nothing
    c = parse_response(fake_resp("Wed != Fri", False, "NOTHING"), "Decline Friday meetings", "Calendar", "Sprint retro, Wednesday 10:00", ["Accept", "Decline"], 120.0)
    assert c.do == "nothing"


def test_reactor_falls_back_to_tier2_when_tier1_unsure(desktop):
    class FakeFast:
        def ready(self):
            return True

        def decide(self, goal, title, text, buttons):
            return Choice("press", 1, Line("tier2 match", buttons[1]), 0.99, 150.0)

    r, clicks, said = reactor(Mind(Choice("unsure", -1, None, 0.3, 35)))
    r.fast = FakeFast()
    r.goal = "Sound the alarm when db is down"
    r.handle(news())
    assert clicks == [(155, 107)] and len(said) == 1
