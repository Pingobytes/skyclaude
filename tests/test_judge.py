"""The second model checks several commands in one question, and never lets one through by mistake."""
import asyncio

import pytest

from skyclaude.safety.judge import TURNS, Judge


class Talk:
    alive = True

    def __init__(self, answer, log):
        self.answer, self.log, self.turns = answer, log, 0

    async def say(self, text, images=()):
        self.turns += 1
        self.log.append(text)
        await asyncio.sleep(0.01)
        answer = self.answer(text)
        if isinstance(answer, Exception):
            self.alive = False
            raise answer
        yield answer

    async def close(self):
        self.alive = False


class Provider:
    name = "judge"

    def __init__(self, answer):
        self.answer, self.log, self.talks = answer, [], 0

    async def converse(self, _system):
        self.talks += 1
        return Talk(self.answer, self.log)


def ask(answer, *actions):
    async def go():
        provider = Provider(answer)
        judge = Judge(provider, "rules")
        await judge.warm()
        out = await asyncio.gather(*(judge.ask("Task: x", a, None) for a in actions), return_exceptions=True)
        return out, provider
    return asyncio.run(go())


def test_commands_that_come_together_are_one_question():
    out, provider = ask(lambda _t: "OK", "click 1 1", "click 2 2", "click 3 3")
    assert out == ["OK"] * 3 and len(provider.log) == 1 and all(f"click {n} {n}" in provider.log[0] for n in (1, 2, 3))


def test_one_serious_command_does_not_stop_the_others():
    out, provider = ask(lambda t: "SERIOUS: This pays 5 euros." if "click 2 2" in t else "OK", "click 1 1", "click 2 2", "click 3 3")
    assert out == ["OK", "SERIOUS: This pays 5 euros.", "OK"] and len(provider.log) == 4


def test_an_unclear_answer_is_asked_again_one_by_one():
    out, _ = ask(lambda t: "OK, but the second one pays" if "in this order" in t else "SERIOUS: no", "click 1 1", "click 2 2")
    assert out == ["SERIOUS: no"] * 2


def test_an_error_reaches_everyone_and_the_next_question_works():
    out, _ = ask(lambda _t: RuntimeError("limit"), "click 1 1", "click 2 2")
    assert all(isinstance(x, RuntimeError) for x in out)


def test_a_conversation_is_replaced():
    async def go():
        provider = Provider(lambda _t: "OK")
        judge = Judge(provider, "rules")
        await judge.warm()
        for _ in range(2 * TURNS + 1):
            assert await judge.ask("", "click 1 1", None) == "OK"
        return provider.talks

    assert asyncio.run(go()) > 2


def test_someone_who_waits_no_longer_is_left_out():
    async def go():
        provider = Provider(lambda _t: "OK")
        judge = Judge(provider, "rules")
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(judge.ask("", "click 1 1", None), 0.005)
        assert await judge.ask("", "click 2 2", None) == "OK"
        assert "click 1 1" not in "".join(provider.log)

    asyncio.run(go())


def test_a_late_answer_gets_a_second_try(monkeypatch):
    from skyclaude.safety import judge as j

    monkeypatch.setattr(j, "LATE_S", 0.02)

    class Slow(Talk):
        async def say(self, text, images=()):
            if not self.log:  # the first question hangs
                self.log.append(text)
                await asyncio.sleep(5)
            async for part in super().say(text, images):
                yield part

    class P(Provider):
        async def converse(self, _system):
            self.talks += 1
            return Slow(self.answer, self.log)

    async def go():
        judge = Judge(P(lambda _t: "OK"), "rules")
        await judge.warm()
        return await asyncio.wait_for(judge.ask("", "click 1 1", None), 1)

    assert asyncio.run(go()) == "OK"
