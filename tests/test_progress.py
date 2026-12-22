"""Think first when it is hard, notice when nothing works, remember what was before, and draw in one piece."""
import array
import asyncio
import math
from collections import deque
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_sky_live import jpeg, make, run_job

from skyclaude import commands, picture, sky
from skyclaude.audio.clean import HighPass
from skyclaude.commands import Command, LineParser
from skyclaude.linux import apps
from skyclaude.sky_live import ANSWER_NOW, LONG, UNHAPPY, Words, plain_error
from skyclaude.types import Frame


@pytest.fixture(autouse=True)
def states(monkeypatch):
    monkeypatch.setenv("SKYCLAUDE_APP", "1")
    sky.enable_commands()
    sky._state[0] = ""


def test_claude_can_ask_for_time_to_think():
    brain = make(['think "many ways to do it"', '# first this\n# then that\npress Escape\ndone "ok"', 'done "ok"'])
    assert asyncio.run(run_job(brain, Words("sort my photos"))) == ("done", "ok")
    first, second, third = brain.talk.asked
    assert first.endswith(ANSWER_NOW) and "Take your time" in second and "many ways to do it" in second and third.endswith(ANSWER_NOW)


def test_the_same_action_again_makes_it_think_and_then_ask(capsys):
    brain = make(["click 50 50"] * 5 + ['say "The button does nothing. What now?"\ndone "asked you"'] * 3)
    asyncio.run(run_job(brain, Words("press it"), limit=20))
    asked = brain.talk.asked
    assert "Take your time" not in asked[2] and "Take your time" in asked[3] and "click 50 50 again" in asked[3]
    assert "You are stuck" in asked[5] and "You are stuck" not in asked[4]
    out = capsys.readouterr().out
    assert "@state think Thinking\n" in out and "@state stuck This does not work yet" in out and out.rstrip().endswith("@state idle")


def test_progress_is_no_trouble():
    brain = make([])
    for action in ("click 1 1", "click 2 2", "scroll 5 5 0 300", "scroll 5 5 0 300", "scroll 5 5 0 300", "click 3 3"):
        brain._progress([f"{action} (ok)"], [action])
    assert brain.trouble == 0
    brain._progress(["click 9 9 (skipped: the user went on talking)"], [])
    assert brain.trouble == 0
    brain._progress(['tap "Save" (error: 0 places with the text)'], ['tap "Save"'])
    assert brain.trouble == 1
    assert LONG[0] > 6


@pytest.mark.parametrize("words", ["That's not what I meant", "it still doesn't work", "make it much more detailed", "it just looks like a potato", "why did you move it", "try another way"])
def test_not_happy(words):
    assert UNHAPPY.search(words)


@pytest.mark.parametrize("words", ["open the settings", "make it bigger", "why is the sky blue", "look at the first link", "what does it look like outside", "do it again"])
def test_an_ordinary_request(words):
    assert not UNHAPPY.search(words)


def test_silence_of_claude_is_shown(monkeypatch, capsys):
    monkeypatch.setattr("skyclaude.sky_live.SLOW_S", 0.02)
    monkeypatch.setattr("skyclaude.sky_live.SILENT_S", 0.05)

    async def slow():
        await asyncio.sleep(0.2)
        return 'done "here"'

    asyncio.run(run_job(make([slow, 'done "here"']), Words("hello there, open it")))
    out = capsys.readouterr().out
    assert out.index("@state think") < out.index("@state slow") < out.index("@state stuck Claude does not answer") < out.index("@state idle")


def test_older_requests_keep_only_their_result():
    s = SimpleNamespace(history=deque(maxlen=20), FULL=sky.Session.FULL)
    for i in range(6):
        sky.Session.remember(s, f"request {i}", [f"click {i} {i} (ok)"], "done", f"result {i}")
    sky.Session.remember(s, "louder", ["system volume up (ok)"])
    past = sky.Session.past(s)
    assert "'request 0' -> done: result 0" in past and "click 0 0" not in past and "click 5 5" in past and "system volume up" in past


def test_a_drawing_is_one_command():
    parser = LineParser(width=100, height=100)
    text = 'say "I draw it now."\n```svg\n<svg width="40" height="30">\n<circle r="5"/>\n<text>click 5 5</text>\n</svg>\n```\ndone "drawn"\n'
    got = [c for i in range(0, len(text), 7) for c in parser.feed(text[i:i + 7])] + parser.flush()
    assert [c.verb for c in got] == ["say", "picture", "done"] and got[1].args["svg"].startswith("<svg") and got[1].args["svg"].endswith("</svg>")
    assert "picture" in commands.MUTATING and picture.size(got[1].args["svg"]) == (40, 30)


@pytest.mark.parametrize("bad", ["<svg><script>1</script></svg>", '<svg><image href="http://x/y.png"/></svg>', '<svg onload="x()"></svg>', "<svg><style>@import 'x'</style></svg>",
                                 '<svg><rect fill="url(http://x)"/></svg>', '<svg><use href="http://x#a"/></svg>', "<svg><circle/>", "hello"])
def test_a_drawing_cannot_load_or_run_anything(bad):
    with pytest.raises(ValueError):
        picture.clean(bad)


def test_window_names_with_a_space():
    windows = [{"app": "google-chrome", "cls": "google-chrome", "title": "Mail"}, {"app": "com.t3tools.T3Code", "cls": "t3code", "title": "Untitled"}]
    assert apps.window_of(None, "T3 Code", windows) is windows[1] and apps.window_of(None, "Notes", windows) is None


def test_errors_in_plain_words():
    assert "used up" in plain_error("Claude Code: You've hit your limit · resets 10:30pm (Australia/Brisbane)") and "10:30pm" in plain_error("hit your limit · resets 10:30pm (Australia/Brisbane)")
    assert "internet" in plain_error("Claude Code did not answer in time")
    assert "KeyError" not in plain_error("KeyError: 'x'")


def test_the_rumble_goes_and_the_voice_stays():
    def level(hz):
        tone = array.array("h", (int(8000 * math.sin(2 * math.pi * hz * i / 16000)) for i in range(16000))).tobytes()
        clean = HighPass(16000)
        out = array.array("h")
        out.frombytes(b"".join(clean(tone[i:i + 1024]) for i in range(0, len(tone), 1024)))
        return math.sqrt(sum(x * x for x in out[4000:]) / 12000) / (8000 / math.sqrt(2))

    assert level(20) < 0.01 and level(50) < 0.1 and level(200) > 0.9 and level(1000) > 0.99


@pytest.mark.parametrize("taken", [True, False])
def test_claude_learns_at_once_that_a_program_takes_no_picture(monkeypatch, taken):
    monkeypatch.setattr(picture, "render", lambda svg: b"png")
    frames = [Frame(jpeg=jpeg(color), width=320, height=200, t=0.0) for color in ("#ffffff", "#ffffff", "#aa3300")]
    ring = SimpleNamespace(newest=lambda: frames[0] if len(frames) == 1 or not taken else frames.pop(0))
    me = SimpleNamespace(TAKE_S=0.2, video=SimpleNamespace(ring=ring), live=True, should_stop=lambda: False, backend=Mock())
    paste = sky.SkyExecutor._picture(me, Command("picture", {"svg": "<svg/>"}, "picture"), None)
    if taken:
        asyncio.run(paste)
    else:
        with pytest.raises(RuntimeError, match="press ctrl\\+v"):
            asyncio.run(paste)
    me.backend.paste_picture.assert_called_once_with(b"png")
