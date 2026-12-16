"""The memory of finished requests."""
import asyncio
import sys

import pytest

from skyclaude.learned import Memory
from skyclaude.sky_live import Words

from test_sky_live import make, run_job, sky_commands  # noqa: F401


@pytest.fixture
def memory(tmp_path, sky_commands):  # noqa: F811
    return Memory(tmp_path / "learned.json")


def raws(found):
    return [c.raw for c, _ in found[1]]


def test_numbers_are_filled_in_again(memory):
    assert memory.learn("calculate 77 times 29", [('type "77*29="', "kcalc")])
    again = Memory(memory.path)  # from the disk
    assert raws(again.recall("Calculate 12 times 34.")) == ['type "12*34="']
    assert again.recall("calculate 12 plus 34") is None and again.recall("calculate 5 times") is None
    assert sys.platform == "win32" or memory.path.stat().st_mode & 0o077 == 0


def test_numbers_that_do_not_fit_stay_exact(memory):
    for request, typed in (("calculate 10 percent of 50", "50*0.1="), ("5 dozen plus 12", "5*12+12=")):
        assert memory.learn(request, [(f'type "{typed}"', "kcalc")])
        assert raws(memory.recall(request)) == [f'type "{typed}"']
    assert memory.recall("calculate 20 percent of 60") is None and memory.recall("6 dozen plus 13") is None


def test_what_is_never_remembered(memory):
    good = [('tap "Later"', "a")]
    for request in ("type my password", "log in to the bank", "click it", "open the latest mail", "tell me when it is ready"):
        assert not memory.learn(request, good), request
    for steps in ([("click 5 5", "a")], [('whenever "Later" click', "a")], [('type "secret token"', "a")], [("settle", "")], []):
        assert not memory.learn("close the window", steps), steps


def test_invented_text_is_not_repeated(memory):
    assert not memory.learn("write a poem about rain", [('type "Soft rain taps the window pane"', "kate")])
    assert memory.learn("write hello world", [('type "hello world"', "kate")])


def test_learn_then_run_without_claude_then_forget(memory):
    words = "close the dialog with Later"
    brain = make(['tap "Later"\nsettle\ndone "closed"', 'done "closed"'])
    brain.memory = memory
    assert asyncio.run(run_job(brain, Words(words)))[0] == "done" and memory.items

    brain = make(['done "closed"'])
    brain.memory = memory
    assert asyncio.run(run_job(brain, Words(words)))[0] == "done"
    assert brain.executor.ran[:2] == ['tap "Later"', "settle"] and len(brain.talk.asked) == 1  # it ran before Claude looked
    assert "from memory" in brain.talk.asked[0] and not brain.gate.checked and memory.items

    brain = make(['tap "Close window"', 'done "repaired"', 'done "repaired"'])
    brain.memory = memory
    asyncio.run(run_job(brain, Words(words)))
    assert not memory.items  # Claude had to repair it


def test_memory_stops_if_another_app_has_the_keyboard(memory):
    memory.learn("write hello", [('type "hello"', "kate")])
    brain = make(['done "not possible"'])
    brain.memory = memory
    asyncio.run(run_job(brain, Words("write hello")))
    assert brain.executor.ran == ['done "not possible"'] or not any(r.startswith("type") for r in brain.executor.ran)
    assert "not the active window" in brain.talk.asked[0] and not memory.items


def test_risky_buttons_are_checked_also_from_memory(memory):
    memory.learn("send the letter", [('tap "Send"', "kcalc")])
    brain = make(['done "no"'])
    brain.memory, brain.gate.risky = memory, {'tap "Send"'}
    asyncio.run(run_job(brain, Words("send the letter")))
    assert brain.gate.checked == ['tap "Send"'] and brain.gate.questions == ['tap "Send"'] and 'tap "Send"' not in brain.executor.ran


def test_words_are_filled_in_again(memory):
    assert memory.learn("search for cats in Spotify", [('open "Spotify"', ""), ('press ctrl+k', "spotify"), ('type "cats\\n"', "spotify")])
    assert raws(memory.recall("Look for the Beatles in Spotify, please")) == ['open "Spotify"', "press ctrl+k", 'type "the Beatles\\n"'] or \
        raws(memory.recall("Look for the Beatles in Spotify"))[2] == 'type "Beatles\\n"'
    assert memory.learn("find jazz on the radio site", [('open "https://radio.example/find?q=jazz&x=1"', "")])
    assert raws(memory.recall("search rock & roll on radio site")) == ['open "https://radio.example/find?q=rock+%26+roll&x=1"']
    for other in ("search for cats in Steam", "search for cats in Spotify and play the first", "search for my password in Spotify", "delete cats in Spotify",
                  "search for that in Spotify", 'search for "x" in Spotify', "cats in Spotify"):
        assert memory.recall(other) is None, other


def test_the_same_request_in_other_words(memory):
    assert memory.learn("open the mixer app", [('open "Mixer"', "")])
    assert raws(memory.recall("Can you launch mixer program")) == ['open "Mixer"']
    assert memory.recall("close the mixer app") is None and memory.recall("open the mixer app twice") is None


def test_too_little_to_generalize(memory):
    assert memory.learn("write hello", [('type "hello"', "kate")])
    assert memory.recall("write goodbye") is None and raws(memory.recall("write hello")) == ['type "hello"']
