"""Asks the second, fast model about steps that could be serious.

Three open conversations are kept ready, so no check waits for a program to
start. Commands that arrive together are checked in one question. If the
answer is not a clear OK, each of them gets its own question.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from ..types import Frame

LANES = 3
GATHER_S = 0.03  # Claude writes the next lines this quickly
LATE_S = 0.9  # most answers come in 0.6 s, some need 4 s: then a second conversation gets the same question
TURNS = 8  # then a fresh conversation: old pictures must not count
NOTE = "Judge only the action named here, on the picture of this message. Earlier messages are over."


@dataclass
class Ask:
    context: str
    action: str
    frame: Frame | None
    answer: asyncio.Future = field(default_factory=lambda: asyncio.get_running_loop().create_future())
    alone: bool = False


def clear(answer: str) -> bool:
    return answer.strip().strip(" .*").upper() == "OK"


class Judge:
    def __init__(self, provider, system: str):
        self.provider, self.system = provider, system
        self.name = provider.name
        self.free: list = []  # open conversations
        self.waiting: list[Ask] = []
        self.lanes: set[asyncio.Task] = set()
        self.questions = 0
        self._filling: set[asyncio.Task] = set()

    async def warm(self) -> None:
        self.free = list(await asyncio.gather(*(self.provider.converse(self.system) for _ in range(LANES))))

    async def ask(self, context: str, action: str, frame: Frame | None) -> str:
        ask = Ask(context, action, frame)
        self.waiting.append(ask)
        self._go()
        return await ask.answer

    def _go(self) -> None:
        if self.waiting and len(self.lanes) < LANES:
            task = asyncio.ensure_future(self._lane())
            self.lanes.add(task)
            task.add_done_callback(self.lanes.discard)

    async def _lane(self) -> None:
        await asyncio.sleep(GATHER_S)
        while self.waiting:
            first = self.waiting[0]
            batch = [first] if first.alone else [a for a in self.waiting if a.frame is first.frame and not a.alone][:12]
            self.waiting = [a for a in self.waiting if a not in batch]
            batch = [a for a in batch if not a.answer.done()]  # nobody waits for it any more
            if not batch:
                continue
            try:
                answer = await self._first_answer(batch)
            except BaseException as exc:
                for a in batch:
                    if not a.answer.done():
                        a.answer.set_exception(exc if isinstance(exc, Exception) else RuntimeError("stopped"))
                if not isinstance(exc, Exception):
                    raise
                continue
            if len(batch) > 1 and not clear(answer):
                for a in batch:
                    a.alone = True
                self.waiting = batch + self.waiting
                self._go()  # the other lane helps
                continue
            for a in batch:
                if not a.answer.done():
                    a.answer.set_result(answer)

    async def _first_answer(self, batch: list[Ask]) -> str:
        tries = [asyncio.ensure_future(self._question(batch))]
        try:
            done, _ = await asyncio.wait(tries, timeout=LATE_S)
            if not done:
                tries.append(asyncio.ensure_future(self._question(batch)))
            error: BaseException | None = None
            waiting = set(tries)
            while waiting:
                done, waiting = await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)
                for t in done:
                    if t.exception() is None:
                        return t.result()
                    error = t.exception()
            raise error or RuntimeError("no answer")
        finally:
            for t in tries:
                t.cancel()  # the conversation of a cancelled question is closed, see say()
            await asyncio.gather(*tries, return_exceptions=True)
            self._refill()

    def _refill(self) -> None:
        """Keep conversations ready after one was given up."""
        async def more() -> None:
            self.free.append(await self.provider.converse(self.system))

        if len(self.free) + len(self.lanes) + len(self._filling) < LANES:
            t = asyncio.ensure_future(more())
            self._filling.add(t)
            t.add_done_callback(lambda t: (self._filling.discard(t), t.cancelled() or t.exception()))

    async def _question(self, batch: list[Ask]) -> str:
        talk = self.free.pop() if self.free else None
        if talk is None or not talk.alive:
            talk = await self.provider.converse(self.system)
        text = f"{NOTE}\n{batch[-1].context}\n"
        if len(batch) == 1:
            text += f"Next action: {batch[0].action}"
        else:
            text += "Next actions, all on this screen, in this order. Answer OK only if every one of them is OK:\n" + "\n".join(a.action for a in batch)
        self.questions += 1
        answer = ""
        async for part in talk.say(text, [batch[0].frame] if batch[0].frame is not None else []):
            answer += part
        if talk.turns < TURNS and talk.alive:
            self.free.append(talk)
        else:
            self._later = asyncio.ensure_future(self._replace(talk))
        return answer

    async def _replace(self, old) -> None:
        try:
            self.free.append(await self.provider.converse(self.system))
        finally:
            await old.close()
