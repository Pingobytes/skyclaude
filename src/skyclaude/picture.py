"""`picture`: Claude writes a drawing as SVG, and this computer pastes it into the paint program.

With the mouse, a drawing of 60 strokes took Claude more than a minute and looked like a stick figure. As SVG it has
colors, light and shadow. A browser without a window makes the picture; it cannot load anything from the network.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from io import BytesIO
from pathlib import Path

MOST = 60_000  # characters
BROWSERS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "brave-browser", "microsoft-edge", "vivaldi")
OUTSIDE = re.compile(r"<\s*(?:script|foreignObject|iframe|image|use[^>]*href\s*=\s*[\"'](?!#)|a|animate\w*|set)\b|\bon\w+\s*=|javascript:|@import|url\(\s*[\"']?(?!#)|<!(?:DOCTYPE|ENTITY)", re.I)


def browser() -> str | None:
    return next((p for b in BROWSERS if (p := shutil.which(b))), None)


def clean(svg: str) -> str:
    """Only a drawing: nothing that runs or that loads something."""
    svg = svg.strip()
    if not re.match(r"<svg\b", svg, re.I) or not svg.endswith("</svg>"):
        raise ValueError("a picture is one <svg ...> ... </svg>")
    if len(svg) > MOST:
        raise ValueError("the picture is too long")
    if bad := OUTSIDE.search(svg):
        raise ValueError(f"not allowed in a picture: {bad[0][:30]!r}")
    return svg


def size(svg: str) -> tuple[int, int]:
    head = svg[:svg.index(">") + 1]
    sides = [re.search(rf"\s{side}\s*=\s*[\"']([\d.]+)(?:px)?[\"']", head) for side in ("width", "height")]
    if all(sides):
        w, h = (float(m[1]) for m in sides)
    elif box := re.search(r"viewBox\s*=\s*[\"'][\d.-]+[ ,]+[\d.-]+[ ,]+([\d.]+)[ ,]+([\d.]+)[\"']", head):
        w, h = float(box[1]), float(box[2])
    else:
        w, h = 1200, 900
    return max(16, min(4000, round(w))), max(16, min(4000, round(h)))


def render(svg: str, timeout: float = 20.0) -> bytes:
    """PNG with a transparent background."""
    svg, program = clean(svg), browser()
    if program is None:
        raise RuntimeError("picture needs Chrome or Chromium")
    w, h = size(svg)
    with tempfile.TemporaryDirectory(prefix="skyclaude-picture-", dir=Path.home() / ".cache") as folder:
        page, out = Path(folder, "page.html"), Path(folder, "out.png")
        page.write_text("<!doctype html><meta charset=utf-8><meta http-equiv=Content-Security-Policy content=\"default-src 'none'; style-src 'unsafe-inline'\">"
                        f"<style>*{{margin:0}}html{{background:transparent}}svg{{display:block;width:{w}px;height:{h}px}}</style>{svg}")
        subprocess.run([program, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                        "--password-store=basic", "--host-resolver-rules=MAP * ~NOTFOUND", "--default-background-color=00000000", "--force-device-scale-factor=1",
                        f"--user-data-dir={folder}/profile", f"--window-size={w},{h + 150}", f"--screenshot={out}", page.as_uri()],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout, check=False)
        if not out.exists():
            raise RuntimeError("the picture could not be drawn")
        from PIL import Image

        picture = Image.open(out).convert("RGBA").crop((0, 0, w, h))
        if picture.getextrema()[3][1] == 0:
            raise ValueError("the picture is empty: is the SVG correct?")
        buf = BytesIO()
        picture.save(buf, "PNG")
        return buf.getvalue()
