"""The Windows parts. Most of them do not call the system, so they run everywhere."""

import sys

import pytest

from skyclaude.linux.monitor import Jitter
from skyclaude.windows import apps, confirm, desk, monitor, sendinput, settings

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
MENU = [("Google Chrome", "Chrome", r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        ("Calculator", "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App", ""),
        ("File Explorer", "Microsoft.Windows.Explorer", r"C:\Windows\explorer.exe"),
        ("Uninstall Tool X", "x.uninstall", r"C:\x\unins000.exe"),
        ("Tool X on the web", "https://example.com", "")]


@pytest.fixture
def index(monkeypatch):
    monkeypatch.setattr(desk, "names", {})
    return apps.AppIndex(MENU)


def test_keys_and_text():
    assert [sendinput.vk(k) for k in ("a", "7", "return", "f11", "cmd")] == [0x41, 0x37, 0x0D, 0x7A, 0x5B]
    with pytest.raises(ValueError):
        sendinput.vk("ä")
    assert sendinput.utf16("aä") == [0x61, 0xE4] and len(sendinput.utf16("😀")) == 2


@pytest.mark.parametrize("start,size", [(0, 1920), (-1920, 5760), (0, 3840)])
def test_the_pointer_lands_on_the_pixel(start, size):
    for px in (start, start + 1, start + size // 3, start + size - 1):
        assert sendinput.grid(px, start, size) * size // 65536 + start == px
    assert 0 <= sendinput.grid(start - 50, start, size) < sendinput.grid(start + size + 50, start, size) <= 65535


def key(vk, flags=0, extra=0):
    raw = monitor.RAWINPUT()
    raw.head.type, raw.data.key.vk, raw.data.key.flags, raw.data.key.extra = 1, vk, flags, extra
    return raw


def mouse(x=0, y=0, buttons=0, flags=0, extra=0):
    raw = monitor.RAWINPUT()
    m = raw.data.mouse
    raw.head.type, m.x, m.y, m.buttons, m.flags, m.extra = 0, x, y, buttons, flags, extra
    return raw


def test_only_the_input_of_the_user_counts():
    held, at, jitter = set(), [], Jitter()
    see = lambda raw, now=1.0: monitor.events(raw, jitter, now, held, at)  # noqa: E731
    assert see(key(0x1B)) == [("key_down", 0x1B)]
    assert see(key(0x1B, flags=1)) == []  # released
    assert see(key(0x41, extra=desk.TAG)) == [] and see(mouse(500, 500, extra=desk.TAG)) == []
    assert see(mouse(buttons=1)) == [("mouse_down", None)] and held == {0}
    assert see(mouse(buttons=2)) == [] and held == set()
    assert see(mouse(buttons=0x400)) == [("scroll", None)]
    assert see(mouse(1, 0), 5.0) == []  # a touch of the table
    assert see(mouse(400, 300), 5.01) == [("mouse_move", None)]


def test_apps_by_name(index, monkeypatch):
    assert [a.name for a in index.apps] == ["Google Chrome", "Calculator", "File Explorer"]
    assert index.find("chrome").path == "Chrome" and index.find("the calculator").name == "Calculator"
    assert index.find("files").name == "File Explorer"
    monkeypatch.setattr(apps, "_program_for", lambda _: r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    assert index.find("browser").name == "Google Chrome"
    assert index.find("uninstall tool x") is None


def test_window_of_an_app(index):
    calc = {"app": "Calculator", "cls": "CalculatorApp", "aumid": "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App", "path": "x"}
    chrome = {"app": "Google Chrome", "cls": "chrome", "aumid": "", "path": MENU[0][2].upper()}
    assert apps.window_of(index.find("chrome"), "chrome", [calc, chrome]) is chrome
    assert apps.window_of(index.find("calculator"), "calculator", [chrome, calc]) is calc
    assert apps.window_of(None, "gimp", [calc, chrome]) is None


def test_settings_pages(tmp_path):
    pages = settings.pages(tmp_path)
    assert len({p.id for p in pages}) == len(pages) > 50
    for said, page in (("bluetooth", "bluetooth"), ("dark mode", "personalization-colors"), ("wifi", "network-wifi"), ("sound", "sound")):
        assert settings.named(pages, said).id == page, said


def test_only_a_deliberate_yes():
    assert confirm.accepted(confirm.YES, 1.0)
    assert not confirm.accepted(confirm.YES, 0.1) and not any(confirm.accepted(n, 5) for n in (0, 2, 7, 32000))


def test_serious_commands_are_refused():
    import asyncio

    from skyclaude.commands import parse_line
    from skyclaude.safety.gate import SafetyGate

    class Never:
        name = "never"

        async def decide(self, *a, **k):
            raise AssertionError("no model must be asked")

    for text in (r"Remove-Item -Recurse -Force C:\Users", r"rd /s /q C:\Users", "format c: /q"):
        verdict = asyncio.run(SafetyGate(Never()).check(parse_line(f'type "{text}"'.replace("\\", "\\\\"))))
        assert verdict.action in {"deny", "confirm"}, text


@windows_only
def test_this_computer():
    screens = desk.list_displays()
    assert screens and screens[0].is_main and desk.desktop_bounds()[2] >= screens[0].width_pt
    assert desk.parent_of(__import__("os").getpid()) and len(desk.language()) == 2
    found = apps.AppIndex()
    assert found.find("settings") and found.find("file explorer")
    assert apps.folder("downloads") and apps.folder("system32") is None
