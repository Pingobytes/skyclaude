"""The PC checks the result itself. It must never say "done" if it did not work."""
import asyncio
import re
import time

import pytest

from skyclaude import proof
from skyclaude.act.executor import ExecResult
from skyclaude.commands import Rejected, parse_line
from skyclaude.linux.names import Item, Seen, Text
from skyclaude.safety.known import DAYS, Known, fingerprint
from skyclaude.sky_live import Words

from test_sky_live import make, run_job, sky_commands  # noqa: F401

SAVE = Item("button", "Save", 0, 100, 80, 30, "a")


def text(t, y=150, x=0):
    return Text(t, x, y, 200, 20)


def seen(*things, window="a", dialogs=0, typed=(), fields=0, t=None):
    return Seen(window, time.monotonic() if t is None else t, tuple(i for i in things if isinstance(i, Item)),
                tuple(i for i in things if isinstance(i, Text)), dialogs, fields, typed)


# ---------------------------------------------------------------- what counts as a proof
def test_a_new_success_text_is_a_proof():
    for words in ("Saved.", "Request received.", "Message sent", "In cart", "Basket updated: 4 blue mugs", "Thank you"):
        assert proof.message(seen(SAVE, text("Profile")), seen(SAVE, text("Profile"), text(words, 200)), SAVE) == words


@pytest.mark.parametrize("words", [
    "Your changes could not be saved. The server did not answer.", "Not saved", "Saving", "Saved?", "Thank you! One step left", "Error: name is required",
    "Already saved", "Message not sent", "Saved as draft", "Your order will be sent when you pay", "Couldn't be updated", "Nothing was sent", "Profile",
    "Upload failed", "Please confirm", "Payment pending"])
def test_other_texts_are_no_proof(words):
    assert not proof.message(seen(SAVE), seen(SAVE, text(words)), SAVE)


def test_a_success_text_with_trouble_beside_it_is_no_proof():
    before, good = seen(SAVE), text("Saved.")
    assert not proof.message(before, seen(SAVE, good, text("Phone number is invalid", 220)), SAVE)
    assert not proof.message(before, seen(SAVE, good, dialogs=1), SAVE)  # it asks something
    assert not proof.message(before, seen(SAVE, good, window="b"), SAVE)
    assert not proof.message(before, seen(SAVE, good, *(text(f"News {i}", 300 + i) for i in range(40))), SAVE)  # another page
    assert not proof.message(seen(SAVE, good), seen(SAVE, good), SAVE)  # it stood there before


def test_a_new_button_for_the_next_step_is_no_proof():
    held = text("Thank you! Your place is held.")
    assert not proof.message(seen(SAVE), seen(SAVE, held, Item("button", "Confirm place", 0, 300, 90, 30)), SAVE)
    assert proof.message(seen(SAVE), seen(SAVE, held, Item("button", "Continue shopping", 0, 300, 90, 30)), SAVE)
    confirm = Item("button", "Confirm place", 0, 300, 90, 30)
    assert proof.message(seen(SAVE, confirm), seen(SAVE, confirm, held), SAVE)  # it stood there before


def test_the_button_itself_can_say_it():
    add = Item("button", "Add to cart", 0, 100, 80, 30)
    assert proof.message(seen(add), seen(Item("button", "In cart", 0, 100, 60, 30)), add) == "In cart"
    assert not proof.message(seen(add), seen(add, Item("button", "In cart", 0, 400, 60, 30)), add)  # that is another one


def rows(*names):
    out = []
    for n, y in names:
        out += [Text(n, 0, y, 90, 30), Item("button", "Archive", 200, y, 80, 30)]
    return out


def test_exactly_the_pressed_rows_are_gone():
    before = seen(*rows(("Rent", 0), ("Bike", 50), ("Trip", 100)))
    pressed = [i for i in before.items if i.y in (0, 50)]
    assert proof.rows_gone(before, seen(*rows(("Trip", 0))), pressed)
    assert not proof.rows_gone(before, seen(*rows(("Rent", 0))), pressed)  # the wrong one is left
    assert not proof.rows_gone(before, seen(*rows(("Rent", 0), ("Trip", 50))), pressed)  # one came back
    assert not proof.rows_gone(before, seen(), pressed)  # an empty page proves nothing
    twins = seen(*rows(("Rent", 0), ("Rent", 50), ("Trip", 100)))
    assert not proof.rows_gone(twins, seen(*rows(("Trip", 0))), pressed)


def counter(n, *more):
    return seen(Item("button", "−", 0, 0, 30, 30), Text(str(n), 40, 5, 10, 20), Item("button", "+", 60, 0, 30, 30), *more)


def test_the_number_beside_plus_and_minus():
    minus, plus = counter(1).items
    assert proof.stepped(counter(1), counter(3), plus, 2) == "1 -> 3" and proof.stepped(counter(3), counter(2), minus)
    assert not proof.stepped(counter(1), counter(2), plus, 2)  # the page lost a quick click
    assert not proof.stepped(counter(1), counter(0), plus) and not proof.stepped(counter(1), counter(2), SAVE)
    two = [Text("7", 120, 5, 10, 20)]
    assert not proof.stepped(counter(1, *two), counter(2, *two), plus)  # which number is it?


def test_a_number_that_is_not_right_stops_the_next_button():
    plus = counter(1).items[1]
    assert proof.missed(counter(1), counter(2), plus, 3) == "the number beside '+' is 2, not 4"
    assert not proof.missed(counter(1), counter(4), plus, 3) and not proof.missed(counter(1), counter(2), SAVE, 3)
    assert not proof.missed(counter(1), counter(2, Text("7", 120, 5, 10, 20)), plus, 3)  # not known


def test_a_button_worked_if_it_brought_the_next_one():
    apply = Item("button", "Apply", 0, 300, 80, 30)
    first = (SAVE, 1, seen(SAVE))
    assert proof.led_to(first, (apply, 1, seen(SAVE, apply)))
    assert not proof.led_to((SAVE, 1, seen(SAVE, apply)), (apply, 1, seen(SAVE, apply)))  # it was there before
    assert not proof.led_to(first, (apply, 1, seen(SAVE)))


def test_switches_are_a_proof_only_if_nothing_has_to_be_saved():
    on, off = Item("check box", "Alerts", 0, 0, 20, 20, "a", "on"), Item("check box", "Alerts", 0, 0, 20, 20, "a", "off")
    assert proof.switched(seen(off), seen(on), [("Alerts", "on")])
    assert not proof.switched(seen(off), seen(off), [("Alerts", "on")]) and not proof.switched(seen(off), seen(on, SAVE), [("Alerts", "on")])


# ---------------------------------------------------------------- in the running task
def test_a_short_name_of_a_check_box():
    def box(*names):
        return [Item("check box", n, 0, 30 * i, 20, 20, state="on") for i, n in enumerate(names)]

    assert proof.whole_name(box("Breakfast", "Send me the newsletter"), "Newsletter") == "Send me the newsletter"
    assert proof.whole_name(box("Newsletter", "Send me the newsletter"), "Newsletter") == "Newsletter"
    for names in (["Do not send me the newsletter"], ["Don't send the newsletter"], ["Daily newsletter", "Weekly newsletter"], ["Newsletters"], ["Unsubscribe from the newsletter"], ["Breakfast"]):
        assert proof.whole_name(box(*names), "Newsletter") == "Newsletter"  # the opposite, two, or another word


class Window:
    """names for LiveBrain: the window changes when a command runs."""

    def __init__(self, brain, state, effect):
        import threading
        self.state, self.window, self.place, self._lock = state, "a", "org.example.shop Shop", threading.Lock()
        brain.names = self
        self.look()
        run = brain.executor.execute

        async def execute(cmd, frame):
            res = await run(cmd, frame)
            if cmd.verb in {"click", "tap", "type", "set"}:
                self.state = effect(cmd, self.state) or self.state
                brain.video.changed_at = time.monotonic()
                self.look()
            return res if isinstance(res, ExecResult) else ExecResult(cmd)

        brain.executor.execute = execute

    def look(self, typed=(), far=False):
        s = self.state
        self.seen = Seen("a", time.monotonic(), s.items, s.texts, s.dialogs, s.fields, tuple(t in self.filled for t in typed), self.place)
        self.items, self.t = list(s.items), self.seen.t
        return self.seen

    filled: tuple = ()

    def read(self):
        return list(self.look().items)


def test_claude_does_not_look_again_after_a_proof():
    brain = make(['tap "Save"\nsettle\ndone "saved it"'])
    Window(brain, seen(SAVE), lambda cmd, s: seen(SAVE, text("Saved.")))
    assert asyncio.run(run_job(brain, Words("save it"))) == ("done", "saved it")
    assert len(brain.talk.asked) == 1


def test_claude_looks_again_if_it_failed():
    brain = make(['tap "Save"\nsettle\ndone "saved it"', 'done "it failed"'])
    Window(brain, seen(SAVE), lambda cmd, s: seen(SAVE, text("Not saved, try again")))
    assert asyncio.run(run_job(brain, Words("save it"))) == ("done", "it failed")


def test_claude_is_told_that_nothing_changed():
    brain = make(['tap "Save"\nsettle\ndone "saved it"', 'done "it did nothing"'])
    Window(brain, seen(SAVE), lambda cmd, s: None)
    asyncio.run(run_job(brain, Words("save it")))
    assert "no text and no button in the window changed" in brain.talk.asked[1]


def test_an_action_after_the_check_is_checked_too():
    brain = make(['click 300 190\ndone "ok"', 'click 300 190\ndone "ok"', 'done "really"'])
    assert asyncio.run(run_job(brain, Words("x"))) == ("done", "really") and len(brain.talk.asked) == 3


def test_a_form_that_is_not_filled_in_is_not_sent():
    field = Item("entry", "Name", 0, 0, 100, 30, "a")
    answers = ['click 10 10\ntype "Ada"\nclick 10 110\ndone "sent"', 'done "repaired"']
    brain = make(answers)
    Window(brain, seen(field, SAVE, fields=1), lambda cmd, s: None)  # the text went nowhere
    assert asyncio.run(run_job(brain, Words("send it")))[1] == "repaired"
    assert "click 10 110" not in brain.executor.ran and "is in no text field" in brain.talk.asked[1]
    brain = make(answers)
    Window(brain, seen(field, SAVE, fields=1), lambda cmd, s: seen(field, SAVE, text("Sent."), fields=1) if cmd.raw == "click 10 110" else None).filled = ("Ada",)
    brain.names.look()
    assert asyncio.run(run_job(brain, Words("send it")))[1] == "sent" and len(brain.talk.asked) == 1


def test_a_watch_without_any_change_looks_again():
    """A dead button: Claude waited for "Message sent" for ever."""
    brain = make(['press Return', 'watch "Message sent"', 'done "sent now"'])
    brain.DOUBT_S = (0.2,)
    assert asyncio.run(run_job(brain, Words("send it"))) == ("done", "sent now")
    assert "Nothing changed for" in brain.talk.asked[2]


# ---------------------------------------------------------------- set
def test_set_is_parsed():
    commands = [parse_line(s) for s in ('set "Weekly report" on', 'SET "Alerts" to Off')]
    assert [(c.args["text"], c.args["state"]) for c in commands] == [("Weekly report", "on"), ("Alerts", "off")]
    assert isinstance(parse_line('set "Alerts" maybe'), Rejected)


# ---------------------------------------------------------------- known safety answers
PAGE = [Item("button", "Compare", 0, 0, 9, 9), Item("button", "Close", 0, 9, 9, 9)]


def test_only_harmless_answers_are_kept(tmp_path):
    def key(name="Compare", items=PAGE, place="chrome Shop", request="compare them"):
        return fingerprint(items + ([] if any(i.name == name for i in items) else [Item("button", name, 0, 20, 9, 9)]), place, [name], "click 1", request)

    assert key()
    for name in ("Pay now", "Delete", "Send request", "OK", "Continue", "Accept", "Jetzt kaufen", "Bezahlen", "Absenden", "Löschen", "Comprar", "Supprimer", "Invia"):
        assert key(name) is None, name
    assert key(place="systemsettings Firewall") is None and key(request="don't compare them") is None
    assert len({key(), key(items=PAGE + [Item("button", "Pay", 0, 40, 9, 9)]), key(place="chrome Bike")}) == 3  # a changed page asks again
    known = Known(tmp_path / "safe.json")
    known.add(key())
    known.add(None)
    again = Known(tmp_path / "safe.json")
    assert again.has(key()) and not again.has(None) and not again.has(key(place="chrome Bike"))
    assert not re.search("compare|shop", (tmp_path / "safe.json").read_text(), re.I)
    again.days = {k: d - DAYS for k, d in again.days.items()}
    assert not again.has(key())
    (tmp_path / "safe.json").write_text("[broken")
    assert not Known(tmp_path / "safe.json").has(key())


def test_the_second_model_is_asked_once_for_a_harmless_button_and_always_for_a_grave_one():
    things = [Item("button", "Compare", 0, 0, 100, 40, "a"), Item("button", "Pay now", 0, 100, 100, 40, "a")]
    known = Known()
    for asked in (["click 20 120", "click 20 20"], ["click 20 120"]):
        brain = make(["click 20 20\nclick 20 120", 'done "ok"'])
        brain.known = known
        Window(brain, seen(*things), lambda cmd, s: None)
        asyncio.run(run_job(brain, Words("look at the offers")))
        assert sorted(brain.gate.checked) == asked


def test_the_buttons_of_a_new_dialog_are_checked_while_claude_looks():
    """The tap does not wait for the second model: it answered the same question during the look.
    This works in a task with a condition and for a grave button, too: there the answers are never kept for later."""
    ignore, update = Item("push button", "Ignore", 0, 0, 100, 40, "a"), Item("push button", "Install update", 0, 100, 100, 40, "a")
    brain = make(['tap "Ignore"', 'done "ok"'])
    brain.known, brain.judge_ahead = Known(), True
    asked = []

    async def risk(cmd, frame, context):
        asked.append((cmd.raw, time.monotonic()))
        await asyncio.sleep(0.2)
        return 0.0, 200.0, "test"

    brain.gate.risk = risk
    Window(brain, seen(ignore, update), lambda cmd, s: None)
    asyncio.run(run_job(brain, Words("if a dialog asks for an update, close it")))
    raws = [raw for raw, _ in asked]
    assert raws[:2] == ['tap "Ignore"', 'tap "Install update"']  # asked ahead, one question for each
    assert raws.count('tap "Ignore"') == raws.count('tap "Install update"')  # the tap itself asked nothing: it used the answer from before
    assert brain.executor.ran[0] == 'tap "Ignore"'


def test_a_known_button_that_comes_with_an_earlier_step():
    compare, show = Item("button", "Compare", 0, 0, 100, 40, "a"), Item("button", "Offers", 0, 100, 100, 40, "a")
    pay = Item("button", "Pay now", 0, 50, 100, 40, "a")

    def go(known, *second):
        brain = make(['tap "Compare"', 'done "ok"'])
        brain.known = known
        Window(brain, seen(*second), lambda cmd, s: None)
        asyncio.run(run_job(brain, Words("look")))
        brain = make(['tap "Offers"\ntap "Compare"', 'done "ok"'])
        brain.known = known
        done = []

        async def risk(cmd, frame, context):
            if "Compare" in cmd.raw:
                await asyncio.sleep(0.3)
            done.append(cmd.raw)
            return 0.0, 1.0, "test"

        brain.gate.risk = risk
        Window(brain, seen(show), lambda cmd, s: seen(compare) if "Offers" in cmd.raw else None)
        asyncio.run(run_job(brain, Words("look")))
        return done, brain.executor.ran[:2]

    both = ['tap "Offers"', 'tap "Compare"']
    assert go(Known(), compare) == (['tap "Offers"'], both)
    assert go(Known(), compare, pay) == (both, both)  # another page than the one that was checked


def test_the_same_request_again_is_done_again():
    """Claude did not see the first result, and said "done" without any step."""
    brain = make(['tap "Save"\ndone "saved"', 'done "already saved"', 'tap "Save"\ndone "saved again"'])
    Window(brain, seen(SAVE), lambda cmd, s: seen(SAVE, text("Saved.")))

    async def twice():
        loop = asyncio.create_task(brain.live())
        first = await asyncio.wait_for(brain.hear(Words("save it")), 5)
        brain.names.state = seen(SAVE)
        brain.names.look()
        second = await asyncio.wait_for(brain.hear(Words("save it")), 5)
        loop.cancel()
        return first, second

    assert asyncio.run(twice()) == (("done", "saved"), ("done", "saved again"))
    assert brain.executor.ran.count('tap "Save"') == 2 and "did nothing for this new request" in brain.talk.asked[2]


# ---------------------------------------------------------------- the part of a page outside the picture
HIDDEN = ((("Ada Lovelace",), ("ada@example.org",), ("Archive", 7, "button", "")), (("Delete", 8, "button", ""),), (("Alerts", 9, "check box", "off"),))


class LongPage(Window):
    pressed: list = []

    def look(self, typed=(), far=False):
        s = super().look(typed)
        self.seen = Seen(**{**{f: getattr(s, f) for f in s.__dataclass_fields__}, "hidden": HIDDEN, "far": ("Ada Lovelace", "ada@example.org")})
        return self.seen


def test_pick_is_parsed():
    assert [parse_line(s).args["n"] for s in ("pick 12", "pick [12]", "PICK #12", 'pick 12 "Archive"')] == [12] * 4
    assert not hasattr(parse_line("pick Archive"), "args") or "n" not in parse_line("pick Archive").args


def test_claude_reads_the_rest_of_the_page_and_presses_there():
    brain = make(["pick 7\npick 8\npick 99", 'done "ok"'])
    LongPage(brain, seen(SAVE), lambda cmd, s: None)
    asyncio.run(run_job(brain, Words("archive Ada")))
    sent = str(brain.talk.asked[0])
    assert "NOT in the picture" in sent and "Ada Lovelace | ada@example.org | [7] button 'Archive'" in sent and "[9] check box 'Alerts' (off)" in sent
    assert brain.picks[7][0].name == "Archive" and brain.picks[7][1] == "Ada Lovelace | ada@example.org"
    # You named "archive". "Delete" goes to the second model, and it reads the name, not only the number.
    assert not any("Archive" in c for c in brain.gate.checked) and any("pick 8 'Delete'" in c for c in brain.gate.checked)
    assert not any("99" in c for c in brain.gate.checked)  # no such number: it does nothing, so nobody is asked


def test_numbers_of_the_page_before_do_not_count():
    brain = make([])
    LongPage(brain, seen(SAVE), lambda cmd, s: None)
    assert brain._hidden() and 7 in brain.picks
    brain.names.seen = seen(SAVE)
    assert not brain._hidden() and not brain.picks


def test_a_pick_needs_the_window_and_the_name(tmp_path):
    from types import SimpleNamespace

    from test_sky import make_executor

    executor, asked = make_executor(tmp_path, None)[0], []
    executor.names = SimpleNamespace(press=lambda *a: asked.append(a) or "")
    good = parse_line("pick 7")
    good.args.update(text="Archive", window="a")
    assert not asyncio.run(executor.execute(good, None)).error and asked == [("a", 7, "Archive")]
    assert "not in the list" in asyncio.run(executor.execute(parse_line("pick 8"), None)).error and len(asked) == 1


def test_a_message_outside_the_picture_counts_only_if_both_readings_had_that_part():
    def with_far(far):
        return Seen("a", time.monotonic(), (SAVE,), (), 0, 0, (), "", far)

    assert proof.message(with_far(("Profile",)), with_far(("Profile", "Saved.")), SAVE) == "Saved."
    assert not proof.message(with_far(None), with_far(("Profile", "Saved.")), SAVE)  # it can have stood there before


def test_tap_takes_a_name_with_one_character():
    assert parse_line('tap "+" "+"').args["texts"] == ["+", "+"] and isinstance(parse_line('tap ""'), Rejected)
