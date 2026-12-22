"""Faults in the order of things that independent reviewers found: voice, withdrawn words, old pictures, films."""
import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402

from skyclaude import sky  # noqa: E402
from skyclaude.linux.apps import App, AppIndex  # noqa: E402
from skyclaude.sky_live import Words  # noqa: E402
from skyclaude.linux.names import Item  # noqa: E402

from test_hands import desk  # noqa: E402, F401
from test_sky import FakeSession, FakeStt, check  # noqa: E402
from test_sky_live import Names, make, run_job, sky_commands  # noqa: E402, F401


def session():
    own = AppIndex([])
    own.apps.append(App("KCalc", "/x/kcalc.desktop", frozenset({"kcalc", "calculator"}), frozenset({"kcalc", "calculator"})))
    return FakeSession(own)


def say(*sentences, wake=False, s=None):
    """(text, final, silent), ... of one sentence"""
    s = s or session()

    async def go():
        ear = sky.Listener(s, None, wake=wake)
        return [await ear.heard(*x) for x in sentences]

    return s.ran, asyncio.run(go()), s


# ---------------------------------------------------------------------- voice

def test_nobody_is_heard_while_the_screen_is_locked(monkeypatch):
    from skyclaude.audio import vad

    class Vad:
        _silent_ms = 0

        def __init__(self, rate):
            pass

        def feed(self, kind, _voiced=None):
            return [SimpleNamespace(kind=kind, pcm=bytes(160000))]

    monkeypatch.setattr(vad, "EnergyVAD", Vad)
    monkeypatch.setattr("skyclaude.audio.clean.HighPass", lambda rate: lambda pcm: pcm)  # the sound is text here

    async def talk():
        async def chunks():
            for kind in ("start", "end"):
                yield kind, 16000

        s = session()
        await sky.Listener(s, FakeStt("Claude, open the calculator"), wake=True).run(chunks())
        return s.ran

    assert asyncio.run(talk()) == ['open "KCalc"']
    monkeypatch.setattr(sky.Listener, "locked", staticmethod(lambda: True))
    assert asyncio.run(talk()) == []


def test_a_breath_changes_the_meaning():
    ran, _, _ = say(("Mute", True), ("Mute the microphone", True))
    assert ran == ["system sound off", "system sound on", "system microphone off"]


def test_a_breath_never_repeats_what_adds_up():
    ran, _, _ = say(("Scroll down", True), ("Scroll up", True))
    assert len(ran) == 1


def test_stop_counts_only_after_a_pause():
    _, _, s = say(("Stop", False, False), ("Stop the music", True))
    assert s.stops == 0
    _, _, s = say(("Stop", False, True))
    assert s.stops == 1


def test_the_judge_may_forget_the_colon():
    for answer in ("SERIOUS", "SERIOUS This pays.", "Serious - this pays.", "**SERIOUS**: This pays."):
        action, asked = check(answer, "click 5 5", "Task: x")
        assert action == "deny" and len(asked) == 1, answer


# ---------------------------------------------------------------------- tasks

def test_words_that_are_taken_back_end_the_job_and_the_answer():
    async def go():
        async def slow():
            await asyncio.sleep(0.1)
            return "press Escape"

        brain, cut = make([slow]), []
        brain.talk.interrupt = lambda: cut.append(1)
        loop = asyncio.create_task(brain.live())
        job = brain.hear(Words("delete", hold=asyncio.Event()))
        await asyncio.sleep(0.05)
        assert brain.withdraw() and cut == [1]
        assert (await asyncio.wait_for(job, 2))[0] == "withdrawn" and brain.executor.ran == []
        # taken back before Claude saw them
        job = brain.hear(Words("delete", hold=asyncio.Event()))
        assert brain.withdraw()
        assert (await asyncio.wait_for(job, 1))[0] == "withdrawn"
        loop.cancel()
        await asyncio.gather(loop, return_exceptions=True)

    asyncio.run(go())


def test_a_request_during_the_last_check_is_not_lost():
    async def slow():
        await asyncio.sleep(0.2)
        return 'done "opened"'

    brain = make(['click 50 50\ndone "opened"', slow, "press F5", 'done "both"'])

    async def during(b):
        while len(b.talk.asked) < 2:
            await asyncio.sleep(0.01)
        b.hear(Words("and reload it"))

    assert asyncio.run(run_job(brain, Words("open it"), during=during))[0] == "done"
    assert "press F5" in brain.executor.ran and any("and reload it" in a for a in brain.talk.asked)


def test_a_later_click_on_a_new_button_is_checked_again():
    """"Next" opened another page, and "Pay now" is at its place."""
    brain = make(["click 20 70\nclick 20 70", 'done "ok"'])
    brain.names = Names(Item("button", "Next", 0, 50, 100, 40, "a"))
    brain.gate.risky = {"click 20 70"}
    run_one = brain.executor.execute

    async def execute(cmd, frame):
        res = await run_one(cmd, frame)
        if cmd.raw == "click 20 70":
            brain.names.items = [Item("button", "Pay now", 0, 50, 100, 40, "a")]
            brain.video.show("#ffffff")
        return res

    brain.executor.execute = execute
    asyncio.run(run_job(brain, Words("x")))
    assert brain.executor.ran.count("click 20 70") == 1


def test_interrupt_is_one_message():
    from skyclaude.providers.claude_code import Conversation

    sent = []
    talk = Conversation.__new__(Conversation)
    talk.proc = SimpleNamespace(returncode=None, stdin=SimpleNamespace(write=sent.append))
    talk.busy, talk.cut, talk.turns = True, False, 3
    assert talk.interrupt() and not talk.interrupt()
    assert len(sent) == 1 and b'"interrupt"' in sent[0]
    talk.busy, talk.cut = False, False
    assert not talk.interrupt()  # no answer runs


# ---------------------------------------------------------------------- eyes

def mask(*box):
    m = Image.new("L", (40, 30))
    m.paste(255, box)
    return m


def test_a_film_does_not_hide_that_the_screen_is_still():
    linux = pytest.importorskip("skyclaude.linux.video")
    film, button = mask(0, 0, 10, 10), mask(25, 20, 30, 25)
    video = SimpleNamespace(changes=[(n, 9.0 + n / 10, film) for n in range(1, 10)], changed_at=9.9)
    still = linux.Still(video, 10.0)
    video.changes.append((10, 10.1, film))
    assert still.last() == float("-inf")  # only the film
    video.changes.append((11, 10.2, button))
    video.changes.append((12, 10.3, film))
    assert still.last() == 10.2


def test_without_a_film_each_change_counts():
    linux = pytest.importorskip("skyclaude.linux.video")
    video = SimpleNamespace(changes=[], changed_at=9.0)
    still = linux.Still(video, 10.0)
    assert still.last() == float("-inf")
    video.changed_at = 10.5
    assert still.last() == 10.5


def test_names_of_a_window_that_went_away_are_forgotten():
    names = pytest.importorskip("skyclaude.linux.names")
    n = names.Names.__new__(names.Names)
    n._lock, n._n, n.items, n.window = threading.Lock(), 0, [Item("button", "Next", 0, 0, 9, 9, "a")], "a"
    n._alive = lambda: True
    n.desk = SimpleNamespace(active_place=lambda: None)
    assert n.read() == [] and n.items == [] and n.window == ""


# ---------------------------------------------------------------------- hands

def test_numbers_expire(desk):
    hands = desk[0].hands if isinstance(desk, tuple) else desk.hands
    hands.marks, hands.shown = [1, 2], time.monotonic()
    assert hands.state().marks == 2
    hands.shown -= 61
    assert hands.state().marks == 0


def test_stop_ends_tell_me_when(desk):
    s = desk[0] if isinstance(desk, tuple) else desk
    gone = []
    s.video = SimpleNamespace(eyes=SimpleNamespace(disarm=lambda *r: gone.extend(r)))
    s.hands.told = ["rule"]
    s.hands.stop()
    assert gone == ["rule"] and s.hands.told == []
