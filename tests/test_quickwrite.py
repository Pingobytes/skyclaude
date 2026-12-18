import asyncio
import time

from skyclaude.config import Config
from skyclaude.quickwrite import SHORTEST_S, QuickWrite, tidy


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
        return self.text


class FakeBackend:
    def __init__(self):
        self.pasted = []

    def paste_text(self, text):
        self.pasted.append(text)

    def selected_text(self):
        return ""


class FakeSession:
    live = True

    def __init__(self):
        self.backend, self.lines = FakeBackend(), []

    def out(self, line):
        self.lines.append(line)

    async def in_text_field(self):
        return True


def run_hold(names, text="Lunch is at noon on Friday.", seconds=SHORTEST_S + 0.1):
    async def go():
        s, stt = FakeSession(), FakeSTT(text)

        async def get():
            return stt

        q = QuickWrite(s, get, Config())
        q._record = lambda: asyncio.sleep(3600)  # no microphone in tests
        import skyclaude.quickwrite as m
        was, m.kwin.active_window = m.kwin.active_window, lambda: ("kate", "notes.txt")
        q.key("rightctrl", True)
        q.pcm += b"\0\1" * 16000  # one second of sound
        for n in names:
            q.key(n, True)
            q.key(n, False)
        await asyncio.sleep(seconds)
        q.key("rightctrl", True)  # the key repeats
        q.key("rightctrl", False)
        await asyncio.gather(*q.jobs)
        m.kwin.active_window = was
        return s, stt

    return asyncio.run(go())


def test_hold_alone_pastes_the_words():
    s, stt = run_hold([])
    assert s.backend.pasted == ["Lunch is at noon on Friday. "]
    assert stt.calls == 1


def test_a_shortcut_is_not_dictation():
    s, stt = run_hold(["other"])  # Right Ctrl+C
    assert s.backend.pasted == [] and stt.calls == 0


def test_a_tap_is_not_dictation():
    s, stt = run_hold([], seconds=0.05)
    assert s.backend.pasted == [] and stt.calls == 0


def test_listening_microphone_is_shared():
    async def go():
        s, stt = FakeSession(), FakeSTT("x")

        async def get():
            return stt

        q = QuickWrite(s, get, Config())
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
    import skyclaude.quickwrite as m

    copied = []
    monkeypatch.setattr(m, "copy", copied.append)

    async def go():
        s, stt = FakeSession(), FakeSTT("ls minus la")

        async def get():
            return stt

        q = QuickWrite(s, get, Config())
        q._record = lambda: asyncio.sleep(3600)
        monkeypatch.setattr(m.kwin, "active_window", lambda: ("org.kde.konsole", "~ : bash"))
        q.key("rightctrl", True)
        q.pcm += b"\0\1" * 16000
        await asyncio.sleep(SHORTEST_S + 0.05)
        q.key("rightctrl", False)
        await asyncio.gather(*q.jobs)
        return s

    s = asyncio.run(go())
    assert s.backend.pasted == [] and copied == ["Ls minus la"]
