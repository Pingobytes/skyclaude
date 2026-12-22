"""SkyClaude reads its answers aloud, and does not take its own voice for yours."""
import asyncio
import time
from types import SimpleNamespace

import pytest

from skyclaude import sky, speak
from skyclaude.speak import Speaker, in_ears, sentences, spoken


@pytest.mark.parametrize("text, aloud", [
    ("https://www.example.com/a/b?c=1 is open", "example.com is open"),
    ("✓ Volume → 40%", "Volume to 40 percent"),
    ("21 °C and *sunny*", "21 degrees and sunny"),
    ("→", "to"),
])
def test_no_addresses_and_signs(text, aloud):
    assert spoken(text) == aloud


def test_a_long_text_is_not_read_to_the_end():
    text = spoken("This is one sentence of a page. " * 60)
    assert len(text) < 700 and text.endswith("The rest is on the screen.")


def test_short_pieces():
    assert sentences("Done. The music is on. What next?") == ["Done. The music is on.", "What next?"]


class Voice(Speaker):
    """No sound: each sentence takes `long` seconds."""

    def __init__(self, long=0.05, private=False, **kw):
        super().__init__(**kw)
        self.long, self.private, self.played = long, private, []

    async def _run(self):
        while self.queue:
            text = self.queue.popleft()
            self.played.append(text)
            self.said.append((time.monotonic() + 60, speak._plain(text)))
            await asyncio.sleep(self.long)
            self.said[-1] = (time.monotonic(), self.said[-1][1])


def test_order_hush_and_what_matters_more():
    async def go():
        v = Voice()
        v.say("The first answer is here.")
        v.say("The second answer is here.")
        v.say("The second answer is here.")  # twice the same: once
        await v.job
        assert v.played == ["The first answer is here.", "The second answer is here."]
        v.say("A long story that nobody needs. It has another sentence.")
        await asyncio.sleep(0.01)
        v.say("Shall I really pay?", now=True)
        await v.job
        assert v.played[2:] == ["A long story that nobody needs.", "Shall I really pay?"]
        v.say("Something.")
        assert v.hush() and not v.talking and not v.hush()
        v.on = False
        v.say("Nothing.")
        assert not v.talking

    asyncio.run(go())


def test_its_own_voice_is_no_request():
    async def go():
        v = Voice(long=5)
        v.say("The music is playing in the second tab now.")
        await asyncio.sleep(0.01)
        assert v.echo("music is playing in the second tab") and not v.echo("close the second tab please")
        assert not v.user_talks() and v.talking  # from loudspeakers this can be itself
        v.private = True
        assert not v.echo("the music is playing") and v.user_talks() and not v.talking  # in a headset it is you
        v.private = False
        assert v.echo("the second tab now")  # the end of the sound still arrives
        v.said[-1] = (time.monotonic() - 3, v.said[-1][1])
        assert not v.echo("the second tab now")

    asyncio.run(go())


def test_which_output_is_in_your_ears():
    assert in_ears({"active_port": "headset-output", "description": "WH-1000"}) and in_ears({"description": "Galaxy Buds2 Pro"})
    assert not in_ears({"active_port": "analog-output-lineout", "description": "Built-in Audio"}) and not in_ears({})


def listener(voice):
    log = []
    s = SimpleNamespace(voice=voice, hush=voice.hush, voice_on=lambda on: log.append(on), stop_task=lambda: log.append("stop"), busy=False, active_at=float("-inf"),
                        ring=SimpleNamespace(newest=lambda: SimpleNamespace(width=1280, height=720)), lane=SimpleNamespace(split=lambda text, size, partial=False: ([], text)))
    return sky.Listener(s, None), log


@pytest.mark.parametrize("words, want", [("Be quiet.", []), ("okay stop talking please", []), ("Don't talk.", [False]), ("Turn your voice off", [False]), ("talk to me again", [True])])
def test_spoken_orders_for_the_voice(words, want):
    async def go():
        v = Voice(long=5)
        ear, log = listener(v)
        v.say("A long answer.")
        assert await ear.heard(words, final=True) == "" and log == want
        assert v.talking == (want != [])  # voice_on of the session does the rest

    asyncio.run(go())


@pytest.mark.parametrize("words", ["stop the music", "talk to Nadia in the chat", "turn off the sound", "quiet hours in the settings", "don't talk about it in the mail"])
def test_other_requests_go_on(words):
    async def go():
        ear, log = listener(Voice())
        assert await ear.heard(words, final=True) == words and not log

    asyncio.run(go())
