"""A safety question that you answer with your voice."""
import asyncio
import time
from types import SimpleNamespace

import pytest

from skyclaude import sky
from skyclaude.commands import parse_line


class Desk(sky.Session):
    """Only the parts of a session that the question needs."""

    def __init__(self, risky=False, click=None):
        self.gate = SimpleNamespace(rule_check=lambda cmd: "a rule" if risky else None)
        self.click, self.hint, self.closed, self.lines, self.stops, self.plans = click, "", False, [], 0, []
        self.lane = SimpleNamespace(split=lambda text, size, partial=False: ([], text), short=None)
        self.ring = SimpleNamespace(newest=lambda: SimpleNamespace(width=1280, height=720))
        self.task, self.active_at, self.out = None, float("-inf"), self.lines.append

    async def _box(self, cmd, verdict, hint):
        self.hint = hint
        try:
            await asyncio.sleep(0.02 if self.click is not None else 60)
            return self.click
        finally:
            self.closed = True

    def stop_task(self):
        self.stops += 1

    def plan(self, text, done, hold=None):
        self.plans.append(text)


async def ask(desk, *words, before=False):
    """Opens the question, says the words, and gives the answer (None: still open)."""
    q = asyncio.create_task(desk.ask_user(parse_line("click 10 10"), SimpleNamespace(reason="risk")))
    await asyncio.sleep(0)
    ear = sky.Listener(desk, None)
    for text in words:
        ear.reset()
        ear.began = time.monotonic() + (-1 if before else 1)
        rest = await ear.heard(text, final=True)
        if rest:
            await ear.finish(rest, text)
    done, _ = await asyncio.wait({q}, timeout=0.6)
    if done:
        return q.result()
    q.cancel()
    await asyncio.gather(q, return_exceptions=True)
    return None


@pytest.mark.parametrize("words", ["do it", "Yes, do it.", "Go ahead!", "yeah go ahead please", "OK, do it now.", "Confirm.", "yes please"])
def test_a_clear_yes(words):
    desk = Desk()
    assert asyncio.run(ask(desk, words)) is True and desk.closed and not desk.plans and desk.question is None


@pytest.mark.parametrize("words", ["no", "No.", "No, don't do it.", "don't", "nope, leave it", "do not do that"])
def test_a_no(words):
    desk = Desk()
    assert asyncio.run(ask(desk, words)) is False and desk.closed and not desk.plans


@pytest.mark.parametrize("words", ["yeah", "yes", "okay", "right", "do it like that one over there", "I will do it later", "he said go ahead", "yes the dog is out"])
def test_other_words_are_no_yes(words):
    assert asyncio.run(ask(Desk(), words)) is None


def test_a_yes_from_before_the_question_does_not_count():
    assert asyncio.run(ask(Desk(), "do it", before=True)) is None
    assert asyncio.run(ask(Desk(), "no", before=True)) is False


def test_a_command_that_can_delete_files_needs_a_click():
    desk = Desk(risky=True)
    assert asyncio.run(ask(desk, "do it")) is None and "do it" not in desk.hint
    assert asyncio.run(ask(Desk(risky=True), "no")) is False
    assert asyncio.run(ask(Desk(risky=True, click=True))) is True


def test_the_click_counts_as_before():
    assert asyncio.run(ask(Desk(click=True))) is True
    assert asyncio.run(ask(Desk(click=False))) is False


def test_a_new_order_closes_the_question_and_stop_stops():
    desk = Desk()
    assert asyncio.run(ask(desk, "open the mail instead")) is False and desk.plans == ["open the mail instead"]
    desk = Desk()
    asyncio.run(ask(desk, "stop"))
    assert desk.stops == 1


def test_without_a_question_the_words_are_a_request():
    async def go():
        desk = Desk()
        ear = sky.Listener(desk, None)
        assert await ear.heard("go ahead and do it", final=True) == "go ahead and do it"

    asyncio.run(go())
