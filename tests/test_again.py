"""The page asks again after "Save changes": when may this computer say yes by itself?"""
import io

import pytest
from PIL import Image

from skyclaude import proof
from skyclaude.linux.names import Item, Seen, Text
from skyclaude.sky_live import ASKS_CLICK, one_color
from skyclaude.types import Frame

ASK = "Turn on the weekly report for team Blue and save it."


def item(name, role="push button", y=100, x=10, state=""):
    return Item(role, name, x, y, 90, 30, state=state, window="a")


def seen(items, texts=(), dialogs=0):
    return Seen("a", 1.0, tuple(items), tuple(Text(t, 10, 300 + 20 * n, 200, 18) for n, t in enumerate(texts)), dialogs)


SAVE = item("Save changes")
PAGE = [SAVE, item("Team", "combo box", 50, state="Blue"), item("Weekly report", "check box", 70, state="on")]


def ask(question="Apply the changes to this team?", yes="Apply", no="Go back", page=PAGE, request=ASK, pressed=SAVE, more=()):
    box = [item(yes, y=400), item(no, y=400, x=200), *more]
    got = proof.asks_again(seen(page, ["Settings"]), seen([*page, *box], ["Settings", question], 1), pressed, request)
    return got and got.name


def test_a_question_without_anything_new_is_answered():
    assert ask() == "Apply"
    assert ask("Are you sure you want to save the changes?", "Save changes", "Cancel") == "Save changes"


@pytest.mark.parametrize("question", [
    "Apply to all 14 teams?", "Apply the changes? This cannot be undone.", "Unsaved changes will be lost", "Apply the changes and pay?", "Apply the changes to team Red?",
    "Save the changes for $5?", "Delete this report?", "Apply?", "Сохранить изменения для этой команды?", "Do you not want to save the changes?", "Apply the changes and share your contacts?"])
def test_anything_new_goes_to_claude(question):
    assert ask(question) is None


@pytest.mark.parametrize("yes, no", [("Delete", "Cancel"), ("Apply", "Discard"), ("Apply to all", "Cancel"), ("Apply", "Save"), ("Yes, subscribe", "No")])
def test_only_two_usual_buttons(yes, no):
    assert ask(yes=yes, no=no) is None


def test_more_than_two_buttons_go_to_claude():
    assert ask(more=[item("Help", y=400, x=300)]) is None
    assert ask(more=[item("Do not ask again", "check box", 430)]) is None


def test_the_wrong_team_is_not_confirmed():
    """It happened in a test: Claude forgot to choose the team."""
    assert ask(page=[SAVE, item("Team", "combo box", 50, state="Red"), PAGE[2]]) is None
    assert ask(page=[SAVE, item("Team", "combo box", 50), PAGE[2]]) is None  # not known
    assert ask(page=[SAVE, item("Red", "radio button", 50, state="on"), PAGE[2]]) is None
    assert ask(page=[SAVE, PAGE[2]]) is None  # "Blue" is nowhere


@pytest.mark.parametrize("request_", ["Fill in team Blue, but do not save it.", "Save team Blue only if the weekly report is on.", "Ask me before you save team Blue."])
def test_a_request_with_a_condition_goes_to_claude(request_):
    assert ask(request=request_) is None


def test_a_grave_button_goes_to_claude():
    assert ask("Are you sure?", "Yes", "No", pressed=item("Delete account")) is None


def picture(draw=None):
    img = Image.new("RGB", (200, 100), (60, 120, 200))
    if draw:
        img.paste((255, 255, 255), draw)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=85)
    return Frame(out.getvalue(), 200, 100, 0.0)


def test_a_plain_shape_has_one_color():
    assert one_color(picture(), 100, 50)
    assert not one_color(picture((95, 45, 105, 55)), 100, 50)  # a label
    assert not one_color(picture(), 5, 50)  # the edge


def test_only_a_request_for_clicks():
    assert ASKS_CLICK.match("Click the highest bar in the chart") and ASKS_CLICK.match("please click the red circle")
    assert not ASKS_CLICK.match("Buy the red one") and not ASKS_CLICK.match("Can you click it for me")


def test_a_bar_of_the_browser_above_the_page_is_no_dialog():
    pytest.importorskip("gi")
    from skyclaude.linux.names_worker import over_page

    assert over_page([(0, 56)], (56, 1080)) == 0
    assert over_page([(0, 200)], (56, 1080)) == 1 and over_page([(0, 56)], None) == 1


class Program:
    def __init__(self, now, option=("Blue", "b")):
        self.now, self.option, self.items = now, option, list(now.items)

    def look(self):
        return self.now

    def read(self):
        return self.items

    def ready_list(self, x, y, text):
        return self.option


def executor(program):
    from skyclaude.sky import SkyExecutor

    ex = SkyExecutor.__new__(SkyExecutor)
    ex.names, ex._box, ex._free = program, lambda i: i.name, lambda i: True
    return ex


def test_a_button_is_found_without_reading_the_picture():
    two = [SAVE, item("Edit", y=10), item("Edit", y=50)]
    ex = executor(Program(seen(two, ["Notifications", "Twice", "Twice"])))
    assert ex._sure("Save changes") == ["Save changes"] and ex._sure("Notifications") == ["Notifications"]
    assert ex._sure("Edit") == [] and ex._sure("Twice") == [] and ex._sure("Nowhere") == []
    ex = executor(Program(seen(two, ["Notifications"], 1)))
    assert ex._sure("Save changes") and ex._sure("Notifications") == []  # a dialog can cover a text
    ex._free = lambda i: False
    assert ex._sure("Save changes") == []


@pytest.mark.parametrize("state, done", [("Blue", True), ("Red", False)])
def test_a_list_is_chosen_with_one_letter_and_checked(monkeypatch, state, done):
    import asyncio

    from skyclaude import sky

    posted = []
    ex = executor(Program(seen([item("Team", "combo box", 50, state=state)])))
    ex.backend, ex.should_stop = type("B", (), {"post": lambda self, e: posted.append(e)})(), lambda: False
    monkeypatch.setattr(sky, "kwin", type("K", (), {"window_at": staticmethod(lambda x, y: {"pid": -5, "id": "a"})}))
    assert asyncio.run(ex._choose_by_key(20, 60, "Blue")) is done and posted
    ex.names.option = None
    assert asyncio.run(ex._choose_by_key(20, 60, "Blue")) is False  # then the list is opened as before
