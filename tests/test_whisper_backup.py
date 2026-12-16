"""A full graphics card must not cost words."""
from skyclaude.audio.whisper_worker import PAUSE_S, Ears, repeats


def ears(backup=True):
    now = [0.0]
    e = Ears(lambda b: ("small" if backup else None) if b else "large", clock=lambda: now[0])
    return e, now


def test_an_error_is_answered_by_the_backup():
    e, now = ears()

    def full(model):
        if model == "large":
            raise RuntimeError("CUDA failed with error out of memory")
        return model

    assert e.text(full) == "small"
    assert e.text(lambda m: m) == "small"  # for a minute
    now[0] += PAUSE_S + 1
    assert e.text(lambda m: m) == "large"


def test_a_busy_card():
    e, now = ears()

    def slow(model):
        now[0] += 1.0 if model == "large" else 0.2
        return model

    assert [e.text(slow), e.text(slow)] == ["large", "large"]
    e._backup()  # the thread has loaded it
    assert e.text(slow) == "small"


def test_no_backup_on_this_disk():
    e, _ = ears(backup=False)
    try:
        e.text(lambda _m: 1 / 0)
    except ZeroDivisionError:
        pass
    else:
        raise AssertionError


def test_repeats():
    assert repeats("Go back. Go back.") and repeats("Next tab, next tab, next tab") and not repeats("Open the calculator") and not repeats("go back")
