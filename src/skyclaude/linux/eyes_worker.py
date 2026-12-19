"""Local eyes: read the text that appears on the screen. No model, no network.

Runs in its own process, so that it never delays the video or the clicks.
stdin, JSON lines: {"stream": {path, offset, w, h, slots}}, {"g": [seq, slot, t]} per picture,
{"rules": [{"id", "text", "with", "label", "match", "soft"}]}, {"news": true} (say what is new), {"again": id}, {"forget": id}, {"find": n, "text": "..."}, {"read": 1}.
stdout: {"ready": 1}, {"hit": [id, x, y, w, h, t, tries]}, {"found": n, "boxes": [...], "t": time of the picture},
{"news": {"lines": [[text, [x, y, w, h]], ...], "labels": [...], "box": [...], "t": time of the picture}}; pixels of the full-size picture.
"""
from __future__ import annotations

import ctypes as C
import json
import mmap
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

os.environ["OMP_THREAD_LIMIT"] = "1"  # our own threads are faster than Tesseract's
import cv2  # noqa: E402
import numpy as np  # noqa: E402

READERS = min(8, max(4, (os.cpu_count() or 4) // 2))
BAND = 260  # pixel rows for one reader
SETTLE_S = 0.15  # a window that closes can flicker this long
RETRY_S = 0.6  # the text is still there this long after a hit: say it again
RETRIES = 3
QUIET_S = 0.12  # nothing moved this long: read once more, in case the first look missed it
TOGETHER_S = 0.5  # parts that appear within this time are one thing
ZOOM_AREA = 900_000  # pixels; a larger change is read only once
LOOKALIKE = str.maketrans({"|": "l", "1": "l", "i": "l", "0": "o", "’": "'", "…": " "})


def norm(word: str) -> str:
    return re.sub(r"^[^\w%+]+|[^\w%+]+$", "", word.lower()).translate(LOOKALIKE)


class WindowsReader:
    """The text recognition that comes with Windows."""

    def __init__(self) -> None:
        from winrt.windows.globalization import Language
        from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.security.cryptography import CryptographicBuffer

        self.engine = OcrEngine.try_create_from_language(Language("en-US")) or OcrEngine.try_create_from_user_profile_languages()
        if self.engine is None:
            raise RuntimeError("Windows has no text recognition for English")
        self.bitmap = lambda g: SoftwareBitmap.create_copy_with_alpha_from_buffer(
            CryptographicBuffer.create_from_byte_array(np.ascontiguousarray(g).tobytes()), BitmapPixelFormat.GRAY8, g.shape[1], g.shape[0], BitmapAlphaMode.IGNORE)

    def read(self, gray, x0: int, y0: int, zoom: int = 1) -> list[tuple]:
        if gray.shape[0] < 8 or gray.shape[1] < 8:
            return []
        edge = 0
        if min(gray.shape) * zoom < 48:  # it finds nothing in a very small picture
            edge = 24
            gray = cv2.copyMakeBorder(gray, edge, edge, edge, edge, cv2.BORDER_REPLICATE)
        if zoom > 1:
            gray = cv2.resize(gray, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC)
        out = []
        for line in self.engine.recognize_async(self.bitmap(gray)).get().lines:
            for word in line.words:
                r = word.bounding_rect
                out.append((word.text, x0 + round(r.x / zoom) - edge, y0 + round(r.y / zoom) - edge, round(r.width / zoom), round(r.height / zoom)))
        return out


class TesseractReader:
    """One Tesseract handle."""

    lib = None

    def __init__(self) -> None:
        if TesseractReader.lib is None:
            L = TesseractReader.lib = C.CDLL("libtesseract.so.5")
            L.TessBaseAPICreate.restype = C.c_void_p
            L.TessBaseAPIInit3.argtypes = [C.c_void_p, C.c_char_p, C.c_char_p]
            L.TessBaseAPISetImage.argtypes = [C.c_void_p, C.c_char_p] + [C.c_int] * 4
            L.TessBaseAPISetSourceResolution.argtypes = [C.c_void_p, C.c_int]
            L.TessBaseAPISetPageSegMode.argtypes = [C.c_void_p, C.c_int]
            L.TessBaseAPIGetTsvText.argtypes = [C.c_void_p, C.c_int]
            L.TessBaseAPIGetTsvText.restype = C.c_void_p
            L.TessDeleteText.argtypes = [C.c_void_p]
        self.api = self.lib.TessBaseAPICreate()
        if self.lib.TessBaseAPIInit3(self.api, None, b"eng"):
            raise RuntimeError("Tesseract has no English data (package tesseract-ocr-eng)")
        self.lib.TessBaseAPISetPageSegMode(self.api, 11)  # find text anywhere, in any order

    def read(self, gray, x0: int, y0: int, zoom: int = 1) -> list[tuple]:
        """[(word, x, y, w, h)] in pixels of the whole screen. zoom 2 reads
        small text better and takes two times as long."""
        if gray.shape[0] < 8 or gray.shape[1] < 8:
            return []
        if gray.mean() < 110:
            gray = 255 - gray
        if zoom > 1:
            gray = cv2.resize(gray, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC)
        arr = np.ascontiguousarray(gray)
        self.lib.TessBaseAPISetImage(self.api, arr.ctypes.data_as(C.c_char_p), arr.shape[1], arr.shape[0], 1, arr.shape[1])
        self.lib.TessBaseAPISetSourceResolution(self.api, 96)
        p = self.lib.TessBaseAPIGetTsvText(self.api, 0)
        text = C.string_at(p).decode("utf-8", "replace") if p else ""
        if p:
            self.lib.TessDeleteText(p)
        out = []
        for row in text.splitlines():
            f = row.split("\t")
            if len(f) == 12 and f[0] == "5" and float(f[10]) >= 35 and f[11].strip():
                out.append((f[11], x0 + int(f[6]) // zoom, y0 + int(f[7]) // zoom, int(f[8]) // zoom, int(f[9]) // zoom))
        return out


Reader = WindowsReader if sys.platform == "win32" else TesseractReader


class Eyes:
    def __init__(self, emit) -> None:
        self.emit = emit
        self.readers = [Reader() for _ in range(READERS)]
        self.pool = ThreadPoolExecutor(READERS)
        self.seen = None  # the picture as it was when each part was last read
        self.rules: list[dict] = []
        self.page: list | None = None  # [picture, words, words at normal size] of the whole screen, for `find`
        self.read_as: dict[tuple, str] = {}  # place -> the label that fitted a rule for many texts
        self.news = False
        self.fresh: list[tuple] = []  # [(box, words, time)]: what appeared a moment ago
        self.hits: dict[int, list] = {}  # rule -> [[box, time, tries], ...], one for each place

    def words(self, gray, box, zoom: int = 1) -> list[tuple]:
        x, y, w, h = box
        n = max(1, min(READERS, round(w * h / (BAND * 900)))) if h > BAND else 1
        step = -(-h // n)
        jobs = [self.pool.submit(self.readers[i].read, gray[y + i * step: min(y + h, y + (i + 1) * step + 24), x:x + w], x, y + i * step, zoom)
                for i in range(n)]
        out: list[tuple] = []
        for job in jobs:
            for word in job.result():  # the bands overlap: keep each word once
                if not any(abs(word[1] - o[1]) < 6 and abs(word[2] - o[2]) < 8 for o in out[-60:]):
                    out.append(word)
        return out

    @staticmethod
    def locate(words: list[tuple], text: str, label: bool, strict: bool = True) -> list[tuple]:
        """Boxes of `text`. label: only if no other word is next to it on the
        line, so that "later" in a sentence is not taken for a button. strict:
        "later" is also not the button "Later". The reader can drop the small
        words of a sentence while a window fades in."""
        want = [n for n in (norm(t) for t in text.split()) if n]
        found = []
        have = [(norm(w[0]), *w[1:5], w[0]) for w in words]
        have = [w for w in have if w[0]]
        for first in have:
            if not want or first[0] != want[0]:
                continue
            chain = [first]
            for part in want[1:]:
                last = chain[-1]
                follow = [w for w in have if w[0] == part and _same_line(last, w) and 0 <= w[1] - (last[1] + last[3]) < 1.6 * max(last[4], 10)]
                if not follow:
                    break
                chain.append(min(follow, key=lambda w: w[1]))
            if len(chain) < len(want):
                continue
            if label and strict and _in_sentence(text, chain, have):
                continue
            x, y = chain[0][1], min(w[2] for w in chain)
            x2, y2 = chain[-1][1] + chain[-1][3], max(w[2] + w[4] for w in chain)
            if label:
                gap = 1.0 * max(y2 - y, 10)
                if any(w not in chain and _same_line(chain[0], w) and w[1] + w[3] > x - gap and w[1] < x2 + gap for w in have):
                    continue
            found.append((x, y, x2 - x, y2 - y))
        return found

    def places(self, words: list[tuple], rule: dict, new: bool = False) -> list[tuple]:
        """Where the text of the rule is. match: an expression for the whole label; the best one first. soft: more
        expressions, only in a small part of the screen that is new (`new`), never in what was there before."""
        if not rule.get("match"):
            return self.locate(words, rule["text"], rule["label"])
        found = labels(words)
        at = [b for text, b in found if re.fullmatch(rule["match"], text, re.I)]
        if not at and new and rule.get("soft"):
            at = [b for text, b in found if re.fullmatch(rule["soft"], text, re.I)]
        self.read_as.update({b: text for text, b in found if b in at})
        return sorted(at, key=lambda b: -b[1])  # buttons are below the text

    def find(self, gray, text: str, strict: bool = False) -> list[tuple]:
        """Places of a label now. Only what changed since the last time is read."""
        full = (0, 0, gray.shape[1], gray.shape[0])
        if self.page is not None:
            boxes = self.changed(gray, self.page[0], limit=1000)
            if len(boxes) > 12 or sum(w * h for _x, _y, w, h in boxes) > 0.5 * gray.size:
                self.page = None
        if self.page is None:
            self.page = [gray, self.words(gray, full, 2), None]
        elif boxes:
            words = self.page[1]
            for x, y, w, h in boxes:
                x1, y1, x2, y2 = x, y, x + w, y + h
                for o in words:  # whole words and lines, not half of them
                    if _touch(o[1:], (x1 - 20, y, x2 - x1 + 40, h)):
                        x1, y1, x2, y2 = min(x1, o[1] - 8), min(y1, o[2] - 8), max(x2, o[1] + o[3] + 8), max(y2, o[2] + o[4] + 8)
                box = (max(0, x1), max(0, y1), min(full[2], x2) - max(0, x1), min(full[3], y2) - max(0, y1))
                words = [o for o in words if not _touch(o[1:], box)] + self.words(gray, box, 2)
            self.page = [gray, words, None]
        found = self.locate(self.page[1], text, True)
        if not found and text:
            if self.page[2] is None:
                self.page[2] = self.words(gray, full)  # large text is read better at normal size
            found = self.locate(self.page[2], text, True)
        if not found and text and not strict:
            found = self.locate(self.page[1], text, True, False)
        return found

    def changed(self, gray, seen=None, limit: int = 12) -> list[tuple]:
        """Parts of the screen that are different from what was read last."""
        seen = self.seen if seen is None else seen
        if seen is None:
            return [(0, 0, gray.shape[1], gray.shape[0])]
        small = cv2.resize(cv2.absdiff(gray, seen), None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
        mask = cv2.dilate((small > 5).astype(np.uint8), np.ones((7, 25), np.uint8))  # join letters to lines, lines to blocks
        n, _, stats, _ = cv2.connectedComponentsWithStats(mask)
        boxes = []
        for x, y, w, h, _area in stats[1:n].tolist():
            x1, y1 = max(0, x * 4 - 12), max(0, y * 4 - 8)
            x2, y2 = min(gray.shape[1], (x + w) * 4 + 12), min(gray.shape[0], (y + h) * 4 + 8)
            boxes.append((x1, y1, x2 - x1, y2 - y1))
        return sorted(boxes, key=lambda b: b[2] * b[3])[:limit]

    def look(self, gray, t: float) -> None:
        if not self.rules and not self.news:
            return
        boxes, first = self.changed(gray), self.seen is None
        if self.seen is None:
            self.seen = gray.copy()
        for box in boxes:
            x, y, w, h = box
            words = self.words(gray, box)
            if w * h < ZOOM_AREA and not any(self.places(words, r, True) for r in self.rules):
                words = self.words(gray, box, 2)  # nothing yet: look closer
            self.seen[y:y + h, x:x + w] = gray[y:y + h, x:x + w]
            if self.news and not first:
                now = time.monotonic()
                self.fresh = [f for f in self.fresh if now - f[2] < TOGETHER_S and not _touch(f[0], box)] + [(box, words, now)]
            for rule in self.rules:
                at = self.places(words, rule, not first and w * h < 0.5 * gray.size)
                if not at and not rule.get("match") and " " in rule["text"] and self.locate(words, rule["text"].split()[-1], False):
                    # Only the last letters of the line changed: read the whole line.
                    x1 = max(0, x - 700)
                    at = self.locate(self.words(gray, (x1, y, x + w - x1, h)), rule["text"], rule["label"])
                now, old = time.monotonic(), self.hits.setdefault(rule["id"], [])
                # It is gone: ready for the next one. But a window that closes
                # flickers: a click now would go to what is behind it.
                old[:] = [o for o in old if now - o[1] < SETTLE_S or not _touch(o[0], box) or any(_touch(o[0], a) for a in at)]
                at = [a for a in at if not any(_touch(o[0], a) for o in old)]
                if not at:
                    continue
                if rule["with"] and not self.locate(words, rule["with"], False):
                    ax, ay, aw, ah = at[0]
                    x1, y1 = max(0, ax - 500), max(0, ay - 300)
                    near = (x1, y1, min(gray.shape[1], ax + aw + 500) - x1, min(gray.shape[0], ay + ah + 300) - y1)
                    if not self.locate(self.words(gray, near), rule["with"], False):
                        continue
                self.hit(rule, at[0], t)
                for other in at[1:] if rule.get("match") else ():  # one click is enough for this pop-up
                    old.append([other, time.monotonic(), RETRIES])
        if self.news and boxes and not first and any(f[1] for f in self.fresh):
            words = [w for f in self.fresh for w in f[1]]
            x, y = min(f[0][0] for f in self.fresh if f[1]), min(f[0][1] for f in self.fresh if f[1])
            x2, y2 = max(f[0][0] + f[0][2] for f in self.fresh if f[1]), max(f[0][1] + f[0][3] for f in self.fresh if f[1])
            self.emit(news={"lines": lines(words)[:60], "labels": labels(words)[:40], "box": [x, y, x2 - x, y2 - y], "t": t})

    def recheck(self, gray, t: float) -> None:
        """The quick look reads only small parts and can miss a word. This one
        joins the new parts to whole lines."""
        for rule in self.rules:
            if not rule["label"] or rule["with"]:
                continue
            old = self.hits.get(rule["id"], [])
            found = self.find(gray, rule["text"].split("|")[0], True)
            if rule.get("match"):
                found = self.places(self.page[1], rule)
            at = [a for a in found if not any(_touch(o[0], a) for o in old)]
            if at:
                self.hit(rule, at[0], t)

    def hit(self, rule, at, t: float, tries: int = 0) -> None:
        self.hits.setdefault(rule["id"], []).append([at, time.monotonic(), tries])
        self.emit(hit=[rule["id"], *at, t, tries], text=self.read_as.get(tuple(at), ""))
        self.read_as.clear()

    def retry(self, gray, t: float) -> None:
        """The first click can come too early for a window that still opens."""
        for rule in self.rules:
            for old in list(self.hits.get(rule["id"], [])):
                if not rule["label"] or time.monotonic() - old[1] < RETRY_S or (old[2] >= RETRIES and not rule.get("match")):
                    continue
                self.hits[rule["id"]].remove(old)
                x, y, w, h = old[0]
                x1, y1 = max(0, x - 60), max(0, y - 20)
                box = (x1, y1, min(x + w + 60, gray.shape[1]) - x1, min(y + h + 20, gray.shape[0]) - y1)
                at = self.places(self.words(gray, box), rule, True) or self.places(self.words(gray, box, 2), rule, True)
                if at and old[2] >= RETRIES:  # only remember that it is still there; when it is gone, the next pop-up can use this place
                    self.hits[rule["id"]].append([old[0], time.monotonic(), old[2]])
                elif at:
                    self.hit(rule, at[0], t, old[2] + 1)


def labels(words: list[tuple]) -> list[tuple[str, tuple]]:
    """Words next to each other on one line, as whole texts with their boxes: what can be written on a button."""
    rows: list[list[tuple]] = []
    for w in sorted((w for w in words if re.search(r"\w", w[0])), key=lambda w: w[1]):
        row = next((r for r in rows if _same_line((0, *r[-1][1:]), (0, *w[1:])) and w[1] - (r[-1][1] + r[-1][3]) < 1.0 * max(r[-1][4], w[4], 10)), None)
        rows.append([w]) if row is None else row.append(w)
    out = []
    for row in rows:
        text = " ".join(w[0] for w in row).replace("’", "'").replace("‘", "'").strip(" '\"|[](){}<>©®°*•-—_=~,:;")
        # The end of a sentence is no button: "... or do it later."
        if not text or len(row) > 8 or text[-1:] in ".?" and not text.endswith("...") or (len(row) == 1 and text[0].islower()):
            continue
        x, y = row[0][1], min(w[2] for w in row)
        out.append((text.rstrip(".!… "), (x, y, row[-1][1] + row[-1][3] - x, max(w[2] + w[4] for w in row) - y)))
    return out


def lines(words: list[tuple]) -> list[tuple[str, tuple]]:
    """All text, line by line from the top."""
    rows: list[list[tuple]] = []
    for w in sorted(words, key=lambda w: w[2] + w[4] / 2):
        row = next((r for r in rows[-4:] if _same_line((0, *r[-1][1:]), (0, *w[1:]))), None)
        rows.append([w]) if row is None else row.append(w)
    out = []
    for row in rows:
        row.sort(key=lambda w: w[1])
        x, y = row[0][1], min(w[2] for w in row)
        out.append((" ".join(w[0] for w in row), (x, y, row[-1][1] + row[-1][3] - x, max(w[2] + w[4] for w in row) - y)))
    return out


def _same_line(a, b) -> bool:
    return abs((a[2] + a[4] / 2) - (b[2] + b[4] / 2)) < 0.6 * max(a[4], b[4], 8)


def _in_sentence(text: str, chain: list[tuple], have: list[tuple]) -> bool:
    """The label has a capital letter, but these words do not."""
    want, seen = text.strip()[:1], chain[0][5].lstrip("‘'\"“(")[:1]
    if not (want.isupper() and seen.islower()):
        return False
    if want not in "COPSUVWXZ":  # the small letter has another shape
        return True
    (_, x, _y, _w, h, _), last = chain[0], chain[-1]
    return last[5][-1:] in ".,;:!?" or any(
        w not in chain and _same_line(chain[0], w) and w[1] + w[3] > x - 3 * max(h, 10) and w[1] < last[1] + last[3] + 3 * max(h, 10) for w in have)


def _touch(a, b) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def main() -> None:
    lock = threading.Lock()

    def emit(**msg) -> None:
        with lock:
            os.write(1, json.dumps(msg).encode() + b"\n")

    eyes = Eyes(emit)
    wake, orders, newest, stream = threading.Event(), [], [None], {}

    def listen() -> None:
        for line in sys.stdin:
            msg = json.loads(line)
            if "g" in msg:
                newest[0] = msg["g"]  # only the newest picture matters
            else:
                orders.append(msg)
            wake.set()
        os._exit(0)

    threading.Thread(target=listen, daemon=True).start()
    emit(ready=1)
    gray, at, view, done = None, 0.0, None, 0
    moved = None  # when the picture changed last; None: already read two times
    while True:
        wake.wait(0.2 if eyes.hits or (moved and eyes.rules) else None)
        wake.clear()
        while orders and "stream" in orders[0]:
            stream = orders.pop(0)["stream"]
            size = stream["w"] * stream["h"]
            total = stream["offset"] + size * stream["slots"]
            if sys.platform == "win32":
                view = mmap.mmap(-1, total, tagname=stream["path"], access=mmap.ACCESS_READ)
            else:
                fd = os.open(stream["path"], os.O_RDONLY)
                view = mmap.mmap(fd, total, access=mmap.ACCESS_READ)
                os.close(fd)
        frame = newest[0]
        if frame is not None and view is not None and frame[0] != done:
            done, slot, at = frame
            gray = np.frombuffer(view, np.uint8, size, stream["offset"] + slot * size).reshape(stream["h"], stream["w"]).copy()
            moved = time.monotonic()
        while orders:
            msg = orders.pop(0)
            if "rules" in msg:
                keep = {r["id"] for r in msg["rules"]}
                new = keep - {r["id"] for r in eyes.rules}
                eyes.rules, eyes.hits = msg["rules"], {k: v for k, v in eyes.hits.items() if k in keep}
                if new:
                    eyes.seen = None  # it may be on the screen already
            elif "news" in msg:
                if msg["news"] and not eyes.news and not eyes.rules:
                    eyes.seen = None if gray is None else gray.copy()  # what is there now is not new
                eyes.news, eyes.fresh = msg["news"], []
            elif "forget" in msg:
                eyes.hits.pop(msg["forget"], None)
            elif "again" in msg:
                eyes.hits.pop(msg["again"], None)
                eyes.seen = None
            elif "find" in msg and gray is not None:
                emit(found=msg["find"], boxes=eyes.find(gray, msg["text"]), t=at)
        if gray is not None:
            eyes.look(gray, at)
            eyes.retry(gray, at)
            if moved and eyes.rules and time.monotonic() - moved >= QUIET_S and not wake.is_set():
                moved = None
                eyes.recheck(gray, at)


if __name__ == "__main__":
    main()
