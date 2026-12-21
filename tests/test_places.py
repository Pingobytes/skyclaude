"""Go to a chat or tab by its name, volume follow-ups, new tab with a search, and KWin script numbers."""

import pytest

from skyclaude import hands, places, sky
from skyclaude.instant import InstantLane

CHATS = ["Small boat racing garden show, Working, No project", "Garden Party Menu for a Big Family, Done, No project", "Lighthouse Model, No project",
         "Town's tea fair prospects, No project", "Garden, No project", "Thread actions for Lighthouse Model", "New thread in Workshop", "Settle thread",
         "Delete account", "Send message", "Simple Bread Recipe Page for Beginners, Done, No project"]


@pytest.fixture
def lane():
    sky.enable_commands()
    lane = InstantLane()
    lane.buttons = lambda: CHATS
    return lane


def raws(lane, text):
    steps, rest = lane.split(text)
    return None if rest else [s.command.raw for s in steps]


@pytest.mark.parametrize("said, name", [
    ("Now go back to Smell bought racing.", CHATS[0]), ("see okay now can you go back to small boot racing", CHATS[0]),
    ("Right, can you just go to garden party menu for a big?", CHATS[1]), ("go to the lighthouse model chat", CHATS[2]),
    ("open the tea fair proposal", CHATS[3]), ("go to garden", CHATS[4]),
])
def test_a_chat_by_its_name_also_misheard(lane, said, name):
    assert raws(lane, said) == [f'tap "{name}"']


@pytest.mark.parametrize("said", ["go back to Lightroom", "go to the next done one as well", "go to bed", "open delete account", "go to send message", "go to it",
                                  "go to the doctor", "open the payment page", "delete small boat racing", "go to the family"])
def test_not_sure_or_serious_goes_to_claude(lane, said):
    assert not any(r.startswith("tap") for r in raws(lane, said) or [])


def test_two_names_that_fit_go_to_claude():
    assert places.nearest("budget", ["Budget 2026", "Budget 2027"]) is None
    assert places.nearest("budget 2027", ["Budget 2026", "Budget 2027"]) == "Budget 2027"


@pytest.mark.parametrize("said, raw", [
    ("up a bit more", "system volume up"), ("Lowered a bit more.", "system volume down"), ("a bit more", "system volume down"),
    ("Can you just put it to 20?", "system volume 20"), ("put it back up", "system volume up"),
])
def test_after_a_volume_step_short_words_are_clear(lane, said, raw):
    assert raws(lane, said) != [raw]
    lane.now = lambda: hands.State(level="system volume down")
    assert raws(lane, said) == [raw]


@pytest.mark.parametrize("said", ["up", "down", "go up", "close it", "put it on the left", "set it to 300", "scroll up a bit"])
def test_other_words_are_not_the_volume(lane, said):
    lane.now = lambda: hands.State(level="system volume down")
    assert not any(r.startswith("system volume") for r in raws(lane, said) or [])


def test_music_on_and_lower_in_one_sentence(lane):
    assert raws(lane, "Can you put the music back on and just lower it a bit?") == ["system media play", "system volume down"]
    assert raws(lane, "Can you pose music?") == ["system media pause"]


def test_a_new_tab_goes_to_the_browser_and_takes_the_search(lane):
    lane.tab_app = lambda: "Google Chrome"
    want = ['window focus "Google Chrome"', "press ctrl+t", 'type "what\'s the tide going to be like for the next three days\\n"']
    assert raws(lane, "Right now, can you open up a new tab, search up, what's the tide going to be like for the next three days?") == want
    lane.tab_app = lambda: ""  # a browser is active already
    assert raws(lane, "open a new tab") == ["press ctrl+t"]


def test_the_larger_local_model_never_acts_without_lines_of_claude():
    from skyclaude.linux.react import Reactor

    r = Reactor(None, None, None, None, lambda: False, lambda: 9.0, lambda *a: None, fast=object(), goal="send my question")
    assert not r.active and not hasattr(r, "watch")


def test_a_taken_script_number_in_kwin_is_started_another_way(monkeypatch):
    from skyclaude.linux import kwin

    calls = []
    monkeypatch.setattr(kwin, "_call", lambda conn, path, iface, member, *a, **k: calls.append((path, member)) or (0,))
    monkeypatch.setattr(kwin, "_taken", set())
    kwin._start(None, 3)
    kwin._start(None, 3, again=True)
    kwin._start(None, 3)
    assert calls == [("/Scripting/Script3", "run"), ("/Scripting", "start"), ("/Scripting", "start")]
