"""Sentences that independent reviewers found: each one did the wrong thing once, or was slow for no reason."""
import pytest

from skyclaude.hands import State
from skyclaude.instant import InstantLane, harmless
from skyclaude.linux.apps import App, AppIndex

from test_hands import sky_commands  # noqa: F401


def index():
    own = AppIndex([])
    own.usual = lambda name: next((a for a in own.apps if a.name == "Google Chrome" and name == "browser"), None)
    for name, exact, kind in (("Level Up Together (2D)", "level up together 2d", ""), ("Htop", "htop", "process viewer"), ("Elisa", "elisa", "music player"),
                              ("Startup Apps", "startup apps", ""), ("Google Chrome", "google chrome", "web browser"), ("Kate", "kate", "advanced text editor")):
        own.apps.append(App(name, f"/x/{name}.desktop", frozenset({exact, kind} - {""}), frozenset(f"{exact} {kind}".split())))
    return own


LANE = InstantLane(index())


def split(text, partial=False, **now):
    LANE.now = lambda: State(**now)
    try:
        steps, rest = LANE.split(text, partial=partial)
        return [f"{s.command.raw}" for s in steps], rest
    finally:
        LANE.now = State


@pytest.mark.parametrize("words", [
    "Raise the volume 10 percent", "Lower the volume 5 percent", "Increase brightness 10 percent", "Dim the screen 10 percent", "Screen two", "Monitor 1",
    "Shut up.", "Open up!", "Kill the process", "Kill the music", "Close apps", "Close the apps", "Close the windows, it's raining.",
    "Close the window, it's cold.", "Quit it!", "Kill it!", "Shut it.", "Close this window, actually keep it", "Close this window. No, wait", "Close Chrome, no, Firefox",
    "Click and drag the file", "Click and hold the button", "Click and subscribe", "Lock it up", "Lock it and throw away the key", "Go to sleep, honey",
    "Look up salt and pepper", "Search for a good restaurant nearby and book a table", "Find out what time the movie starts and book two tickets",
    "Type hello, send it", "Type two diabetes is common", "Type faster", "Google is evil", "Google it", "Look up there", "When does he close?", "Find out where she went",
    "Let me know when you see him", "Tell me when the message arrives", "Don't close it", "He said close the window", "How do I close this window?",
])
def test_does_not_act(words):
    assert split(words)[0] == []


@pytest.mark.parametrize("words, want", [
    ("Set a timer for an hour and a half", 'system remind 5400 "The time is up."'), ("Set a timer for one hour and ten minutes", 'system remind 4200 "The time is up."'),
    ("Set a timer for two minutes and thirty seconds", 'system remind 150 "The time is up."'), ("an hour and 20 minutes timer", 'system remind 4800 "The time is up."'),
    ("Set a timer for two and a half hours", 'system remind 9000 "The time is up."'),
    ("Set the volume to 10 percent", "system volume 10"), ("Volume 30", "system volume 30"), ("turn it up to 50", "system volume 50"), ("turn the volume down to 20", "system volume 20"),
    ("Full volume", "system volume 100"), ("Max brightness", "system brightness 100"), ("Set the brightness to 40 percent", "system brightness 40"),
    ("Dim the screen to 30 percent", "system brightness 30"), ("Close it", "window close"), ("Close this window", "window close"), ("Close Chrome", 'window close "Google Chrome"'),
    ("Close Chrome, it's frozen", 'window close "Google Chrome"'), ("I want to open Kate", 'open "Kate"'), ("Let's open Kate", 'open "Kate"'),
    ("Copy this", "press ctrl+c"), ("Undo it", "press ctrl+z"), ("Select everything", "press ctrl+a"), ("Back", "press alt+left"), ("Open a tab", "press ctrl+t"),
    ("Scroll back up", "scroll 640 360 0 -600"), ("Scroll all the way down", "press ctrl+end"), ("Skip thirty seconds", "system media forward 30"),
    ("Back ten seconds", "system media back 10"), ("Exit full screen", "window fullscreen"), ("Hide this", "window minimize"), ("Bring Chrome to the front", 'window focus "Google Chrome"'),
    ("Incognito", 'open "Google Chrome" in a private window'), ("Play lofi beats on YouTube", 'open "https://www.youtube.com/results?search_query=lofi+beats"'), ("Refresh", "press f5"),
])
def test_runs_here(words, want):
    assert split(words) == ([want], "")


def test_the_second_order_is_not_lost():
    assert split("Set a timer for five minutes and play music") == (['system remind 300 "The time is up."', "system media play"], "")
    assert split("Create a folder called salt and pepper")[0] == []
    assert split("Set a timer for an hour and a half and play music")[0] == []  # for Claude, not 60 minutes


def test_half_a_sentence():
    for words in ("Look up salt and", "Click and", "Create a folder called salt and", "Click and drag"):
        assert split(words, partial=True)[0] == [], words


def test_somebody_counts():
    assert split("One, two, three", marks=9)[0] == [] and split("Take five.", marks=9)[0] == []
    assert split("Five.", marks=9) == (["number 5"], "")


def test_an_alarm_at_a_time():
    steps, rest = LANE.split("Set an alarm for half past six")
    assert steps[0].command.args["text"] == "This is your alarm." and not rest
    assert LANE.split("Set an alarm for 6:30")[0] and LANE.split("Set an alarm for ten minutes")[0][0].command.args["value"] == "600"


def test_refresh_needs_no_check():
    assert LANE.split("Refresh")[0][0].plain and LANE.split("Reload the page")[0][0].plain


@pytest.mark.parametrize("label", ["Cancel subscription", "Start free trial", "Place your bet", "Withdraw", "Payments", "Orders", "Move to bin", "Wipe", "Deletes", "Factory defaults",
                                   "Make public", "Deploy", "Merge", "Log off", "Hibernate", "End task"])
def test_weighty(label):
    assert not harmless([label]) and split(f"click {label}")[0] == []


def test_again_never_repeats_what_can_lose_something():
    from skyclaude.commands import parse_line
    from skyclaude.hands import repeatable

    for keys in ("del", "shift+del", "alt+f4", "ctrl+q", "ctrl+shift+w", "ctrl+w", "return", "space"):
        assert not repeatable(parse_line(f"press {keys}")), keys
    for keys in ("down", "tab", "ctrl+z", "pagedown", "ctrl+tab", "alt+left"):
        assert repeatable(parse_line(f"press {keys}")), keys


@pytest.mark.parametrize("label", ["Archive", "Forward", "Leave meeting", "Push", "Give access", "Go live"])
def test_claude_looks_before_these(label):
    assert split(f"click {label}")[0] == []
