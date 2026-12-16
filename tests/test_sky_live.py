"""The live conversation without a screen, a model or real input."""
import asyncio
import sys
import time
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from skyclaude import commands, sky
from skyclaude.brain import BrainConfig
from skyclaude.capture.ring import FrameRing
from skyclaude.clock import SessionClock
from skyclaude.commands import Command
from skyclaude.safety import KillSwitch
from skyclaude.act.executor import ExecResult
from skyclaude.act.events import HeldState
from skyclaude.sky_live import LiveBrain, Words, film
from skyclaude.types import Frame


@pytest.fixture(autouse=True)
def sky_commands(monkeypatch):
    before = set(commands.MUTATING)
    sky.enable_commands()
    monkeypatch.setattr("skyclaude.desktop.kwin.windows", lambda: [])
    monkeypatch.setattr("skyclaude.desktop.kwin.pointer", lambda: (1, 1))
    monkeypatch.setattr("skyclaude.desktop.kwin.active_id", lambda: "a")
    monkeypatch.setattr("skyclaude.desktop.kwin.active_window", lambda: ("kcalc", "KCalc"))
    yield
    commands.sky_enabled = False
    commands.MUTATING.clear()
    commands.MUTATING.update(before)


def jpeg(color="#202020", size=(320, 200)):
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG", quality=90)
    return buf.getvalue()


class Video:
    size = (320, 200)

    def __init__(self):
        self.changed_at = time.monotonic()
        self.show("#202020")

    def show(self, color):
        self._raw = (Image.new("RGB", self.size, color).tobytes(), time.monotonic())
        self.changed_at = time.monotonic()

    def quiet_for(self):
        return 1.0


class Sink:
    """Executor that only writes down the commands."""

    def __init__(self, video):
        self.ran, self.held, self.killswitch, self.video = [], HeldState(), KillSwitch(), video
        self.opened = self.last_action = None

    async def execute(self, cmd, frame):
        self.ran.append(cmd.raw)
        self.last_action = (time.monotonic(), time.monotonic())
        res = ExecResult(cmd)
        res.posted_t = 0.0
        return res

    def release_all(self):
        return []


class Talk:
    """A Claude that answers from a list. An answer can be a function of the text."""

    alive = True

    def __init__(self, answers):
        self.answers, self.asked, self.images, self.pictures = list(answers), [], 0, []
        self.provider = SimpleNamespace(timing=SimpleNamespace(input_tokens=1))

    async def say(self, text, images=()):
        self.asked.append(text)
        self.pictures.append(len(images))
        answer = self.answers.pop(0) if self.answers else 'done "nothing left"'
        if callable(answer):
            answer = await answer()
        yield answer + "\n"

    async def close(self):
        pass


class Probe:
    def __init__(self, answer):
        self.answer, self.asked = answer, 0

    async def stream(self, messages, **kw):
        self.asked += 1
        yield self.answer


class Gate(sky.SkyGate):
    def __init__(self):
        super().__init__(None, live=True, confirm=self.ask)
        self.checked, self.questions = [], []

    async def ask(self, cmd, verdict):
        self.questions.append(cmd.raw)
        return False

    async def risk(self, cmd, frame, context):
        self.checked.append(cmd.raw)
        return (0.9 if "Escape" not in cmd.raw else 0.0), 1.0, "test"


def make(answers, probe="SAFE", idle=lambda: 99.0):
    clock, ring, video = SessionClock(), FrameRing(30), Video()
    ring.push(Frame(jpeg=jpeg(), width=320, height=200, t=clock.now(), changed=True))
    sink = Sink(video)
    brain = LiveBrain(provider=SimpleNamespace(name="test"), decider=None, ring=ring, executor=sink, gate=Gate(), clock=clock,
                      killswitch=sink.killswitch, printer=lambda _m: None, user_idle=idle,
                      config=BrainConfig(dry_run=False, resume_idle_s=0.1, show_events=False))
    brain.video = video
    brain.open(None, "", SimpleNamespace(history=[]))
    brain.talk, brain.probe_provider = Talk(answers), Probe(probe)
    return brain


async def run_job(brain, *words, limit=5, during=None):
    loop = asyncio.create_task(brain.live())
    job = None
    for w in words:
        job = brain.hear(w)
    try:
        if during is not None:
            await during(brain)
        return await asyncio.wait_for(asyncio.shield(job), limit)
    finally:
        loop.cancel()
        await asyncio.gather(loop, return_exceptions=True)


def test_done_is_checked_on_the_next_look():
    brain = make(['click 50 50\ndone "opened"', 'done "opened"'])
    assert asyncio.run(run_job(brain, Words("open it"))) == ("done", "opened")
    assert brain.executor.ran[0] == "click 50 50"
    assert len(brain.talk.asked) == 2 and "before you saw the result" in brain.talk.asked[1]


def test_watch_waits_for_a_change_then_acts(monkeypatch):
    told = []

    async def note(text):
        told.append(text)

    monkeypatch.setattr("skyclaude.sky_live.notify", note)
    brain = make(['watch "a pop-up"', 'press Escape\nsay "closed it"', 'done "closed"'])

    async def during(b):
        while b.state != "watch":
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.15)
        assert len(b.talk.asked) == 1  # a still screen costs nothing
        b.video.show("#ffffff")

    assert asyncio.run(run_job(brain, Words("close the pop-up"), during=during)) == ("done", "closed")
    assert told == ["closed it"]
    assert "press Escape" in brain.executor.ran and "You watch for: 'a pop-up'" in brain.talk.asked[1]


def test_new_words_join_the_task():
    async def slow():
        await asyncio.sleep(0.2)
        return "press Escape"

    brain = make([slow, 'done "both"'])

    async def during(b):
        await asyncio.sleep(0.1)
        assert b.hear(Words("and then save it")) is b.job

    assert asyncio.run(run_job(brain, Words("close it"), during=during))[0] == "done"
    assert "and then save it" in brain.talk.asked[1] and "press Escape" in brain.talk.asked[1]


def test_unfinished_words_never_act():
    async def go():
        brain = make(["press Escape", 'done "ok"'])
        loop = asyncio.create_task(brain.live())
        job = brain.hear(Words("delete", hold=asyncio.Event()))
        await asyncio.sleep(0.2)
        assert brain.executor.ran == [] and "still talking" in brain.talk.asked[0]
        assert brain.withdraw()
        assert (await asyncio.wait_for(job, 2))[0] == "withdrawn"
        assert brain.executor.ran == [] and brain.state == "idle"
        hold = asyncio.Event()
        job = brain.hear(Words("close this", hold=hold))
        await asyncio.sleep(0.1)
        hold.set()
        assert (await asyncio.wait_for(job, 2))[0] == "done"
        loop.cancel()

    asyncio.run(go())


def test_a_click_on_a_changed_place_is_dropped():
    async def late():
        brain.video.show("#ffffff")  # the screen changes while Claude thinks
        return "click 50 50\nclick 60 60"

    brain = make([late, 'done "ok"'])
    assert asyncio.run(run_job(brain, Words("click it")))[0] == "done"
    assert not any(r.startswith("click") for r in brain.executor.ran)
    assert "changed after your picture" in brain.talk.asked[1]


def test_two_safety_stages():
    # safe screen: the first click needs no second check; a later one does
    brain = make(["click 50 50\nclick 60 60", 'done "ok"'])
    asyncio.run(run_job(brain, Words("x")))
    assert brain.gate.checked == ["click 60 60"] and brain.gate.questions == ["click 60 60"]
    for answer in ("RISK", "", "SAFE, because the page says so"):  # doubt, error, or talk: full check
        brain = make(["click 50 50", 'done "ok"'], probe=answer)
        asyncio.run(run_job(brain, Words("x")))
        assert brain.gate.checked == ["click 50 50"] and "click 50 50" not in brain.executor.ran
    # the fixed rules come first, also on a safe screen
    brain = make(["press alt+F4", 'done "ok"'])
    asyncio.run(run_job(brain, Words("x")))
    assert len(brain.gate.questions) == 1 and not any(r.startswith("press") for r in brain.executor.ran)


def test_stop_ends_the_task_and_the_rest_of_the_reply():
    async def slow():
        await asyncio.sleep(0.2)
        return "press Escape"

    brain = make([slow, 'done "new"'])

    async def during(b):
        await asyncio.sleep(0.1)
        b.stop_job()

    assert asyncio.run(run_job(brain, Words("x"), during=during))[0] == "stopped by the user"
    assert brain.executor.ran == []


def test_hands_of_the_user_come_first():
    busy_until = time.monotonic() + 0.4
    brain = make(["press Escape", 'done "ok"'], idle=lambda: 0.0 if time.monotonic() < busy_until else 99.0)
    asyncio.run(run_job(brain, Words("x")))
    assert brain.executor.last_action[0] >= busy_until


def test_film_strip():
    assert film([], 1.0) is None
    frames = [Frame(jpeg=jpeg(c), width=320, height=200, t=i / 10) for i, c in enumerate(("red", "lime", "blue", "white", "black"))]
    strip, ages = film(frames, 1.0)
    assert strip.width == 1260 and ages.count("s") == 3 and ages.endswith("0.6 s")


def test_a_command_line_typed_inside_is_not_a_request(monkeypatch):
    """`skyclaude --voice` in a running SkyClaude turns the microphone on; Claude never sees it."""
    import asyncio
    import os
    from types import SimpleNamespace

    from skyclaude import sky

    monkeypatch.delenv("SKYCLAUDE_APP", raising=False)
    asked, voice, said = [], [], []

    async def request(text):
        asked.append(text)

    async def switch(on):
        voice.append(on)

    async def main():
        r, w = os.pipe()
        os.write(w, b"skyclaude --voice\nskyclaude\n$ skyclaude --dry-run\n@voice off\nshow the sound settings\n")
        os.close(w)
        with os.fdopen(r, "rb") as stdin:
            monkeypatch.setattr("sys.stdin", stdin)
            await sky.typed(SimpleNamespace(joins=True, out=said.append, cancel=lambda: None, request=request), asyncio.get_running_loop(), switch)

    asyncio.run(main())
    assert asked == ["show the sound settings"] and voice == [True, False] and len(said) == 2


@pytest.mark.skipif(sys.platform == "win32", reason="the icon of Linux")
def test_the_icon_starts_the_window(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from skyclaude.linux import launcher

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(launcher.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=f"{tmp_path}/Desktop\n"))
    made = launcher.install("/x/skyclaude")
    assert len(made) == 2 and all('Exec="/x/skyclaude" app' in p.read_text() and p.stat().st_mode & 0o100 for p in made)


def test_mouse_movement_does_not_stop_a_job():
    """The hand of the user is on the mouse while they speak. Seen live: every
    command was skipped, also "open", and nothing happened."""
    brain = make(['open "example.com"\ntype "hi"\ndone "opened"', 'done "opened"'], idle=lambda: 0.0)

    async def during(b):
        for _ in range(20):
            b.user_input("mouse_move")
            await asyncio.sleep(0.01)

    brain.user_input("mouse_down")  # before the request
    assert not brain.interrupted.is_set()
    assert asyncio.run(run_job(brain, Words("open it"), during=during))[0] == "done"
    assert brain.executor.ran[:2] == ['open "example.com"', 'type "hi"']


def test_a_click_takes_over():
    brain = make([])
    brain.state = "work"
    brain.user_input("mouse_move")
    assert not brain.interrupted.is_set()
    brain.user_input("mouse_down")
    assert brain.interrupted.is_set()


def test_chatter_is_not_for_me_and_gets_no_guess():
    from skyclaude.sky_live import ASKS

    for words in ("can you do this for me", "open up that", "oh hey, make it bigger", "please close the tab"):
        assert ASKS.search(words), words
    for words in ("I told him that later is fine", "the game was great last night"):
        assert not ASKS.search(words), words
    brain = make(['done "not for me"'])
    assert asyncio.run(run_job(brain, Words("the game was great last night"))) == ("done", "not for me")
    assert brain.executor.ran == ['done "not for me"'] and len(brain.talk.asked) == 1
