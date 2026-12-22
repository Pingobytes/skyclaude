"""Short requests in free words (short.py): fixed rules around a small local model."""
from types import SimpleNamespace

import pytest

from skyclaude import short, sky
from skyclaude.instant import InstantLane
from skyclaude.short import Short, allowed, bare, numbers, place

CHATS = ["Paper boat racing game concept, Working, No project", "Font Type for a Holiday Album, Done", "Sister's new school options, No project", "Pull requests", "Usage"]


@pytest.fixture(autouse=True)
def verbs(monkeypatch):
    from skyclaude import commands

    monkeypatch.setattr(commands, "SKY_VERBS", set(commands.SKY_VERBS))
    sky.enable_commands()


class Model:
    """Gives fixed answers and writes down the questions."""

    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def ready(self):
        return True

    def pick(self, system, user, grammar, tokens):
        said = user.rsplit("The person says: ", 1)[-1]
        self.asked.append((said, user, grammar))
        return self.answers.get(said, ("none", 1.0))


def lane(answers=None, names=CHATS, windows=(("google-chrome", "Linked accounts - Google Chrome"),), active="editor Main window"):
    own = InstantLane()
    own.short = Short()
    own.short.brain = Model(answers or {})
    own.short.see([SimpleNamespace(name=n, role="button") for n in names], list(windows), active)
    own.buttons = lambda: list(names)
    return own


def run(own, said):
    if own.short.worth(said):
        own.short.think(said)
    steps, rest = own.split(said)
    return [s.command.raw for s in steps], rest


def test_the_name_alone_is_enough():
    own = lane()
    own.short.brain = None  # no model installed
    assert run(own, "Paper boat racing.") == ([f'tap "{CHATS[0]}"'], "")
    assert run(own, "font type.") == ([f'tap "{CHATS[1]}"'], "")
    for said in ("Festival", "Yeah, that's fine.", "Usage", "the kettle is in the new box", "delete the font type"):
        assert run(own, said) == ([], said), said


def test_the_model_picks_and_the_rules_check():
    own = lane({"um the boat one please": ("tap 1", 0.99), "the chrome window": ("focus w1", 0.99), "the usage page": ("tap 5", 0.5), "make it nicer": ("louder", 1.0),
                "show me the zebra": ("tap 2", 1.0)})
    assert run(own, "um the boat one please") == ([f'tap "{CHATS[0]}"'], "")
    assert run(own, "the chrome window") == (['window focus "Linked accounts - Google Chrome"'], "")
    assert run(own, "the usage page")[0] == []  # not sure enough
    assert run(own, "make it nicer")[0] == [] and run(own, "show me the zebra")[0] == []  # it invented something


def test_a_bit_more_repeats_the_last_step():
    own = lane({"a bit more": ("quieter", 0.97), "up a bit more": ("up", 1.0), "okay make that sixty": ("volume 60", 1.0), "make that a lot": ("volume 90", 1.0)})
    assert run(own, "a bit more")[0] == []  # nothing happened before
    own.short.did("system volume down")
    assert run(own, "a bit more")[0] == ["system volume down"]
    assert run(own, "up a bit more")[0] == ["system volume up"]
    assert run(own, "okay make that sixty")[0] == ["system volume 60"] and run(own, "make that a lot")[0] == []
    own.short._last_t -= 100
    assert run(own, "a bit more")[0] == []


def test_long_or_weighty_sentences_never_reach_the_model():
    own = lane()
    for said in ("tell it to add the photos", "delete the font type chat", "close the boat one", "why is it so slow", "don't skip this", " ".join(["word"] * 20)):
        assert not own.short.worth(said), said


def test_only_places_are_offered():
    for role, name in [("button", "Delete"), ("button", "Send"), ("button", "Authorize ExampleGames"), ("button", "Subscribe"), ("button", "Settle thread"), ("button", "Allow"),
                       ("entry", "Search"), ("toggle button", "Cost"), ("button", "New thread"), ("button", "Close"), ("button", "Pay now"), ("list item", "x")]:
        assert not place(role, name), name
    assert place("button", CHATS[0]) and place("page tab", "Weather - Google Search") and place("list item", "Trash")
    own = lane({"the boat one": ("tap 1", 1.0)}, active="org.kde.polkit-kde-authentication-agent-1 Authentication")
    assert run(own, "the boat one")[0] == []


def test_send_it_only_after_typing():
    import time

    own = lane()
    assert run(own, "and yeah, just send it.")[0] == []
    own.short.typed_t = time.monotonic()
    steps, rest = own.split("and yeah, just send it.")
    assert steps[0].command.raw == "press return" and steps[0].field and rest == ""
    assert run(own, "send it to my brother")[0] == [] and run(own, "don't send it")[0] == []


def test_numbers_and_words():
    assert numbers("put it to twenty five") >= {25} and numbers("make it 40 please") == {40}
    assert allowed("next", "skip this one", "") and not allowed("next", "the next one is my favorite", "") and not allowed("play", "play the race video", "")
    assert not allowed("tap Settled 82", "settle this one", "") and bare("no idea what that is", CHATS) is None
    assert "tap" not in short.grammar(0, 0) and '"3"' in short.grammar(3, 0)


def test_the_listener_asks_the_model_in_the_pause():
    import asyncio

    own = lane({"um the boat one please": ("tap 1", 0.99)})
    s = SimpleNamespace(short=own.short, lane=own, THINK_S=0.2, tele=SimpleNamespace(event=lambda *a, **k: None))
    asyncio.run(sky.Session.think(s, "um the boat one please"))
    assert own.split("um the boat one please")[1] == "" and len(own.short.brain.asked) == 1
    asyncio.run(sky.Session.think(s, "um the boat one please"))
    assert len(own.short.brain.asked) == 1  # the answer is known


def test_repeats_need_no_model():
    own = lane()
    own.short.brain = None
    for last, said, want in [("system volume down", "a bit more", "system volume down"), ("system volume up", "up a bit more", "system volume up"), ("system volume up", "down a bit", "system volume down"),
                             ("system volume 40", "okay make that sixty", "system volume 60"), ("system volume up", "Can you just put it to 20?", "system volume 20"),
                             ("system media next", "another one", "system media next"), ("scroll 640 360 0 600", "keep going", "scroll 640 360 0 600"), ("scroll 640 360 0 600", "further", "scroll 640 360 0 600")]:
        own.short.did(last)
        assert run(own, said)[0] == [want], said
    for last, said in [("system volume up", "I have ninety of them"), ("system volume up", "twenty more minutes"), ("system media next", "sixty"), ("press alt+left", "up"), ("system volume up", "that's more like it")]:
        own.short.did(last)
        assert run(own, said)[0] == [], said
    own.short.did("tap \"x\"")
    assert run(own, "again")[0] == []
