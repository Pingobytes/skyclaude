"""SkyClaude without a screen, a model or real input."""
import asyncio
import sys
import time
from types import SimpleNamespace

import pytest
from PIL import Image

from skyclaude import commands, sky
from skyclaude.act.quartz import DryRunBackend
from skyclaude.capture.ring import FrameRing
from skyclaude.clock import SessionClock
from skyclaude.commands import Command, Rejected, parse_line
from skyclaude.instant import InstantLane
from skyclaude.linux.apps import AppIndex
from skyclaude.linux.video import LiveVideo, Reflex
from skyclaude.safety import KillSwitch
from skyclaude.types import DisplayGeometry, Frame

RED, GREEN = Image.new("RGB", (100, 60), "#b3261e"), Image.new("RGB", (100, 60), "#1f9d55")


@pytest.fixture(autouse=True)
def sky_commands():
    before = set(commands.MUTATING)
    sky.enable_commands()
    yield
    commands.sky_enabled = False
    commands.MUTATING.clear()
    commands.MUTATING.update(before)


@pytest.fixture
def index(tmp_path):
    for name, generic, extra in [("KCalc", "Scientific Calculator", ""), ("Firefox", "Web Browser", ""),
                                 ("Falkon", "Web Browser", ""), ("Secret", "Hidden", "NoDisplay=true\n")]:
        (tmp_path / f"{name}.desktop").write_text(
            f"[Desktop Entry]\nType=Application\nName={name}\nGenericName={generic}\nExec={name.lower()} %u\n{extra}")
    return AppIndex([tmp_path])


def test_commands_exist_only_in_skyclaude():
    assert parse_line('open "KCalc"').args == {"text": "KCalc"}
    when = parse_line("when 10 10 20 20 #1f9d55 click 5 6 4000", width=100, height=60)
    assert when.args == {"box": (10, 10, 30, 30), "color": (0x1F, 0x9D, 0x55), "x": 5, "y": 6, "ms": 4000}
    assert isinstance(parse_line("when 90 10 20 20 change click 5 6", width=100, height=60), Rejected)
    commands.sky_enabled = False
    assert parse_line('open "KCalc"') is None and parse_line("settle") is None


def test_instant_requests_and_the_rest(index):
    lane = InstantLane(index)
    steps, rest = lane.split("open the calculator and make it look nice")
    assert [s.command.raw for s in steps] == ['open "KCalc"'] and rest == "make it look nice"
    steps, rest = lane.split("open the calculator and calculate 12 times 34")
    assert [s.command.raw for s in steps] == ['open "KCalc"', 'type "12*34="'] and not rest
    for planner in ("open the web browser", "open secret", "delete all my files", "start the timer"):
        assert lane.split(planner) == ([], planner)  # unclear, hidden or not simple
    assert lane.split("open firefox", partial=True)[0] == []  # the speaker may go on


def test_reflex_fires_once_and_reports_errors():
    fired = []
    r = Reflex((10, 10, 30, 30), None, lambda: fired.append(1))
    assert not r.check(RED, 1.0) and not r.check(RED, 2.0) and r.check(GREEN, 3.0) and r.check(RED, 4.0)
    assert fired == [1] and r.done.result()[0] == 3.0
    green = Reflex((0, 0, 100, 60), (0x2E, 0x9E, 0x3A), None)
    assert not green.check(RED, 1.0) and green.check(GREEN, 2.0)

    def refuse():
        raise RuntimeError("the screen is locked")

    bad = Reflex((0, 0, 100, 60), (0x1F, 0x9D, 0x55), refuse)
    assert bad.check(GREEN, 1.0)
    with pytest.raises(RuntimeError, match="locked"):
        bad.done.result()


class Clicker(DryRunBackend):
    def __init__(self):
        super().__init__()
        self.pressed = []

    def press_now(self, button="left"):
        self.pressed.append(time.monotonic())
        return self.pressed[-1]


def make_executor(tmp_path, index, live=True):
    clock, ring = SessionClock(), FrameRing(4)
    video = LiveVideo(clock, ring, data_dir=str(tmp_path))
    video.size, video._raw = RED.size, (RED.tobytes(), time.monotonic())
    frame = Frame(jpeg=b"", width=100, height=60, t=0.0, display=DisplayGeometry(1, 0, 0, 100, 60, 1.0))
    return sky.SkyExecutor(Clicker(), clock, KillSwitch(), live, video, index), video, frame


def test_when_clicks_at_the_change_and_gives_up_in_time(tmp_path, index):
    async def go():
        ex, video, frame = make_executor(tmp_path, index)
        cmd = Command("when", {"box": (10, 10, 30, 30), "color": None, "x": 5, "y": 6, "ms": 1000}, "when")
        job = asyncio.create_task(ex.execute(cmd, frame))
        await asyncio.sleep(0.25)
        assert not ex.backend.pressed and len(video._reflexes) == 1
        video._reflexes = [r for r in video._reflexes if not r.check(GREEN, time.monotonic())]
        res = await job
        assert res.error is None and len(ex.backend.pressed) == 1 and ex.last_reflex["reaction_ms"] < 50
        cmd.args["ms"] = 100
        res = await ex.execute(cmd, frame)
        assert "did not change" in res.error and not video._reflexes and len(ex.backend.pressed) == 1

    asyncio.run(go())


def test_stop_ends_an_armed_reflex(tmp_path, index):
    async def go():
        ex, video, frame = make_executor(tmp_path, index)
        cmd = Command("when", {"box": (10, 10, 30, 30), "color": None, "x": 5, "y": 6, "ms": 9000}, "when")
        job = asyncio.create_task(ex.execute(cmd, frame))
        await asyncio.sleep(0.2)
        ex.killswitch.trigger("test")
        res = await asyncio.wait_for(job, 1)
        assert res.error == "stopped" and not video._reflexes and not ex.backend.pressed

    asyncio.run(go())


@pytest.mark.skipif(sys.platform == "win32", reason="the app list of Linux; see test_windows.py")
def test_open_starts_only_known_apps(tmp_path, index, monkeypatch):
    started = []
    monkeypatch.setattr(sky.apps, "launch", lambda app: started.append(app.name))
    monkeypatch.setattr(sky.apps, "open_target", started.append)

    async def go():
        monkeypatch.setattr(sky.kwin, "windows", lambda: [])
        ex, _video, frame = make_executor(tmp_path, index)
        assert (await ex.execute(parse_line('open "calculator"'), frame)).error is None
        assert (await ex.execute(parse_line('open "example.com"'), frame)).error is None
        monkeypatch.setattr(sky.kwin, "windows", lambda: [{"id": "7", "app": "kcalc", "cls": "kcalc", "active": False}])
        monkeypatch.setattr(sky.kwin, "window_action", lambda *a: started.append(a) or True)
        assert (await ex.execute(parse_line('open "calculator"'), frame)).error is None  # open already: no second copy
        assert (await ex.execute(parse_line('window left "calculator"'), frame)).error is None
        assert "no open window" in (await ex.execute(parse_line('window left "firefox"'), frame)).error
        for bad in ("rm -rf /", "/etc/passwd", "file:///etc/passwd", "kcalc; reboot"):
            assert (await ex.execute(Command("open", {"text": bad}, "open"), frame)).error
        dry, _video, frame = make_executor(tmp_path, index, live=False)
        assert (await dry.execute(parse_line('open "calculator"'), frame)).error is None

    asyncio.run(go())
    assert started == ["KCalc", "https://example.com", ("7", "focus"), ("7", "left")]


def test_gate_checks_reflexes_and_enter():
    gate = sky.SkyGate(None, mode="all")
    assert gate.needs_risk_check(parse_line("when 1 1 9 9 change click 5 5"))
    assert gate.needs_risk_check(parse_line("click 5 5"))
    assert gate.needs_risk_check(parse_line('type "send it\\n"'))
    assert not gate.needs_risk_check(parse_line('type "hello"'))


def test_settle_waits_for_the_reaction_then_for_quiet():
    async def go():
        video = SimpleNamespace(changed_at=time.monotonic() - 9)
        video.quiet_for = lambda: time.monotonic() - video.changed_at
        job = asyncio.create_task(sky.settle(video, 2.0))
        await asyncio.sleep(0.1)
        assert not job.done()
        video.changed_at = t = time.monotonic()
        await job
        assert 0.1 <= time.monotonic() - t < 0.4

    asyncio.run(go())


class FakeSession:
    def __init__(self, index):
        self.lane, self.ring = InstantLane(index), SimpleNamespace(newest=lambda: SimpleNamespace(width=1280, height=720))
        self.ran, self.plans, self.stops, self.notes = [], [], 0, []
        self.busy, self.active_at = False, float("-inf")

    async def instant(self, step, asked):
        self.ran.append(step.command.raw)
        return step.command.raw + " (ok)"

    def plan(self, text, done, hold=None):
        self.plans.append((text, done, hold))

    def stop_task(self):
        self.stops += 1

    def note(self, text, done):
        self.notes.append((text, done))

    def out(self, _msg):
        pass

    def cancel(self):
        pass


def test_voice_needs_the_name_and_never_repeats_a_step(index):
    async def go():
        s = FakeSession(index)
        ear = sky.Listener(s, None, wake=True)
        assert await ear.heard("open the calculator and dance", final=True) is None and not s.ran  # not for us
        assert await ear.heard("Claude, open the calculator", final=False) and not s.ran
        assert await ear.heard("Claude, open the calculator and mix", final=False) == "mix"
        assert await ear.heard("Claude, open the calculator and mix two colors.", final=True) == "mix two colors."
        assert s.ran == ['open "KCalc"']
        ear.speculate("mix two colors.")
        ear.speculate("mix two colors.")
        assert len(s.plans) == 1 and s.plans[0][1] == ['open "KCalc" (ok)'] and not s.plans[0][2].is_set()
        assert await ear.heard("Claude, stop!", final=False) == "" and await ear.heard("Claude, stop.", final=True) == ""
        assert s.stops == 1

    asyncio.run(go())


def test_a_breath_in_the_sentence(index):
    """The first words are sometimes a complete request, and then the sentence goes on."""
    async def go():
        s = FakeSession(index)
        ear = sky.Listener(s, None)
        await ear.heard("turn the volume up", final=True)
        await ear.heard("Turn the volume up to fifty.", final=True)
        assert s.ran == ["system volume up", "system volume 50"] and ear.ran == ["system volume 50"]
        s = FakeSession(index)
        ear = sky.Listener(s, None)
        assert await ear.heard("Close this window. When", final=False) and not s.ran  # it cannot be undone
        assert await ear.heard("Close this window. When the download is done.", final=True) and not s.ran
        assert ear.silence("close this window") > ear.silence("open the calculator") > ear.silence("volume up")

    asyncio.run(go())


def test_stop_words():
    assert all(sky.STOP.match(t) for t in ("stop", "Stop that.", "cancel", "never mind", "please stop now"))
    assert not any(sky.STOP.match(t) for t in ("stop the music", "cancel my meeting"))


def test_window_and_search_requests_need_no_model(index):
    lane = InstantLane(index)
    for text, raw in {
        "minimize this": "window minimize", "maximise the window": "window maximize",
        "put the calculator on the left half of the screen": 'window left "KCalc"',
        "move this to the top right": "window top-right", "move it to the other screen": "window other-screen",
        "switch to firefox": 'window focus "Firefox"', "make it full screen": "window maximize",
        "search youtube for jazz & blues": 'open "https://www.youtube.com/results?search_query=jazz+%26+blues"',
        "google kde plasma": 'open "https://www.google.com/search?q=kde+plasma"',
    }.items():
        steps, rest = lane.split(text)
        assert [s.command.raw for s in steps] == [raw] and not rest, text
        assert isinstance(parse_line(raw), Command)
    for planner in ("search for flights on monday", "make it left aligned text", "google salt and pepper", "minimize the risk"):
        assert lane.split(planner)[0] == [], planner


def test_links_are_checked_and_limited():
    gate, link = sky.SkyGate(None, mode="all"), sky.apps.link
    assert link("github.com/kde/kwin") == "https://github.com/kde/kwin" and link("http://localhost:3000/a?b=1")
    for bad in ("javascript:alert(1)", "file:///etc/passwd", "https://user:pw@example.com/", "https://a b.com/", "/etc/passwd"):
        assert link(bad) is None, bad
    assert gate.needs_risk_check(parse_line('open "https://example.com/?d=secret"'))
    assert not gate.needs_risk_check(parse_line('open "example.com"')) and not gate.needs_risk_check(parse_line('open "KCalc"'))
    assert gate.needs_risk_check(parse_line("chase 0 0 50 50 #1f9d55"))


def test_chase_clicks_each_new_place_once():
    clicks = []
    c = sky.Chase((0, 0, 100, 60), (0x1F, 0x9D, 0x55), lambda x, y: clicks.append((x, y)))

    def at(x, y):
        picture = RED.copy()
        picture.paste("#1f9d55", (x, y, x + 10, y + 10))
        return picture

    for picture in (RED, at(20, 20), at(20, 20), at(70, 30), RED, at(70, 30)):
        assert not c.check(picture, time.monotonic())
    assert clicks == [(25, 25), (75, 35), (75, 35)] and c.clicks == 3


class FakeStt:
    def __init__(self, *texts):
        self.texts = list(texts)

    async def transcribe(self, pcm, rate):
        return self.texts.pop(0)


def test_unfinished_sentence_waits_and_follow_ups_need_no_name(index, monkeypatch):
    from skyclaude.audio import vad

    class Vad:
        _silent_ms = 0

        def __init__(self, rate):
            pass

        def feed(self, kind, _voiced=None):
            return [SimpleNamespace(kind=kind, pcm=bytes(160000))]

    monkeypatch.setattr(vad, "EnergyVAD", Vad)
    monkeypatch.setattr("skyclaude.audio.clean.HighPass", lambda rate: lambda pcm: pcm)

    async def talk(ear, *kinds):
        async def chunks():
            for k in kinds:
                yield k, 16000

        await ear.run(chunks())

    async def go():
        s = FakeSession(index)
        await talk(sky.Listener(s, FakeStt("Claude, open the calculator and", "dance a little"), wake=True), "start", "end", "start", "end")
        assert s.ran == ['open "KCalc"'] and [p[0] for p in s.plans] == ["dance a little"] and s.plans[0][2].is_set()
        s = FakeSession(index)
        await talk(sky.Listener(s, FakeStt("make it bigger", "no, the other one"), wake=True), "start", "end", "start", "end")
        assert not s.plans  # nothing happened before: the name is needed
        s.active_at = time.monotonic()
        await talk(sky.Listener(s, FakeStt("nice weather today", "no, the other one"), wake=True), "start", "end", "start", "end")
        assert [p[0] for p in s.plans] == ["no, the other one"]
        s.busy = True
        await talk(sky.Listener(s, FakeStt("stop"), wake=True), "start", "end")
        assert s.stops == 1

    asyncio.run(go())


def test_rules_file(tmp_path):
    assert sky.user_rules(tmp_path / "none.md") == ""
    (tmp_path / "r.md").write_text("Use Thunderbird for email.")
    assert "Use Thunderbird for email." in sky.user_rules(tmp_path / "r.md")


def test_a_hissing_microphone_does_not_hide_the_end_of_a_sentence():
    """A real microphone with -35 dB of noise: the old detector heard endless speech."""
    import random

    from skyclaude.audio import EnergyVAD

    rnd, vad, kinds = random.Random(1), EnergyVAD(rate=16000), []

    def sound(level, ms):
        import array
        for _ in range(ms // 30):
            pcm = array.array("h", (int(max(-32768, min(32767, rnd.gauss(0, level)))) for _ in range(480)))
            kinds.extend((vad._t, e.kind) for e in vad.feed(pcm.tobytes()) if e.kind != "speech")

    sound(580, 5000)
    kinds.clear()
    sound(6000, 900)
    sound(580, 1200)
    assert [k for _, k in kinds] == ["start", "end"]


def test_name_then_pause_and_name_in_the_middle():
    ear = sky.Listener(SimpleNamespace(busy=False, active_at=float("-inf")), None, wake=True)
    assert ear.addressed("Hey Claude, Claude, can you open it") == "can you open it"
    assert ear.addressed("and that was the news. Hey Claude, open a browser") == "open a browser"
    assert ear.addressed("the cloud is grey") is None
    assert ear.addressed("open the calculator") is None
    ear.named_at = sky.time.monotonic()
    assert ear.addressed("open the calculator") == "open the calculator"


def test_everyday_names(tmp_path, monkeypatch):
    from skyclaude.instant import InstantLane
    from skyclaude.linux import apps

    (tmp_path / "web.desktop").write_text("[Desktop Entry]\nType=Application\nName=Surf\nExec=surf\n")
    monkeypatch.setattr(apps.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="web.desktop\n"))
    lane = InstantLane(apps.AppIndex([tmp_path]))
    new = lane.split("can you open up a new browser and search up what the weather is like?")
    assert [s.command.raw for s in new[0]] == ['open "Surf" in a new window',
                                                'open "https://www.google.com/search?q=what+the+weather+is+like"'] and not new[1]
    assert lane.split("open the browser")[0][0].command.args.get("new") is None
    assert lane.split("open up youtube")[0][0].command.args["target"] == "https://www.youtube.com"


def test_no_name_is_needed():
    ear = sky.Listener(SimpleNamespace(busy=False, active_at=float("-inf")), None)
    for words in ("oh, hey, can you do this for me", "open up that", "Can you open a browser?"):
        assert ear.addressed(words) == words
    assert ear.addressed("Hey Claude, open a browser") == "open a browser"
    for words in ("Okay, thank you.", "Yeah.", "Thanks for watching!"):
        assert ear.addressed(words) is None
    ear.s.active_at = sky.time.monotonic()  # Claude just asked something
    assert ear.addressed("Yes.") == "Yes." and ear.addressed("Thank you.") is None


class Judge:
    name = "judge"

    def __init__(self, answer):
        self.answer = answer

    async def stream(self, messages, **kw):
        if isinstance(self.answer, Exception):
            raise self.answer
        yield self.answer


def check(answer, line, context="Task: x"):
    asked = []

    async def confirm(cmd, verdict):
        asked.append(verdict.reason)
        return False

    gate = sky.SkyGate(SimpleNamespace(provider=Judge(answer)), threshold=0.6, live=True, confirm=confirm)
    return asyncio.run(gate.check(parse_line(line), None, context)).action, asked


def test_only_serious_steps_ask_and_they_say_why():
    for line in ("press return", "drag 1 1 9 9", "press ctrl+v", "press alt+F4", "click 5 5"):
        assert check("OK", line) == ("allow", []), line
    assert check("SERIOUS: This sends your bank password to example.com.", "press return") == (
        "deny", ["This sends your bank password to example.com."])
    assert check("OK", 'type "sudo rm -rf /\\n"')[0] == "deny"  # a fixed rule, whatever the model says
    # no answer: ask only if the words themselves are grave
    assert check(RuntimeError("down"), "click 5 5", "Task: open the menu") == ("allow", [])
    assert check(RuntimeError("down"), "click 5 5", "Task: buy the tickets")[0] == "deny"


def test_sound_of_the_speakers_is_no_request():
    import random

    from skyclaude.audio.speech import from_speakers

    rnd = random.Random(2)
    video = [rnd.choice((-55, -30, -22, -18)) for _ in range(200)]
    heard = [-60.0] * 5 + [max(-48.0, x - 12) + rnd.gauss(0, 2) for x in video[:-5]]  # later, quieter, with noise
    person = [rnd.choice((-48, -30, -20)) for _ in range(200)]
    silence = [-90.0] * 200
    assert from_speakers(heard, video, 60) is True
    assert from_speakers(person, video, 60) is False
    assert from_speakers(person, silence, 60) is False and from_speakers(heard, video, 10) is None


def test_the_pointer_is_told_after_the_click(tmp_path, monkeypatch, capsys):
    """Each click, of any kind, and never before it is done."""
    from skyclaude.act.events import OSEvent

    monkeypatch.setenv("SKYCLAUDE_APP", "1")
    order = []
    backend = SimpleNamespace(click_at=lambda x, y, pause=0: order.append(capsys.readouterr().out), post=lambda ev: None)
    sky.show_clicks(backend)
    backend.click_at(10.4, 20)
    assert order == [""] and capsys.readouterr().out == "@at 10 20\n"
    time.sleep(0.04)
    backend.post(OSEvent("mouse_move", 5, 6))
    assert capsys.readouterr().out == ""
    backend.post(OSEvent("mouse_down", None, None, button="right"))
    assert capsys.readouterr().out == "@at 5 6\n"


def test_noise_of_speech_does_not_send_a_request_to_claude(index):
    lane = InstantLane(index)
    lane.titled = lambda name: name == "Project Notes"
    for text, raws in {
        "um... can you, um, can you open up the calculator": ['open "KCalc"'],
        "maximize the the window": ["window maximize"],
        "open a new tab in firefox": ['window focus "Firefox"', "press ctrl+t"],
        "can you open a new window in Firefox": ['open "Firefox" in a new window'],
        "so can you just... Minimize the video that's playing right now or like it's it's paused right now, "
        "but can you just minimize it?": ['window minimize "@video"'],
        "switch to Project Notes": ['window focus "Project Notes"'],
    }.items():
        steps, rest = lane.split(text)
        assert [s.command.raw for s in steps] == raws and not rest, text
    assert lane.split("switch to Something Else")[0] == []  # no window has this title
    assert lane.split("um... why is this slow") == ([], "um... why is this slow")  # Claude gets your words
    assert lane.split("type um hello")[0][0].command.args["text"] == "um hello"  # dictation keeps every word


def test_no_claude_look_starts_for_what_runs_here(index):
    async def go():
        s = FakeSession(index)
        ear = sky.Listener(s, None)
        assert not ear.for_claude("open the calculator") and ear.for_claude("open the calculator and add two numbers")

    asyncio.run(go())


def test_the_video_window_is_found():
    windows = [{"title": "Mail", "minimized": False}, {"title": "Rowing final - YouTube - Chrome", "minimized": False},
               {"title": "Cooking rice - Chrome", "minimized": False}]
    assert sky.apps.video_window(["Cooking rice"], windows) is windows[2]
    assert sky.apps.video_window([], windows) is windows[1] and sky.apps.video_window([], windows[:1]) is None


def test_a_new_tab_in_a_browser_uses_real_keys(index):
    steps, _ = InstantLane(index).split("open a new tab in firefox")
    assert steps[1].command.args == parse_line("press ctrl+t").args
