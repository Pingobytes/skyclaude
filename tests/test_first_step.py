"""The first step for new requests: button names, settings pages, and when to leave it to Claude."""
import asyncio
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from skyclaude.guess import Guess, folder
from skyclaude.learned import Memory
from skyclaude.desktop import settings
from skyclaude.linux.names import Item, same_name
from skyclaude.linux.settings import Page
from skyclaude.sky_live import Words

from test_sky_live import make, run_job, sky_commands  # noqa: F401

MODEL = folder(str(Path.home() / ".skyclaude"))
PAGES = [Page("kcm_fonts", "Fonts", "Configure fonts", ("text size", "font size")), Page("kcm_bluetooth", "Bluetooth", "Manage Bluetooth devices", ()),
         Page("kcm_nightlight", "Night Light", "Adjust color temperature at night", ("blue light",))]


def items(names, role="list item"):
    return [Item(role, n, 0, i * 30, 100, 30, "w") for i, n in enumerate(names.split("|"))]


@pytest.fixture(scope="module")
def guess():
    pytest.importorskip("model2vec")
    if not MODEL.exists():
        pytest.skip("the model is not installed")
    g = Guess(MODEL)
    g.learn_pages(PAGES)
    return g


def test_a_clear_entry_is_found(guess):
    side = items("Keyboard|Sound|Text & Fonts|Users|Printers")
    for request, name in {"show the keyboard page": "Keyboard", "Please open the printers.": "Printers",
                          "show the users and tell me how many there are": "Users"}.items():
        assert guess.step(request, side)[0].name == name, request


def test_the_rest_goes_to_claude(guess):
    player = items("Library|Albums") + items("Play|Delete|Install|Start Recording|Print|Send", "button")
    for request in ("play jazz", "delete the album", "install gimp", "start recording", "print two copies", "send it", "open the last album",
                    "don't open the library", "what is in my library", "open my bank", "turn on the library"):
        assert guess.step(request, player) is None, request
    assert guess.step("open the settings", items("Settings|Settings")) is None  # two places


def test_settings_pages(guess):
    for request, page in {"change the text size": "Fonts", "night light settings": "Night Light", "turn on bluetooth": "Bluetooth"}.items():
        assert guess.page(request)[0].name == page, request
    for request in ("write a letter", "pair my headphones", "what is the weather", "delete bluetooth"):
        assert guess.page(request) is None, request


def test_names():
    assert same_name("&Open File…", "open file") is False  # the mnemonic sign is an "and" here
    assert same_name("Open File...", "open file") and same_name("Text & Fonts", "text and fonts")
    assert settings.named(PAGES, "night light").id == "kcm_nightlight" and settings.named(PAGES, "kcm_fonts").name == "Fonts"
    assert settings.named(PAGES, "blue light").name == "Night Light" and settings.named(PAGES, "bank") is None


class Fixed:
    """A guess without a model."""

    def __init__(self, item=None, page=None):
        self.item, self.found = item, page

    def possible(self, _r):
        return True

    def step(self, _r, found):
        return (self.item, 0.9) if self.item and found else None

    def page(self, _r):
        return (self.found, 0.9) if self.found else None


def ready(answers, guess, tmp_path, monkeypatch, over="w"):
    brain = make(answers)
    clicks = []
    brain.guess, brain.memory = guess, Memory(tmp_path / "m.json")
    brain.names = SimpleNamespace(read=lambda: [guess.item] if guess.item else [], items=[], window="", _lock=SimpleNamespace(locked=lambda: False))
    brain.executor.opening = None
    brain.executor._free = lambda item: over == item.window
    brain.executor.backend = SimpleNamespace(click_at=lambda x, y: clicks.append((x, y)), move_to=lambda x, y: None)
    return brain, clicks


def test_click_first_then_claude_looks(tmp_path, monkeypatch, sky_commands):  # noqa: F811
    item = items("Keyboard")[0]
    brain, clicks = ready(['done "open"'], Fixed(item), tmp_path, monkeypatch)
    assert asyncio.run(run_job(brain, Words("show the keyboard page")))[0] == "done"
    assert clicks == [(50, 15)] and len(brain.talk.asked) == 1 and "guessed the first step" in brain.talk.asked[0]
    assert [s[0] for s in brain.memory.items["show the keyboard page"]["steps"]] == ['tap "Keyboard"']


def test_a_repaired_guess_is_not_remembered(tmp_path, monkeypatch, sky_commands):  # noqa: F811
    brain, clicks = ready(['tap "Sound"', 'done "ok"', 'done "ok"'], Fixed(items("Keyboard")[0]), tmp_path, monkeypatch)
    asyncio.run(run_job(brain, Words("show the keyboard page")))
    assert len(clicks) == 1 and not brain.memory.items


def test_no_guess_under_another_window_or_unfinished_words(tmp_path, monkeypatch, sky_commands):  # noqa: F811
    brain, clicks = ready(['done "ok"'], Fixed(items("Keyboard")[0]), tmp_path, monkeypatch, over="other")
    asyncio.run(run_job(brain, Words("show the keyboard page")))
    assert not clicks

    async def go():
        hold = asyncio.Event()
        brain, clicks = ready(['done "ok"'], Fixed(items("Keyboard")[0]), tmp_path / "b", monkeypatch)

        async def during(b):
            await asyncio.sleep(0.15)
            assert not clicks  # you are still talking
            hold.set()

        await run_job(brain, Words("show the keyboard page", hold=hold), during=during)
        assert len(clicks) == 1

    asyncio.run(go())


def test_settings_page_only_if_it_is_about_settings(tmp_path, monkeypatch, sky_commands):  # noqa: F811
    shown = []
    monkeypatch.setattr(settings, "show", lambda p: shown.append(p.id))
    for request, n in (("change the font", 0), ("change the font settings", 1)):
        shown.clear()
        brain, _ = ready(['done "ok"'], Fixed(page=PAGES[0]), tmp_path, monkeypatch)
        brain.memory = None
        asyncio.run(run_job(brain, Words(request)))
        assert len(shown) == n, request
