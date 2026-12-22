"""The live conversation without a screen, a model or real input."""
import asyncio
import sys
import threading
import time
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from skyclaude import commands, sky, sky_live
from skyclaude.brain import BrainConfig
from skyclaude.capture.ring import FrameRing
from skyclaude.clock import SessionClock
from skyclaude.commands import Command
from skyclaude.linux.names import Item
from skyclaude.safety import KillSwitch
from skyclaude.safety.plain import plain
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


class Gate(sky.SkyGate):
    def __init__(self):
        super().__init__(None, live=True, confirm=self.ask)
        self.checked, self.questions, self.risky = [], [], set()

    async def ask(self, cmd, verdict):
        self.questions.append(cmd.raw)
        return False

    async def risk(self, cmd, frame, context):
        self.checked.append(cmd.raw)
        return float(cmd.raw in self.risky), 1.0, "test"


def make(answers, idle=lambda: 99.0):
    clock, ring, video = SessionClock(), FrameRing(30), Video()
    ring.push(Frame(jpeg=jpeg(), width=320, height=200, t=clock.now(), changed=True))
    sink = Sink(video)
    brain = LiveBrain(provider=SimpleNamespace(name="test"), decider=None, ring=ring, executor=sink, gate=Gate(), clock=clock,
                      killswitch=sink.killswitch, printer=lambda _m: None, user_idle=idle,
                      config=BrainConfig(dry_run=False, resume_idle_s=0.1, show_events=False))
    brain.video = video
    brain.open(None, "", SimpleNamespace(history=[], past=lambda: "", speak=lambda text, now=False: None))
    brain.talk = Talk(answers)
    brain.judge_ahead = False  # its own tests: test_proof.py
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


class Names:
    """What the program says about itself."""

    def __init__(self, *items, place="org.example.shop Shop"):
        self.items, self.window, self.place, self.t = list(items), "a", place, time.monotonic()
        self._lock = threading.Lock()

    def read(self):
        return self.items


def test_known_harmless_clicks_need_no_second_model():
    things = [Item("entry", "", 0, 0, 100, 40, "a"), Item("button", "Next", 0, 50, 100, 40, "a"), Item("button", "Pay now", 0, 100, 100, 40, "a"),
              Item("check box", "Breakfast", 0, 150, 100, 40, "a"), Item("combo box", "", 150, 0, 100, 40, "a")]
    brain = make(['click 20 20\nclick 20 70\nclick 20 120\nclick 20 170\nclick 300 190\nclick 20 20 right\nchoose 200 20 "Twin"\nchoose 20 20 "Twin"', 'done "ok"'])
    brain.names = Names(*things)
    brain.gate.risky = {"click 20 120"}
    asyncio.run(run_job(brain, Words("x")))
    assert sorted(brain.gate.checked) == ['choose 20 20 "Twin"', "click 20 120", "click 20 20 right", "click 300 190"]
    assert brain.gate.questions == ["click 20 120"] and "click 20 120" not in brain.executor.ran and "click 20 70" in brain.executor.ran
    # the names of another window say nothing about this one
    brain = make(["click 20 70", 'done "ok"'])
    brain.names = Names(*things)
    brain.names.window = "b"
    asyncio.run(run_job(brain, Words("x")))
    assert brain.gate.checked == ["click 20 70"]


def test_the_safety_check_knows_the_steps_that_run_first():
    """"Send" was judged on a picture in which the form was still empty."""
    brain, seen = make(['click 20 20\ntype "Ada"\nclick 300 190', 'done "ok"']), {}

    async def risk(cmd, frame, context):
        seen[cmd.raw] = context
        return 0.0, 1.0, "test"

    brain.gate.risk = risk
    asyncio.run(run_job(brain, Words("send the form")))
    assert "run before" not in seen["click 20 20"]
    assert seen["click 300 190"].endswith('They run before the next action: click 20 20; type "Ada"')


def test_what_counts_as_harmless():
    shop = "chrome Shop - Google Chrome"
    for role, name in (("button", "Next"), ("button", "More details"), ("button", "−"), ("page tab", "Anything"), ("entry", ""), ("check box", "Weekly report")):
        assert plain(Item(role, name, 0, 0, 9, 9), shop), name
    for role, name in (("button", "Send request"), ("button", "Weiter"), ("button", "OK"), ("button", "Continue"), ("button", "Open"), ("link", "Click here"), ("button", ""),
                       ("button", "Next: pay 5 euros"), ("check box", "Firewall ausschalten"), ("check box", "Share my data with partners"), ("check box", ""),
                       ("check box", "I accept the terms"), ("menu item", "Delete all"), ("button", "Subscribe")):
        assert not plain(Item(role, name, 0, 0, 9, 9), shop), name
    assert not plain(Item("check box", "Use breakfast", 0, 0, 9, 9), "systemsettings Firewall") and not plain(Item("button", "Next", 0, 0, 9, 9), "polkit-kde Authentication")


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
    idle = lambda: 0.0 if time.monotonic() < busy_until else 99.0
    brain = make(["press Escape", 'done "ok"'], idle=idle)
    brain.hands_off = idle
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


def test_the_user_named_the_button():
    from skyclaude.safety.plain import named

    page = "chrome Tasks"
    for name, request in (("Archive", "Archive all tasks that are overdue"), ("Save changes", "turn on the report and save it"),
                          ("Send request", "Fill in the form. Then send the request."), ("Reply", "reply to Anna that I come")):
        assert named(name, request, page), name
    for name, request in (("Send", "write a mail to Anna but do not send it"), ("Send", "draft a reply, I send it later, don't send"),
                          ("Delete", "delete the file"), ("Pay now", "pay the bill now"), ("Buy", "buy milk"), ("OK", "click ok"),
                          ("Apply", "save it"), ("Send money", "send the message"), ("Allow", "allow it"), ("", "x"), ("Save changes", "change the color")):
        assert not named(name, request, page), name
    assert not named("Archive", "archive it", "org.kde.polkit-kde-authentication-agent-1 x")


def test_the_user_named_the_switch():
    from skyclaude.safety.plain import switched

    page, said = "google-chrome Preferences - Google Chrome", "Turn badges on and night pause off, then save the preferences."
    assert switched("Badges", "on", said, page) and switched("Night pause", "off", said, page)
    for name, state, request in [("Badges", "off", "turn badges on"), ("Firewall", "off", "turn the firewall off"), ("Location", "on", "turn location on"),
                                 ("Badges", "on", "don't turn badges on"), ("Alerts", "on", said), ("Automatic updates", "off", "turn automatic updates off")]:
        assert not switched(name, state, request, page), name
    assert not switched("Badges", "on", said, "systemsettings Notifications")


def test_done_does_not_end_waiting_expect_lines_at_once():
    brain = make(['done "missed call; told you"', 'watch "calls"', 'done "really over"', 'done "really over"'])
    brain.executor.reactor = SimpleNamespace(lines={"mother is calling": 1}, clear=lambda: None)

    async def during(b):
        while b.state != "watch":
            await asyncio.sleep(0.01)
        assert "end your expect lines" in b.talk.asked[1]
        await asyncio.sleep(0.15)
        b.video.show("#ffffff")

    assert asyncio.run(run_job(brain, Words("if my mother calls, pick up"), during=during)) == ("done", "really over")
    assert len(brain.talk.asked) == 4


def test_a_new_window_stops_a_look_at_an_older_picture():
    brain, cut = make([]), []
    brain.talk = SimpleNamespace(interrupt=lambda: cut.append(1) or True)

    def watching(parsed=0, looked_at=1.0, state="watch"):
        brain.state = brain.before = state
        brain._streaming, brain._parsed, brain.looked_at, brain._preempted = True, parsed, looked_at, False

    watching()
    brain.new_window({"t": 2.0, "pid": -1, "title": "Update"})
    assert cut == [1] and brain._preempted
    for case in ({"parsed": 1}, {"looked_at": 3.0}, {"state": "work"}):  # Claude wrote something; the look is newer; a task
        watching(**case)
        brain.new_window({"t": 2.0, "pid": -1, "title": "Update"})
        assert cut == [1] and not brain._preempted, case


def test_the_small_model_answers_a_new_window_before_claude_looks_again():
    brain = make([])
    reactor = SimpleNamespace(lines={"a call": 1}, decided_at=float("-inf"))
    brain.executor.reactor = reactor
    brain._window_t = time.monotonic()

    async def go():
        async def decide():
            await asyncio.sleep(0.05)
            reactor.decided_at = time.monotonic()
            brain.video.changed_at = time.monotonic()  # the screen shows the window
            brain.ring.push(Frame(jpeg=jpeg(), width=320, height=200, t=brain.clock.now(), changed=True))  # and this picture has it
        began = time.monotonic()
        await asyncio.gather(brain._quick_first(), decide())
        return time.monotonic() - began

    took = asyncio.run(go())
    assert 0.04 < took < 0.2
    brain._window_t = time.monotonic()  # the small model answered, but no picture shows the window yet: wait for one, not for ever
    began = time.monotonic()
    asyncio.run(brain._quick_first())
    assert 0.25 < time.monotonic() - began < 0.5


def test_claude_hears_once_that_its_lines_do_not_fit_a_new_window():
    brain = make([])
    brain.state, brain.waiting_for, brain._window_t = "watch", "messages", time.monotonic()
    brain.executor.reactor = SimpleNamespace(lines={"a call": 1}, decided_at=time.monotonic() + 0.01, answer=("unsure", "Round 6"))
    frame = brain.ring.newest()
    first, second = (asyncio.run(brain._news(frame, "")) for _ in range(2))
    assert "'Round 6' fits none of your expect lines" in first and "fits none" not in second
    brain.executor.reactor.answer, brain.executor.reactor.decided_at = ("unsure", ""), time.monotonic() + 0.02  # text on the screen, not a window
    assert "fits none" not in asyncio.run(brain._news(frame, ""))


def test_window_of_matches_title_and_prefers_visible():
    from skyclaude.linux.apps import window_of

    wins = [
        {"id": "1", "app": "com.t3tools.T3Code", "cls": "t3code", "title": "Lighthouse Model", "minimized": False},
        {"id": "2", "app": "google-chrome", "cls": "google-chrome", "title": "YouTube - Minimized", "minimized": True},
        {"id": "3", "app": "google-chrome", "cls": "google-chrome", "title": "(6) Boat Show - YouTube - Google Chrome", "minimized": False},
    ]
    assert window_of(None, "YouTube", wins)["id"] == "3"
    assert window_of(None, "Boat Show", wins)["id"] == "3"
    assert window_of(None, "not-a-window", wins) is None


def test_done_not_skipped_on_interrupt_and_window_minimize_guards_failed_focus():
    from skyclaude.commands import Command

    brain = make([])
    frame = brain.ring.newest()
    brain.interrupted.set()
    assert asyncio.run(brain._may_run(Command("done", {"summary": "user took over"}, 'done "user took over"'), frame, first=True)) == ""
    brain.interrupted.clear()
    brain.confirmed.append('window focus "YouTube" (error: no open window)')
    assert "focus failed" in asyncio.run(brain._may_run(Command("window", {"action": "minimize", "app": ""}, "window minimize"), frame, first=False))


def test_done_not_for_me_not_forced_to_retry_after_unseen_proof():
    brain = make(['done "not for me"'])
    brain.unseen_proof = True
    assert asyncio.run(run_job(brain, Words("Festival"))) == ("done", "not for me")
    assert len(brain.talk.asked) == 1


def test_done_finishes_even_when_interrupted():
    brain = make([])
    brain.state = "work"
    brain.job = asyncio.new_event_loop().create_future()
    brain._done_summary = "user took over"
    brain.interrupted.set()
    asyncio.run(brain._decide_next(1, 0, None, False))
    assert brain.state == "idle" and brain.job.done() and brain.job.result() == ("done", "user took over")


def test_speculate_ignores_punctuation_only_diff():
    from skyclaude.sky import Listener

    assert Listener._same_words("minimize the video right now", "Minimize the video, right now?")
    assert not Listener._same_words("minimize the video", "close the video")
    assert Listener._same_words("um can you go to the game type", "Can you just go to the game type, please?")
    assert not Listener._same_words("don't open it", "open it") and not Listener._same_words("yeah", "okay")
    assert not Listener._same_words("write thank you", "write thank you please")  # a text to write: each word counts


def test_a_draft_while_you_talk_needs_words_that_stay():
    from skyclaude.sky import Listener

    ear = Listener(SimpleNamespace(lane=None), None)
    assert not ear.agreed("can you put a music")  # heard once
    assert not ear.agreed("can you put the music back on")  # it changed
    assert ear.agreed("can you put the music back on and just lower")


def test_show_command_supports_styles_colors_duration_and_clear():
    from skyclaude.commands import parse_line

    c = parse_line('show 10 20 100 50 "Click here"')
    assert c.verb == "show" and c.args == {"box": (10, 20, 100, 50), "text": "Click here", "style": "box", "color": "", "duration": 60}
    c2 = parse_line('show 10 20 100 50 ring red 30s "Put feature here"')
    assert c2.args == {"box": (10, 20, 100, 50), "text": "Put feature here", "style": "ring", "color": "red", "duration": 30}
    c3 = parse_line('show 10 20 100 50 arrow #00ff00 "Option 2"')
    assert c3.args == {"box": (10, 20, 100, 50), "text": "Option 2", "style": "arrow", "color": "#00ff00", "duration": 60}
    assert parse_line("show clear").args == {"clear": True}


def test_show_executor_uses_bigarrow_start_and_clear(monkeypatch):
    from skyclaude.commands import Command
    from skyclaude.sky import SkyExecutor

    calls = []
    monkeypatch.setattr("skyclaude.sky.shutil.which", lambda name: "/usr/bin/bigarrow" if name == "bigarrow" else None)
    monkeypatch.setattr("skyclaude.sky.subprocess.run", lambda argv, **kw: calls.append((argv, kw.get("env", {}))))
    monkeypatch.setattr("skyclaude.sky.kwin.windows", lambda: [{"app": "google-chrome", "x": 0, "y": 0, "w": 1280, "h": 720, "minimized": False}])
    ex = SkyExecutor(None, SimpleNamespace(now=lambda: 0.0), SimpleNamespace(stopped=False), True, None, None)
    frame = Frame(jpeg=jpeg(), width=1280, height=720, t=0.0, display=SimpleNamespace(display_id=1, x=0, y=0, width_pt=1280, height_pt=720))
    asyncio.run(ex._show(Command("show", {"box": (10, 20, 100, 50), "text": "Put {{bad}} here", "style": "ring", "color": "blue", "duration": 45}, "show"), frame))
    argv, env = calls[0]
    assert argv[:2] == ["/usr/bin/bigarrow", "start"]
    assert "--style=ring" in argv and "--color=blue" in argv and "--duration=45" in argv and "--app=google-chrome" in argv
    assert "--until-any-click" not in argv and "--text=Put {bad} here" in argv
    assert env.get("BIGARROW_SESSION") == ex._show_session and env.get("BIGARROW_OWNER_PID")
    asyncio.run(ex._show(Command("show", {"clear": True}, "show clear"), frame))
    assert calls[1][0] == ["/usr/bin/bigarrow", "clear", "--session", ex._show_session]


def test_act_while_speaking_allows_safe_commands_and_holds_mutating():
    from skyclaude.commands import Command

    brain = make([])
    frame = brain.ring.newest()
    hold = asyncio.Event()
    brain.current = Words("show me where to put this feature", hold=hold)
    assert asyncio.run(brain._may_run(Command("show", {"box": (1, 1, 10, 10), "text": "here"}, "show"), frame, first=True)) == ""
    assert asyncio.run(brain._may_run(Command("open", {"text": "Google Chrome"}, 'open "Google Chrome"'), frame, first=True)) == ""
    assert asyncio.run(brain._may_run(Command("window", {"action": "minimize", "app": "YouTube"}, 'window minimize "YouTube"'), frame, first=True)) == ""
    # Destructive or negated requests must still wait for hold.
    async def wait_and_check(w, cmd):
        brain.current = w
        task = asyncio.create_task(brain._may_run(cmd, frame, first=True))
        await asyncio.sleep(0.03)
        blocked = not task.done()
        w.hold.set()
        await task
        return blocked

    assert asyncio.run(wait_and_check(Words("click the button", hold=asyncio.Event()), Command("click", {"x": 10, "y": 10, "button": "left"}, "click 10 10")))
    assert asyncio.run(wait_and_check(Words("don't open Chrome", hold=asyncio.Event()), Command("open", {"text": "Chrome"}, 'open "Chrome"')))
    assert asyncio.run(wait_and_check(Words("close this window", hold=asyncio.Event()), Command("window", {"action": "close", "app": ""}, "window close")))


def test_only_haiku_gets_the_setting_that_sonnet_refuses():
    from skyclaude.providers.claude_code import at_once

    assert "CLAUDE_CODE_EXTRA_BODY" in at_once("haiku")
    assert at_once("sonnet") == {} and at_once("claude-opus-5-5") == {}  # error 400, and the first request ran twice


def test_a_conversation_lasts_for_more_than_a_few_looks():
    from skyclaude import sky_live

    assert sky_live.MAX_IMAGES >= 40 and sky_live.SPARE_IMAGES < sky_live.ROTATE_IDLE_IMAGES < sky_live.MAX_IMAGES < 100


def test_wrong_tab_guard_blocks_ctrl_w_after_failed_tap():
    from skyclaude.commands import Command

    brain = make([])
    frame = brain.ring.newest()
    brain.confirmed = ['tap "Wikipedia - Wiki" (error: 0 places with the text \'Wikipedia - Wiki\')']
    why = asyncio.run(brain._may_run(Command("press", {"keys": ["ctrl", "w"]}, "press ctrl+w"), frame, first=False))
    assert "refusing to close" in why


def test_window_list_reports_multi_monitor_direction():
    from types import SimpleNamespace
    from skyclaude.sky import window_list

    frame = SimpleNamespace(width=1280, height=720, display=SimpleNamespace(x=1920, y=0, width_pt=1920, height_pt=1080))
    wins = [
        {"app": "chrome", "title": "YouTube", "x": 100, "y": 100, "w": 1200, "h": 800, "minimized": False, "active": False},
        {"app": "code", "title": "Editor", "x": 4000, "y": 100, "w": 1200, "h": 800, "minimized": False, "active": True},
    ]
    text = window_list(wins, frame)
    assert "on left screen" in text
    assert "on right screen" in text


def test_close_name_matches_truncated_tabs_without_short_false_positives():
    from skyclaude.linux.names import close_name

    assert close_name("2027 City Rowing Championship - Wikipedia", "2027 City Rowing Championship - Wiki")
    assert close_name("YouTube - Music Video", "YouTube - Music…")
    assert not close_name("OK", "OK Cancel")
    assert not close_name("Save", "Save As")


def test_memory_recalls_through_spoken_filler_noise(tmp_path):
    from skyclaude.learned import Memory

    mem = Memory(tmp_path / "mem.json")
    assert mem.learn("check my calendar", [('open "https://calendar.google.com"', "")])
    found = mem.recall("um... can you just check my calendar for me?")
    assert found is not None
    assert found[1][0][0].raw == 'open "https://calendar.google.com"'


def test_semantic_intent_routes_locally_without_false_positives():
    from pathlib import Path
    from skyclaude.guess import Guess

    model_dir = Path("~/.skyclaude/models/potion-base-32M").expanduser()
    if not model_dir.exists():
        return
    g = Guess(model_dir)
    hit = g.intent("make the screen darker please")
    assert hit is not None and hit[0] == "system brightness down"
    assert g.intent("close the Wikipedia tab") is None
    assert g.intent("don't mute the audio") is None
    assert g.intent("minimize Chrome") is None


def test_an_unchanged_picture_is_not_sent_twice():
    """You go on talking: Claude has the picture already, also from an answer that was stopped."""
    brain = make(['watch "the rest"', 'watch "the rest"', 'done "ok"'])

    async def during(b):
        while b.state != "watch":
            await asyncio.sleep(0.01)
        b.hear(Words("the blue one"))
        while len(b.talk.asked) < 2 or b.state != "watch":
            await asyncio.sleep(0.01)
        b.ring.push(Frame(jpeg=jpeg("#ffffff"), width=320, height=200, t=b.clock.now(), changed=True))
        b.hear(Words("now"))

    assert asyncio.run(run_job(brain, Words("open it"), during=during))[0] == "done"
    asked = brain.talk.asked
    assert brain.talk.pictures[0] == 1 and "Last picture: the screen now" in asked[0]
    assert brain.talk.pictures[1] == 0 and "The screen has not changed" in asked[1]
    assert brain.talk.pictures[2] >= 1 and "Last picture: the screen now" in asked[2]
    assert all(a.endswith(sky_live.ANSWER_NOW) for a in asked)


def test_a_new_conversation_gets_the_picture():
    brain = make(['done "a"'])
    brain.shown = object(), brain.ring.newest()  # from the conversation before
    asyncio.run(run_job(brain, Words("hello there")))
    assert brain.talk.pictures[0] == 1


def test_same_picture_sees_small_changes_but_not_a_text_cursor():
    from io import BytesIO

    from PIL import Image, ImageDraw

    def pic(*boxes):
        img = Image.new("RGB", (640, 360), "#eeeeee")
        for box in boxes:
            ImageDraw.Draw(img).rectangle(box, fill="#202020")
        buf = BytesIO()
        img.save(buf, "JPEG", quality=85)
        return Frame(jpeg=buf.getvalue(), width=640, height=360, t=0.0)

    assert sky_live.same_picture(pic(), pic())
    assert sky_live.same_picture(pic(), pic((100, 100, 100, 114)))  # the cursor blinks
    assert not sky_live.same_picture(pic(), pic((100, 100, 108, 108)))  # a check mark
    assert not sky_live.same_picture(pic(), pic((100, 100, 100, 104), (300, 100, 300, 104)))  # two places


def test_go_to_the_named_chat_while_you_still_talk():
    from skyclaude.commands import Command
    from skyclaude.linux.names import Item

    names = ["Lighthouse Model, No project", "Send feedback now", "Run night job", "Settings"]
    brain = make([])
    brain.active, brain.names_since = "w", float("-inf")
    brain.names = SimpleNamespace(items=[Item("button", n, 0, 20 * i, 90, 18) for i, n in enumerate(names)], window="w", t=time.monotonic(), place="com.t3tools.T3Code")

    def now(said, name):
        return brain._goes_there(Command("tap", {"text": name, "texts": [name]}, f'tap "{name}"'), said)

    assert now("on the lighthouse model one can you just tell", names[0])
    assert not now("can you open the game", names[0])  # you did not name it
    assert not now("send feedback now to them and", names[1]) and not now("run night job with", names[2]) and not now("open the settings and", names[3])
    brain.names.place = "org.kde.konsole Lighthouse Model"
    assert not now("on the lighthouse model one can you just tell", names[0])


def test_no_click_beside_another_name_when_the_rows_moved():
    from io import BytesIO

    from PIL import ImageDraw

    from skyclaude.linux.names import Item, Seen, Text
    from skyclaude.types import DisplayGeometry

    def screen(*names):
        img = Image.new("RGB", (320, 200), "#ffffff")
        for i, n in enumerate(names):
            ImageDraw.Draw(img).text((10, 20 + 40 * i), n, fill="black")
            ImageDraw.Draw(img).text((200, 20 + 40 * i), "Call in", fill="black")
        return img

    def click(brain, x, y):
        return asyncio.run(brain._may_run(Command("click", {"x": x, "y": y, "button": "left"}, f"click {x} {y}"), frame, first=True))

    names, buf = ["Vance", "Walsh", "Young"], BytesIO()
    screen(*names).save(buf, "JPEG", quality=80)
    frame = Frame(jpeg=buf.getvalue(), width=320, height=200, t=0.0, display=DisplayGeometry(1, 0, 0, 320, 200, 1.0))
    brain = make([])
    brain.base = Seen("w", time.monotonic(), tuple(Item("button", "Call in", 195, 16 + 40 * i, 60, 20) for i in range(3)),
                      tuple(Text(n, 8, 18 + 40 * i, 60, 16) for i, n in enumerate(names)))
    brain.video._raw = (screen(*names).tobytes(), 0.0)
    assert click(brain, 210, 66) == ""
    brain._skip = ""
    brain.video._raw = (screen("Newman", *names[:2]).tobytes(), 0.0)  # a new row on top
    assert "rows moved" in click(brain, 210, 66)
    brain._skip, brain.did = "", [(None, brain.base.items[1], True, None)]
    assert click(brain, 210, 66) == ""  # you changed this row yourself just now


def test_the_place_is_checked_again_after_a_slow_safety_check():
    """The list moved in the second that the safety check took."""
    brain = make(["click 50 50", 'done "ok"'])
    asked = []

    async def risk(cmd, frame, context):
        asked.append(cmd.raw)
        brain.video.show("#ffffff")
        return 0.0, 1.0, "test"

    brain.gate.risk = risk
    assert asyncio.run(run_job(brain, Words("open it")))[0] == "done"
    assert asked and "click 50 50" not in brain.executor.ran
    assert "changed after your picture" in brain.talk.asked[1]


def test_a_stop_closes_a_question_that_nobody_answered():
    """The question must not block the next request, and the old step must never run."""
    brain = make(["click 50 50", 'done "new"'])
    brain.gate.risky, closed = {"click 50 50"}, []

    async def ask(cmd, verdict):
        try:
            await asyncio.sleep(30)
            return True
        except asyncio.CancelledError:
            closed.append(cmd.raw)
            raise

    brain.gate.confirm = ask

    async def scenario():
        loop = asyncio.create_task(brain.live())
        brain.hear(Words("delete it"))
        await asyncio.sleep(0.5)
        brain.stop_job()
        began = time.monotonic()
        job = brain.hear(Words("something else"))
        result = await asyncio.wait_for(asyncio.shield(job), 5)
        loop.cancel()
        await asyncio.gather(loop, return_exceptions=True)
        return result, time.monotonic() - began

    result, took = asyncio.run(scenario())
    assert closed == ["click 50 50"] and "click 50 50" not in brain.executor.ran
    assert result[0] == "done" and took < 1.5
