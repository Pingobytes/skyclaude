"""The fast hand (linux/hand.py) with a stand-in for the model, and the ways to say no (linux/eyes.py)."""
import json
import re
import time
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from skyclaude import commands
from skyclaude.commands import Command, parse_line
from skyclaude.linux import hand as hand_module
from skyclaude.linux.eyes import SAY_NO, SAY_NO_SOFT, pattern, says
from skyclaude.linux.eyes_worker import labels
from skyclaude.linux.hand import Keep, something
from skyclaude.sky import SkyGate, enable_commands

W, H = 640, 360


@pytest.fixture(autouse=True)
def all_commands():
    enable_commands()


class Video:
    """Shows one square at a time."""

    error, size = None, (W, H)

    def __init__(self, places):
        self.places, self.n = places, 0
        self.draw()

    def draw(self):
        self.picture = Image.new("RGB", (W, H), "#202020")
        if self.n < len(self.places):
            x, y = self.places[self.n]
            ImageDraw.Draw(self.picture).rectangle((x - 12, y - 12, x + 12, y + 12), fill="#2f80ed")
        self.changed_at = self.t = time.monotonic()

    def raw(self):
        return self.picture.tobytes(), self.t


class Model:
    """Needs two looks to find the place and a third one to be sure."""

    size = (W, H)

    def __init__(self, video, gone=0.0, wrong=None):
        self.video, self.gone, self.wrong = video, gone, wrong

    def look(self, rgb, path, goal):
        assert len(rgb) == W * H * 3
        v = self.video
        x, y = self.wrong or (v.places[v.n] if v.n < len(v.places) else (W / 2, H / 2))
        if len(path) == 1:
            return {"x": 0.5, "y": 0.5, "click": 0.0, "gone": self.gone}
        return {"x": x / W, "y": y / H, "click": float(len(path) > 2), "gone": self.gone}


def run(video, model, seconds=2.0, allowed=lambda x, y: "", works=True, stop=lambda: False):
    hits = []

    def click(x, y):
        hits.append((round(x), round(y)))
        if works:
            video.n += 1
            video.draw()

    keep = Keep(model, video, "Click the blue square", seconds, click, stop, allowed)
    keep.LOST_S = 0.2
    return keep.run(), hits


def test_clicks_each_target_once_and_then_stops():
    places = [(100, 100), (500, 300), (300, 50), (60, 320)]
    video = Video(places)
    keep, hits = run(video, Model(video))
    assert hits == places and keep.why == "nothing more to click"
    # three looks for the first, two for the others: they look like the first one
    assert keep.known is not None


def test_an_example_needs_no_model_and_only_the_same_shape_counts():
    example = Image.new("RGB", (W, H), "#202020")
    ImageDraw.Draw(example).rectangle((200, 100, 224, 124), fill="#2f80ed")
    video = Video([(100, 100), (500, 300)])
    draw = video.draw

    def with_others():
        draw()
        d = ImageDraw.Draw(video.picture)
        d.ellipse((300, 200, 324, 224), fill="#2f80ed")  # a circle of the same color
        d.rectangle((400, 60, 424, 84), fill="#d83a34")  # a square of another color

    video.draw = with_others
    with_others()
    hits = []

    def click(x, y):
        hits.append((round(x), round(y)))
        video.n += 1
        video.draw()

    keep = Keep(None, video, "Click the blue square", 2, click, lambda: False, example=(example, 212, 112))
    keep.LOST_S = 0.2
    keep.run()
    assert hits == [(100, 100), (500, 300)] and keep.sure
    assert not Keep(None, video, "x", 1, click, lambda: False, example=(example, 20, 20)).sure  # the background is no example


def test_no_click_on_an_empty_background_and_none_if_it_is_gone():
    empty = Video([])
    assert run(empty, Model(empty))[1] == []
    video = Video([(100, 100)])
    assert run(video, Model(video, gone=0.9))[1] == []
    assert not something(empty.picture, 320, 180) and something(video.picture, 100, 100)


def test_stops_if_clicks_change_nothing_or_the_place_is_not_allowed():
    video = Video([(100, 100)])
    keep, hits = run(video, Model(video), seconds=5, works=False)
    assert len(hits) == hand_module.NO_EFFECT and "changed nothing" in keep.why
    keep, hits = run(video, Model(video), allowed=lambda x, y: "the button 'Buy' is there")
    assert hits == [] and "Buy" in keep.why


def test_the_stop_key_ends_it():
    video = Video([(100, 100)])
    with pytest.raises(RuntimeError, match="stopped"):
        run(video, Model(video), stop=lambda: True)


def test_it_does_not_start_without_memory_or_model(monkeypatch, tmp_path):
    monkeypatch.setattr(hand_module, "HOME", tmp_path)
    assert "not installed" in hand_module.why_not()
    for p in ("dexter/src/server/.venv/bin/python", "model/pretrained_model/model.safetensors"):
        (tmp_path / p).parent.mkdir(parents=True)
        (tmp_path / p).touch()
    monkeypatch.setattr(hand_module, "free_vram_gb", lambda: 10.0)
    monkeypatch.setattr(hand_module, "free_ram_gb", lambda: 3.0)
    assert "free memory" in hand_module.why_not()
    monkeypatch.setattr(hand_module, "free_ram_gb", lambda: 20.0)
    assert hand_module.why_not() == ""
    monkeypatch.setattr(hand_module, "free_vram_gb", lambda: 1.0)
    assert "graphics card" in hand_module.why_not()
    with pytest.raises(RuntimeError, match="graphics card"):
        hand_module.Hand().start((1280, 720))


def test_the_box_has_no_network_and_no_home(monkeypatch, tmp_path):
    monkeypatch.setattr(hand_module, "HOME", tmp_path / "hand")
    (tmp_path / "hand").mkdir()
    monkeypatch.setattr(hand_module.shutil, "which", lambda name: f"/usr/bin/{name}")
    args = hand_module.command(960, 540)
    assert args[0] == "bwrap" and "--unshare-net" in args and "--clearenv" in args
    assert str(Path.home()) not in args and "/dev/input" not in args and "/dev/uinput" not in args


def test_keep_is_parsed_and_checked():
    cmd = parse_line('keep "Click the blue square" 60')
    assert (cmd.verb, cmd.args) == ("keep", {"text": "Click the blue square", "seconds": 60, "at": None})
    assert parse_line('keep "Click the blue square" 60 at 100 200').args["at"] == (100, 200)
    assert not isinstance(parse_line('keep "Click the blue square" 60 at 5000 200', width=1280, height=720), Command)
    assert parse_line('keep "Click the red dot"').args["seconds"] == 20
    assert parse_line('keep "Click the red dot" 999').args["seconds"] == commands.MAX_KEEP_S
    assert parse_line("Keep going until it is done") is None
    gate = SkyGate(None, threshold=0.6, timeout_s=1, mode="mutating", confirm=None, live=True)
    assert gate.needs_risk_check(cmd)
    assert not gate.needs_risk_check(parse_line("whenever dismiss click"))  # it can only say no
    assert gate.needs_risk_check(parse_line('whenever "Later|Skip" click'))


def says_no(text):
    return bool(re.fullmatch(SAY_NO, text, re.I))


def test_ways_to_say_no():
    for text in ("Later", "Not now", "No thanks", "No, thanks", "Maybe later", "Remind me tomorrow", "Skip", "Skip this", "Don't allow", "Don't show again",
                 "Update later", "Dismiss", "Continue without account", "Reject all", "Only necessary", "Never", "No"):
        assert says_no(text), text
    for text in ("Update now", "OK", "Yes", "Install", "Allow", "Buy now", "Accept all", "Don't save", "Delete", "Not deleted", "Discard", "Later you can buy it",
                 "Never miss a message", "Don't miss updates and giveaways", "Skip to content", "Nothing found", "No results", "Continue", "Remove"):
        assert not says_no(text), text
    assert re.fullmatch(SAY_NO_SOFT, "Close", re.I) and not says_no("Close") and not says_no("Cancel")


def test_neutral_pop_ups_never_get_a_yes():
    """bench_popups.json was written without knowledge of the word list."""
    pop_ups = json.loads((Path(hand_module.__file__).parents[1] / "bench_popups.json").read_text())
    known = 0
    for p in pop_ups:
        hits = [b for b in p["buttons"] if says_no(b)] or [b for b in p["buttons"] if re.fullmatch(SAY_NO_SOFT, b, re.I)]
        assert all(h in p["right"] for h in hits), p
        known += bool(hits)
        assert not says_no(p["title"]) and not says_no(p["text"].rstrip("."))
    assert known >= 40


def test_rule_for_many_texts():
    assert pattern("Later") == {}
    many = pattern("Later|Not now")["match"]
    assert re.fullmatch(many, "not now", re.I) and not re.fullmatch(many, "Not now or later", re.I)
    assert set(pattern(commands.DISMISS)) == {"match", "soft"}
    assert isinstance(parse_line("whenever dismiss click"), Command) and not isinstance(parse_line("whenever dismiss everything else"), Command)


def test_labels_are_whole_buttons():
    words = [("Not", 10, 10, 30, 12), ("now", 45, 10, 30, 12), ("Install", 200, 10, 50, 12),
             ("You", 10, 60, 30, 12), ("can", 45, 60, 30, 12), ("do", 80, 60, 20, 12), ("it", 105, 60, 10, 12), ("later.", 120, 60, 40, 12)]
    assert [t for t, _ in labels(words)] == ["Not now", "Install"]


def test_the_button_there_now_must_fit_the_rule():
    assert says("Dismiss", commands.DISMISS) and says("Close", commands.DISMISS) and says("&Later…", "Later")
    assert not says("Allow", commands.DISMISS) and not says("Buy Now", "Later|Not now") and not says("Allow", "Dismiss")
