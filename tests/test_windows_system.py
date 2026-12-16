"""Sound, colors and media keys of Windows. The music program is a stand-in."""
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as N

import pytest

from skyclaude.windows import system


class Done:
    def __init__(self, value):
        self.value = value

    def get(self):
        return self.value


class Player:
    def __init__(self, ok=True, at=30, end=200):
        self.did, self.ok, self.source_app_user_model_id = [], ok, str(id(self))
        self.line = N(position=timedelta(seconds=at), end_time=timedelta(seconds=end), last_updated_time=datetime.now(timezone.utc) - timedelta(seconds=5))

    def get_timeline_properties(self):
        return self.line

    def try_get_media_properties_async(self):
        return Done(N(title="Song", artist="Band"))

    def try_change_playback_position_async(self, ticks):
        self.did.append(round(ticks / 10_000_000))
        return Done(self.ok)

    def __getattr__(self, name):
        if not name.startswith("try_"):
            raise AttributeError(name)
        return lambda: self.did.append(name.split("_")[-2]) or Done(self.ok)


@pytest.fixture
def players(monkeypatch):
    on, paused = [], []
    monkeypatch.setattr(system, "_by_state", lambda: (on, paused))
    return on, paused


def test_media(players):
    on, paused = players
    with pytest.raises(RuntimeError):
        system.media("pause")
    on.append(Player())
    paused.append(Player())
    system.media("play")  # it plays already: nothing starts on top of it
    assert not on[0].did and not paused[0].did
    system.media("pause")
    system.media("next")
    system.media("forward", 30)
    system.media("back")
    assert on[0].did == ["pause", "next", 65, 55] and not paused[0].did
    assert system.playing("now") == "Song, by Band"
    on.clear()
    system.media("play")
    assert paused[0].did == ["play"] and system.playing("now") == "Nothing plays now."


def test_a_player_that_refuses(players):
    players[0].append(Player(ok=False))
    with pytest.raises(RuntimeError):
        system.media("pause")


def test_brightness_steps():
    assert [system._wanted(v, 50) for v in ("up", "down", "0", "70")] == [65, 35, 1, 70] and system._wanted("up", 95) == 100


def test_private_window_needs_a_known_browser():
    for target in ("", r"C:\Windows\notepad.exe", r"C:\nothing\chrome.exe"):
        with pytest.raises(RuntimeError):
            system.private_window(N(name="x", target=target))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_the_same_actions_as_linux():
    from skyclaude.linux import system as linux

    names = {n for n in vars(linux) if not n.startswith("_") and callable(getattr(linux, n)) and getattr(getattr(linux, n), "__module__", "") == linux.__name__}
    assert names <= set(vars(system))
