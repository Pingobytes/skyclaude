"""Requests that run on this computer, and the ones that only look like them."""
import datetime as dt

import pytest

from skyclaude import commands, everyday
from skyclaude.commands import parse_line
from skyclaude.instant import InstantLane
from skyclaude.sky import enable_commands


@pytest.fixture(autouse=True)
def sky_commands():
    before = set(commands.MUTATING)
    enable_commands()
    yield
    commands.sky_enabled = False
    commands.MUTATING.clear()
    commands.MUTATING.update(before)


class Apps:
    """No real programs: the result must not depend on this computer."""

    def find(self, _name):
        return None

    find_open = find

    def is_browser(self, _app):
        return False

    def usual(self, _kind):
        return None


LANE = InstantLane(Apps())


def lines(text):
    steps, rest = LANE.split(text)
    return [s.command.raw for s in steps], rest


@pytest.mark.parametrize("words, want", [
    ("turn the volume up a little", "system volume up"),
    ("Mute it, the neighbors will hear", "system sound off"),
    ("mute my microphone", "system microphone off"),
    ("pause the music", "system media pause"),
    ("rewind thirty seconds", "system media back 30"),
    ("skip ahead ten minutes", "system media forward 600"),
    ("make the screen brighter, it's too dark in here", "system brightness up"),
    ("dark mode on, please", "system theme dark"),
    ("lock my computer", "system lock now"),
    ("minimize everything and show the desktop", "system desktop now"),
    ("switch to the next tab", "press ctrl+tab"),
    ("close this window", "window close"),
    ("set a timer for twenty five minutes so I can focus", 'system remind 1500 "The time is up."'),
    ("remind me to eat and drink in an hour and a half", 'system remind 5400 "eat and drink"'),
    ("turn the volume down to thirty percent", "system volume 30"),
    ("increase the screen brightness to eighty percent", "system brightness 80"),
    ("convert fifty four kilometers to miles", 'say "54 kilometers is 33.554 miles."'),
    ("what is 20 degrees celsius in fahrenheit", 'say "20 °C is 68 °F."'),
    ("how do you spell necessary", 'say "necessary: N E C E S S A R Y"'),
    ("what does ubiquitous mean", 'open "https://www.google.com/search?q=define+ubiquitous"'),
    ("Type thank you for your patience, I'll get back to you", 'type "thank you for your patience, I\'ll get back to you"'),
    ("set a timer for five minutes, I need to study", 'system remind 300 "The time is up."'),
    ("mute the microphone for a second, sorry, there's a dog barking", "system microphone off"),
    ("switch the desktop to dark mode", "system theme dark"),
    ("what song is this", "system playing now"),
    ("can you tell me what's playing in the music app", "system playing now"),
    ("create a new folder on the desktop called Taxes 2026", 'system newfolder desktop "Taxes 2026"'),
    ("make a text file called notes in my documents", 'system newfile documents "notes"'),
    ("what is a fifteen percent tip on forty two dollars", 'say "6.3"'),
    ("find out how many calories are in a banana", 'open "https://www.google.com/search?q=how+many+calories+are+in+a+banana"'),
    ("show me the price of bitcoin right now", 'open "https://www.google.com/search?q=the+price+of+bitcoin"'),
    ("search for the best Italian restaurants", 'open "https://www.google.com/search?q=the+best+Italian+restaurants"'),
    ("convert fifty euros to dollars", 'open "https://www.google.com/search?q=convert+fifty+euros+to+dollars"'),
    ("what time does the bank close", 'open "https://www.google.com/search?q=what+time+does+the+bank+close"'),
    ("what is 5 and 3 plus 2", None),
    ("what's 77 times 29", 'say "2,233"'),
    ("what is 15 percent of 80", 'say "12"'),
])
def test_everyday(words, want):
    assert lines(words) == (([want], "") if want else ([], words))


def test_time_in_a_city():
    for words in ("what time is it in Tokyo", "What time is it in Tokyo right now"):
        steps, rest = lines(words)
        assert len(steps) == 1 and "in Tokyo" in steps[0] and not rest


NOT_LOCAL = """search for the best photo in this folder
find out what is in this file
find out why my computer is slow
show me the price of this
what is the cost of the laptop on the left
what time does my meeting close
create a folder called ../../etc
make a file with the names from this page
type my address
type hello and press enter
type "be right back" in the Discord chat
type the number from the email
turn the volume up 10
turn the volume up by ten percent
set the volume to two hundred
what does this mean
what does that word mean
define this
convert this pdf to word
convert the file to mp3
go ahead
next
close the deal with Mark
close all tabs
close the door
close my bank account
quit smoking
kill the process that uses most memory
delete this
skip the ad
skip the next three songs on the playlist
play some jazz
play it on the TV
play the new Taylor Swift album
pause the download
stop the download
turn it off
turn off the lights
turn off the computer
turn up the heating
turn up the volume in Spotify only
mute Discord
mute the Zoom call for Anna
save this as a pdf
save the picture to my desktop
lock the door
lock the file
make the text bigger in Word
make it bigger
restore the backup
open the last document
open the last email
go back to work
go back to the first song in the list
what time is it in my hotel
what is the time difference to Tokyo
what day is Christmas
what is 2 factor authentication
what is 5g
what's 9-11
call me at 5 - 6
what is the weather channel
remind me to call mom tomorrow at four
remind me when the build is done
remind me at the end of the day to lock up
set an alarm for my meeting
set the volume of the game to 30
set the brightness of my keyboard to 50
refresh my memory about the French revolution
the volume is 30 percent of the total
I think that the movie was too dark
silence of the lambs
previous
it is dark outside
show me the desktop computers on Amazon
the music, can you turn it off
how much space is there on the moon
zoom in on the map of France
search for my file and open it"""


@pytest.mark.parametrize("words", NOT_LOCAL.splitlines())
def test_these_need_claude(words):
    assert lines(words)[0] == []


@pytest.mark.parametrize("words", ["Close this window. When the download is done.", "mute it, but not Spotify", "pause the music, in ten minutes",
                                   "lock the screen, if I am away"])
def test_a_condition_changes_the_first_part(words):
    assert lines(words) == ([], words)


def test_only_the_first_part_is_local():
    assert lines("take a screenshot and send it to Bob") == (["system screenshot screen"], "send it to Bob")


def test_clock_times():
    now = dt.datetime(2026, 12, 16, 13, 0)
    for words, minutes in (("four thirty", 210), ("half past 3", 150), ("quarter to 2", 45), ("9 am", 20 * 60), ("1", 12 * 60), ("noon", 23 * 60)):
        assert everyday.until(words, now) == minutes * 60, words
    for words in ("four five", "25:00", "my meeting"):
        assert everyday.until(words, now) is None


def test_sums():
    assert everyday.sum_to_type("calculate 12 times 34") == "12*34="
    for words in ("1 / 0", "9-11", "2 ** 9", "__import__('os')", "5g"):
        assert everyday.calculate(words) is None


def test_the_new_lines_are_checked():
    for good in ("system volume 30", "system media next", 'choose 10 10 "Double"', "window close"):
        assert parse_line(good).verb in {"system", "choose", "window"}
    for bad in ("system shutdown now", "system volume loud", "choose 10 10"):
        assert not hasattr(parse_line(bad), "verb"), bad


def test_dictation_needs_a_text_field():
    import asyncio
    from types import SimpleNamespace

    from skyclaude.sky_live import LiveSession

    step = LANE.split("type dear Margaret, thank you")[0][0]
    assert step.field
    s = LiveSession.__new__(LiveSession)
    for focus, want in (("text", True), ("push button", False), ("", False)):
        s.brain = SimpleNamespace(names=SimpleNamespace(read=lambda: [], focus=focus))
        assert asyncio.run(s.in_text_field()) is want
    s.brain = SimpleNamespace(names=SimpleNamespace(read=lambda: [], focus=""))
    assert asyncio.run(s.instant(step, 0.0)) is None  # Claude does it


def test_a_reason_is_not_a_request():
    assert lines("pause the video, I need to grab a snack") == (["system media pause"], "")
    assert lines("pause the video, I need you to call Anna")[1]
    assert lines("pause the video, I want to see the other tab")[1]


def test_new_files_stay_in_their_folder(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from skyclaude import sky

    monkeypatch.setattr(sky.apps, "folder", lambda _name: str(tmp_path))
    ex = SimpleNamespace(live=True, should_stop=lambda: False, answer="")
    for line in ('system newfolder desktop "Taxes"', 'system newfile desktop "notes"'):
        asyncio.run(sky.SkyExecutor._system(ex, parse_line(line), None))
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Taxes", "notes.txt"]
    with pytest.raises(FileExistsError):
        asyncio.run(sky.SkyExecutor._system(ex, parse_line('system newfile desktop "notes"'), None))
    for bad in ("../x", "a/b", ".bashrc"):
        assert not hasattr(parse_line(f'system newfile desktop "{bad}"'), "verb")


def test_a_misheard_zoom():
    from skyclaude.instant import InstantLane

    for said in ("Zoom in", "Zumin.", "Zumen", "Zoomin"):
        steps, rest = InstantLane().split(said)
        assert [s.command.raw for s in steps] == ["press ctrl+="] and not rest, said
