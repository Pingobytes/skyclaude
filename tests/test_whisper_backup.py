"""A full graphics card must not cost words."""
from skyclaude.audio.whisper_worker import PAUSE_S, Ears, fitting, repeats, strange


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


def test_the_window_fits_the_sentence():
    assert [fitting(int(s * 16000), True) for s in (0.5, 2.2, 5, 11.9, 12.1)] == [6, 6, 8, 15, 30]
    assert [fitting(int(s * 16000), False) for s in (0.5, 11.9, 12.1)] == [15, 15, 30]


def test_a_full_card_at_the_start_gets_a_new_try():
    now, free = [0.0], [False]
    e = Ears(lambda b: "small" if b else "large" if free[0] else None, clock=lambda: now[0])
    assert e.text(lambda m: m) == "small"
    free[0] = True
    now[0] += PAUSE_S + 1
    assert e.text(lambda m: m) == "small"  # it loads the large one in the meantime
    for _ in range(100):
        if e.main:
            break
        __import__("time").sleep(0.01)
    now[0] += PAUSE_S + 1
    assert e.text(lambda m: m) == "large"


def test_strange_signs():
    assert strange("租民", "en") and not strange("租民", "zh") and not strange("Zoom in, schön", "de") and not strange("租民", None)
