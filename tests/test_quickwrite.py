import array
import asyncio
import math

import pytest

import skyclaude.quickwrite as m
from skyclaude.config import Config
from skyclaude.quickwrite import QUIET_S, SHORTEST_S, QuickWrite, tidy

QUIET = array.array("h", [3] * 512).tobytes()  # 32 ms of the microphone's hum
LOUD = array.array("h", [int(8000 * math.sin(i / 3)) for i in range(512)]).tobytes()  # 32 ms of speech


def test_tidy():
    assert tidy("um, so I think uh we should go .") == "So I think we should go."
    assert tidy("  hello   world ") == "Hello world"
    assert tidy("the umbrella is here") == "The umbrella is here"
    assert tidy("") == ""


class FakeSTT:
    def __init__(self, text):
        self.text, self.calls = text, 0

    async def transcribe(self, pcm, rate):
        self.calls += 1
        return self.text if isinstance(self.text, str) else self.text[min(self.calls, len(self.text)) - 1]


class FakeBackend:
    def __init__(self, staging=True):
        self.pasted, self.staged, self.unstaged = [], [], 0
        if not staging:
            self.stage_paste = None

    def paste_text(self, text):
        self.pasted.append(text)

    def stage_paste(self, text):
        self.staged.append(text)

    def paste_staged(self):
        self.pasted.append(("staged", self.staged[-1]))

    def unstage(self):
        self.unstaged += 1

    def selected_text(self):
        return ""


class FakeSession:
    live = True

    def __init__(self, staging=True):
        self.backend, self.lines = FakeBackend(staging), []

    def out(self, line):
        self.lines.append(line)

    async def in_text_field(self):
        return True


@pytest.fixture(autouse=True)
def window(monkeypatch):
    monkeypatch.setattr(m.kwin, "active_window", lambda: ("kate", "notes.txt"))
    monkeypatch.setattr(m.kwin, "active_id", lambda: "w1", raising=False)


def make(text, staging=True):
    s, stt = FakeSession(staging), FakeSTT(text)

    async def get():
        return stt

    q = QuickWrite(s, get, Config())
    q._record = lambda: asyncio.sleep(3600)  # no microphone in tests
    return s, stt, q


async def talk(q, chunks=20):
    for _ in range(3):
        q._add(QUIET)
    for _ in range(chunks):
        q._add(LOUD)


def run_hold(names=(), text="Lunch is at noon on Friday.", seconds=SHORTEST_S + 0.1, pause=0.0, more_after_pause=False, staging=True):
    async def go():
        s, stt, q = make(text, staging)
        q.key("rightctrl", True)
        await talk(q)
        for n in names:
            q.key(n, True)
            q.key(n, False)
        await asyncio.sleep(seconds)
        if pause:
            await asyncio.sleep(pause)
            q._add(QUIET)  # quiet for a while: the words are recognized now
            await asyncio.sleep(0.02)
            if more_after_pause:
                q._add(LOUD)
        q.key("rightctrl", True)  # the key repeats
        q.key("rightctrl", False)
        await asyncio.gather(*q.jobs)
        return s, stt

    return asyncio.run(go())


def test_hold_alone_pastes_the_words():
    s, stt = run_hold()
    assert s.backend.pasted == ["Lunch is at noon on Friday. "]
    assert stt.calls == 1


def test_words_wait_on_the_clipboard_when_you_stop_talking():
    s, stt = run_hold(pause=QUIET_S + 0.05)
    assert s.backend.staged == ["Lunch is at noon on Friday. "]
    assert s.backend.pasted == [("staged", "Lunch is at noon on Friday. ")]
    assert stt.calls == 1  # nothing to recognize after you let go
    assert "ready before you let go" in s.lines[-1]


def test_new_words_after_the_pause_are_recognized_again():
    s, stt = run_hold(text=["Lunch is at noon.", "Lunch is at noon on Friday."], pause=QUIET_S + 0.05, more_after_pause=True)
    assert s.backend.staged == ["Lunch is at noon. "]
    assert s.backend.pasted == ["Lunch is at noon on Friday. "] and s.backend.unstaged == 1
    assert stt.calls == 2


def test_without_staging_the_early_words_are_pasted():
    s, stt = run_hold(pause=QUIET_S + 0.05, staging=False)
    assert s.backend.pasted == ["Lunch is at noon on Friday. "] and stt.calls == 1


def test_a_shortcut_is_not_dictation():
    s, stt = run_hold(["other"])  # Right Ctrl+C
    assert s.backend.pasted == [] and stt.calls == 0


def test_a_tap_is_not_dictation():
    s, stt = run_hold(seconds=0.05)
    assert s.backend.pasted == [] and stt.calls == 0


def test_only_hum_is_not_dictation():
    async def go():
        s, stt, q = make("Thank you.")
        q.key("rightctrl", True)
        for _ in range(40):
            q._add(QUIET)
        await asyncio.sleep(SHORTEST_S + 0.05)
        q.key("rightctrl", False)
        await asyncio.gather(*q.jobs)
        return s, stt

    s, stt = asyncio.run(go())
    assert s.backend.pasted == [] and stt.calls == 0


def test_listening_microphone_is_shared():
    async def go():
        s, stt, q = make("x")
        assert q.heard(b"\0" * 640, 16000) is False  # no key: a normal request
        q.key("rightalt", True)
        assert q.tapping
        assert q.heard(b"\0" * 640, 16000) is True  # the words are text now
        assert len(q.pcm) == 1280  # with the sound from just before the key
        q.rec.cancel()
        if q.warming:
            q.warming.cancel()

    asyncio.run(go())


def test_no_typing_into_a_terminal(monkeypatch):
    copied = []
    monkeypatch.setattr(m, "copy", copied.append)
    monkeypatch.setattr(m.kwin, "active_window", lambda: ("org.kde.konsole", "~ : bash"))
    s, stt = run_hold(text="ls minus la", pause=QUIET_S + 0.05)
    assert s.backend.pasted == [] and s.backend.staged == [] and copied == ["Ls minus la"]


def test_a_quiet_last_word_is_added():
    async def go():
        s, stt, q = make(["Turn the volume down.", "Turn the volume down to 30%."])
        fixed = []
        s.backend.fix_tail = lambda back, text: fixed.append((back, text))
        q.key("rightctrl", True)
        await talk(q)
        await asyncio.sleep(SHORTEST_S + 0.05)  # a hold, not a tap
        q._add(QUIET)  # the early text starts
        await asyncio.sleep(0.02)
        q._add(array.array("h", [int(12 * math.sin(i / 3)) for i in range(512)]).tobytes())  # a quiet word: 6 dB over the hum
        q.key("rightctrl", False)
        await asyncio.gather(*q.jobs)
        return s, fixed

    s, fixed = asyncio.run(go())
    assert s.backend.pasted == [("staged", "Turn the volume down. ")]
    assert fixed == [(2, " to 30%. ")]


def ask_run(monkeypatch, primary, selected):
    monkeypatch.setattr(m, "primary_selection", lambda: primary)

    async def go():
        s, stt, q = make("Make it shorter.")
        s.backend.selected_text = lambda: selected
        asked = []

        async def claude(said, sel, out):
            asked.append((said, sel))
            await asyncio.sleep(0.05)
            out.add(f"short: {sel}")
            out.close()
            return out.text

        q._claude = claude
        q._warm = lambda: None
        q.key("rightalt", True)
        await talk(q)
        await asyncio.sleep(SHORTEST_S + 0.05)
        q._add(QUIET)
        await asyncio.sleep(0.1)
        q.key("rightalt", False)
        await asyncio.gather(*q.jobs)
        return s, asked

    return asyncio.run(go())


def test_claude_begins_before_you_let_go(monkeypatch):
    s, asked = ask_run(monkeypatch, "Dear team, the long text.", "Dear team, the long text.")
    assert asked == [("Make it shorter.", "Dear team, the long text.")]
    assert s.backend.pasted == ["short: Dear team, the long text."]
    assert "begun before you let go" in s.lines[-1]


def test_an_old_selection_asks_claude_again(monkeypatch):
    s, asked = ask_run(monkeypatch, "an old selection", "Dear team, the long text.")
    assert asked[-1] == ("Make it shorter.", "Dear team, the long text.") and len(asked) == 2
    assert s.backend.pasted == ["short: Dear team, the long text."]


def test_claude_words_are_typed_as_they_come():
    async def go():
        s, stt, q = make("x")
        typed = []
        s.backend._type = typed.append
        a = m.Answer()

        async def feed():
            for part in [" Hi Sam,", " I come", " at six.", "\nBest", ", Kim"]:
                await asyncio.sleep(0.01)
                a.add(part)
            a.close()

        asyncio.ensure_future(feed())
        first, text = await q._write_while_it_comes(a, True)
        return s, typed, text

    s, typed, text = asyncio.run(go())
    assert "".join(typed) == "Hi Sam, I come at "  # word by word, never half a word
    assert s.backend.pasted == ["six.\nBest, Kim"]  # the new line is pasted, never pressed as Enter
    assert text == "Hi Sam, I come at six.\nBest, Kim"
