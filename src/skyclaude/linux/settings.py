"""KDE's own list of its settings pages: names, descriptions and search words.

Opening a page changes nothing, so this is a safe first step: "make the text
bigger" goes to the page Fonts. `systemsettings kcm_fonts` opens it directly.
"""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

READ = """
import glob, json, os
from PySide6.QtCore import QPluginLoader
out = []
for f in sorted(glob.glob('/usr/lib/*/qt6/plugins/plasma/kcms/systemsettings*/*.so') + glob.glob('/usr/lib/qt6/plugins/plasma/kcms/systemsettings*/*.so')):
    m = QPluginLoader(f).metaData().get('MetaData', {})
    k = m.get('KPlugin', {})
    out.append([os.path.basename(f)[:-3], k.get('Name') or '', k.get('Description') or '', m.get('X-KDE-Keywords') or ''])
print(json.dumps(out))
"""
SKIP = re.compile(r"landingpage|mobile|cellular|wacom")


@dataclass(frozen=True)
class Page:
    id: str
    name: str
    about: str
    words: tuple[str, ...]


def pages(cache: Path) -> list[Page]:
    """Read once for each version of the pages (about 1 s), then from the cache."""
    dirs = [p for p in Path("/usr/lib").glob("*/qt6/plugins/plasma/kcms/systemsettings*")] + \
           [p for p in Path("/usr/lib/qt6/plugins/plasma/kcms").glob("systemsettings*")]
    stamp = sorted(f"{p}:{p.stat().st_mtime_ns}" for p in dirs)
    try:
        kept = json.loads(cache.read_text(encoding="utf-8"))
        rows = kept["pages"] if kept["stamp"] == stamp else None
    except (OSError, ValueError, KeyError, TypeError):
        rows = None
    if rows is None:
        try:
            done = subprocess.run(["/usr/bin/python3", "-I", "-c", READ], capture_output=True, text=True, timeout=20, check=True)
            rows = json.loads(done.stdout)
        except (OSError, ValueError, subprocess.SubprocessError):
            return []
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"stamp": stamp, "pages": rows}), encoding="utf-8")
    return [Page(i, n, d, tuple(w.strip() for w in k.split(",") if w.strip())) for i, n, d, k in rows
            if n and re.fullmatch(r"kcm_[a-z0-9_]+", i) and not SKIP.search(i)]


def named(all_pages: list[Page], text: str) -> Page | None:
    """`open "settings:Night Light"`: by id, by name, or by one search word that only one page has."""
    t = text.strip().lower()
    for test in (lambda p: t == p.id, lambda p: t == p.name.lower(), lambda p: t in {w.lower() for w in p.words},
                 lambda p: len(t) > 3 and t in p.name.lower()):
        hits = [p for p in all_pages if test(p)]
        if len(hits) == 1:
            return hits[0]
    return None


def show(page: Page) -> None:
    subprocess.Popen(["systemsettings", page.id], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
