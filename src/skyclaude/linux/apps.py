"""Find and start installed apps without a model. No shell, no arguments."""
from __future__ import annotations

import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

DEFAULT_S = 120.0  # so long a default program stays known
WEAK = {"the", "a", "an", "my", "app", "application", "program", "please", "window"}
FOLDERS = {"downloads": "DOWNLOAD", "documents": "DOCUMENTS", "pictures": "PICTURES", "music": "MUSIC", "videos": "VIDEOS",
           "desktop": "DESKTOP"}


# Everyday words for "the program that I use for this": word -> type that KDE has a default program for.
DEFAULTS = {"browser": "x-scheme-handler/https", "web browser": "x-scheme-handler/https", "internet browser": "x-scheme-handler/https",
            "internet": "x-scheme-handler/https", "web": "x-scheme-handler/https", "email": "x-scheme-handler/mailto",
            "mail": "x-scheme-handler/mailto", "emails": "x-scheme-handler/mailto", "inbox": "x-scheme-handler/mailto", "files": "inode/directory",
            "file manager": "inode/directory", "file explorer": "inode/directory", "text editor": "text/plain", "notepad": "text/plain"}
NAMED = {"settings": "systemsettings.desktop", "system settings": "systemsettings.desktop"}
SITES = {"youtube": "www.youtube.com", "gmail": "mail.google.com", "google": "www.google.com", "google maps": "www.google.com/maps",
         "maps": "www.google.com/maps", "google drive": "drive.google.com", "google docs": "docs.google.com", "google calendar": "calendar.google.com",
         "reddit": "www.reddit.com", "github": "github.com", "netflix": "www.netflix.com", "facebook": "www.facebook.com", "twitter": "x.com",
         "instagram": "www.instagram.com", "wikipedia": "www.wikipedia.org", "amazon": "www.amazon.com", "chatgpt": "chatgpt.com",
         "spotify": "open.spotify.com", "whatsapp": "web.whatsapp.com", "linkedin": "www.linkedin.com", "twitch": "www.twitch.tv"}


# "Open up!" is not "Level Up Together", and "kill the music" is not a music player.
COMMON = set("up down on off in out it this that all open close start stop new old big small together music sound video movie film game games process system apps computer screen "
             "page web work time life best free good easy quick simple first last next back one two door light lights".split())


@dataclass
class App:
    name: str
    path: str
    exact: frozenset[str]  # normalized names that mean this app
    words: frozenset[str]  # words of its generic name


def words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9+#]+", text.lower()) if w not in WEAK]


def _entry(path: Path) -> App | None:
    fields: dict[str, str] = {}
    section = ""
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("["):
                section = line.strip()
            elif section == "[Desktop Entry]" and "=" in line:
                k, v = line.split("=", 1)
                fields.setdefault(k.strip(), v.strip())
    except OSError:
        return None
    if fields.get("Type", "Application") != "Application" or not fields.get("Exec") or not fields.get("Name") \
            or "true" in (fields.get("NoDisplay", "").lower(), fields.get("Hidden", "").lower()):
        return None
    binary = os.path.basename(fields["Exec"].split()[0].strip('"'))
    generic = fields.get("GenericName", "")
    exact = {" ".join(words(n)) for n in (fields["Name"], binary, generic)} - {""}
    return App(fields["Name"], str(path), frozenset(exact), frozenset(words(generic)) | frozenset(words(fields["Name"])))


class AppIndex:
    def __init__(self, dirs: list[Path] | None = None):
        if dirs is None:
            data = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
            home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
            extra = [str(Path.home() / ".local/share/flatpak/exports/share"), "/var/lib/flatpak/exports/share",
                     "/var/lib/snapd/desktop"]
            dirs = [Path(d) / "applications" for d in dict.fromkeys([home, *data.split(":"), *extra]) if d]
        seen: dict[str, App] = {}
        hidden: set[str] = set()
        for d in dirs:
            for f in sorted(d.glob("*.desktop")):
                if f.name in seen or f.name in hidden:
                    continue
                app = _entry(f)
                if app is None:
                    hidden.add(f.name)  # an earlier directory can hide an app
                else:
                    seen[f.name] = app
        self.apps = list(seen.values())
        self._defaults: dict[str, tuple[str, float]] = {}

    def find(self, text: str) -> App | None:
        """The one app `text` clearly means, else None (then the model decides)."""
        want = words(text)
        if not want:
            return None
        joined = " ".join(want)
        usual = self.usual(joined)
        if usual is not None:
            return usual
        hits = [a for a in self.apps if joined in a.exact] or \
               [a for a in self.apps if joined.replace(" ", "") in {e.replace(" ", "") for e in a.exact}] or \
               [a for a in self.apps if set(want) <= a.words and not set(want) <= COMMON]
        names = {a.name for a in hits}
        return hits[0] if len(names) == 1 else None

    def find_open(self, text: str) -> App | None:
        """The app to close: only its own name counts, not what kind of program it is."""
        app, want = self.find(text), words(text)
        return app if app is not None and (" ".join(want) in app.exact or self.usual(" ".join(want)) is app or set(want) <= set(words(app.name))) else None

    def usual(self, name: str) -> App | None:
        """"browser" is the program that opens web pages here."""
        file = NAMED.get(name)
        if file is None and name in DEFAULTS:
            kind = DEFAULTS[name]
            file, t = self._defaults.get(kind, ("", float("-inf")))
            if time.monotonic() - t > DEFAULT_S:  # xdg-mime needs 12 ms, and one sentence asks several times
                try:
                    file = subprocess.run(["xdg-mime", "query", "default", kind], capture_output=True, text=True, timeout=3, check=False).stdout.strip()
                except (OSError, subprocess.TimeoutExpired):
                    return None
                self._defaults[kind] = file, time.monotonic()
        return next((a for a in self.apps if file and Path(a.path).name == file), None)

    def is_browser(self, app: App | None) -> bool:
        return app is not None and app == self.usual("browser")


def window_of(app: App | None, text: str, windows: list[dict]) -> dict | None:
    """The topmost open window of this app or matching this window title."""
    ids = {Path(app.path).stem.lower(), *app.exact} if app else set()
    raw = text.strip().lower()
    name = " ".join(words(text))
    for w in windows:
        if raw == w["app"].lower():  # Claude sees this name in its list of windows
            return w
        own = {w["app"].lower(), w["cls"].lower(), w["app"].lower().rsplit(".", 1)[-1]}
        if own & ids or (name and name in own):
            return w
    if squeezed := re.sub(r"\W", "", raw):  # "T3 Code" is com.t3tools.T3Code
        for w in windows:
            if squeezed in {re.sub(r"\W", "", x.lower()) for x in (w["app"], w["cls"], w["app"].rsplit(".", 1)[-1])}:
                return w
    # Fall back to matching the window title (e.g. a specific browser tab like "YouTube" or "only boat show").
    if raw:
        title_hits = [w for w in windows if raw in w.get("title", "").lower()]
        if not title_hits and name:
            parts = name.split()
            title_hits = [w for w in windows if all(p in w.get("title", "").lower() for p in parts)]
        if title_hits:
            return next((w for w in title_hits if not w.get("minimized")), title_hits[0])
    return None


def video_window(titles: list[str], windows: list[dict]) -> dict | None:
    """The window that shows the video: its title has the title of the player, or names a video site."""
    for wanted in [*titles, "youtube"]:
        hits = [w for w in windows if wanted.lower() in w.get("title", "").lower()]
        if hits:
            return next((w for w in hits if not w.get("minimized")), hits[0])
    return None


def _start(*cmd: str) -> None:
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def launch(app: App) -> None:
    _start("gio", "launch", app.path)


_FOLDER_CACHE: dict[str, str] = {}


def folder(text: str) -> str | None:
    w = [x for x in words(text) if x not in {"folder", "directory"}]
    if w == ["home"]:
        return str(Path.home())
    if len(w) == 1 and w[0] in FOLDERS:
        key = FOLDERS[w[0]]
        if key not in _FOLDER_CACHE:
            _FOLDER_CACHE[key] = subprocess.run(["xdg-user-dir", key], capture_output=True, text=True, check=False).stdout.strip()
        return _FOLDER_CACHE[key] or None
    return None


def website(text: str) -> str | None:
    m = re.fullmatch(r"(?:the )?(?:website |site )?(?:https?://)?((?:[a-z0-9-]+\.)+[a-z]{2,12})/?", text.strip().lower())
    if m:
        return f"https://{m.group(1)}"
    site = SITES.get(re.sub(r"^(?:the )?|(?: (?:website|site|page))$", "", text.strip().lower()))
    return f"https://{site}" if site else None


SEARCH = {
    "google": "https://www.google.com/search?q=", "youtube": "https://www.youtube.com/results?search_query=",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search=", "github": "https://github.com/search?q=",
    "maps": "https://www.google.com/maps/search/?api=1&query=", "amazon": "https://www.amazon.com/s?k=",
    "reddit": "https://www.reddit.com/search/?q=", "images": "https://www.google.com/search?udm=2&q=",
}


def search(site: str, text: str) -> str | None:
    base = SEARCH.get(" ".join(site.lower().replace("google maps", "maps").replace("google images", "images").split()))
    return base + quote_plus(text.strip()) if base and text.strip() else None


def link(text: str) -> str | None:
    """A full web address as Claude writes it. Nothing but http(s), no login data in it."""
    s = text.strip()
    if len(s) > 600 or re.search(r"[\s\"'<>\\\x00-\x1f]", s):
        return None
    if "://" not in s:
        s = "https://" + s
    try:
        u = urlsplit(s)
        ok = u.scheme in {"http", "https"} and u.hostname and "@" not in u.netloc and (
            u.hostname == "localhost" or re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,24}|[\d.]+", u.hostname.lower()))
    except ValueError:
        return None
    return s if ok else None


def open_target(target: str) -> None:
    """A folder path or an https address made by folder() or website()."""
    _start("xdg-open", target)
