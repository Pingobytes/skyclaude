"""`skyclaude bench`: measure SkyClaude on this computer. Nothing is estimated.

reaction   a full-screen window changes color after a random delay; a `when`
           reflex clicks it. Time from the color change to the click.
video      real frames per second while the window animates
instant    time from the finished words to the start of the app (no model)
claude     time from a request to the first command of Claude (dry run)
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import random
import re
import statistics
import sys
import time
from pathlib import Path

from .act.quartz import DryRunBackend
from .capture.ring import FrameRing
from .clock import SessionClock
from .commands import Command
from .config import load_config
from .safety import KillSwitch

HUMAN_MS = 273  # median of the human reaction-time test that Skydive is reported to beat
WINDOW = Path(__file__).with_name("bench_window.py")


class TimerBackend(DryRunBackend):
    """Does not click. Notes the time at which the click would be sent."""

    def press_now(self, button: str = "left") -> float:
        return time.monotonic()


class Window:
    async def open(self) -> "Window":
        self.proc = await asyncio.create_subprocess_exec(
            "/usr/bin/python3", "-I", str(WINDOW), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)
        await self.wait("ready", 10)
        return self

    def send(self, line: str) -> None:
        self.proc.stdin.write(f"{line}\n".encode())

    async def wait(self, key: str, timeout: float, whole: bool = False):
        async with asyncio.timeout(timeout):
            while line := await self.proc.stdout.readline():
                msg = json.loads(line)
                if key in msg:
                    return msg if whole else msg[key]
        raise RuntimeError("the test window closed")

    async def close(self) -> None:
        if self.proc.returncode is None:
            self.proc.stdin.close()
            try:
                await asyncio.wait_for(self.proc.wait(), 3)
            except TimeoutError:
                self.proc.kill()


def stats(ms: list[float]) -> dict:
    s = sorted(ms)
    return {"n": len(s), "median": round(statistics.median(s), 1), "best": round(s[0], 1),
            "p90": round(s[min(len(s) - 1, int(len(s) * 0.9))], 1), "worst": round(s[-1], 1)}


async def reaction(executor, video, ring, win: Window, n: int, clicks: bool) -> dict:
    """Runs the same `when` code as a real request."""
    f = ring.newest()
    cx, cy = f.width // 2, f.height // 2
    cmd = Command("when", {"box": (cx - 40, cy - 40, cx + 40, cy + 40), "color": None, "x": cx, "y": cy, "ms": 6000}, "when")
    seen, sent, landed, failed = [], [], [], 0
    real, notes = video.arm, {}

    def arm(*a, **k):
        notes["reflex"] = real(*a, **k)
        return notes["reflex"]

    video.arm = arm
    try:
        for _ in range(n):
            await asyncio.sleep(0.3)
            win.send(f"go {random.randint(700, 1800)}")
            job = asyncio.create_task(executor.execute(cmd, ring.newest()))
            flip = await win.wait("flip", 5)
            res = await job
            if executor.killswitch.stopped:
                raise RuntimeError("stopped with Esc")
            if res.error:
                failed += 1
                continue
            frame_t, _ = notes["reflex"].done.result()
            seen.append((frame_t - flip) * 1000)
            sent.append(seen[-1] + executor.last_reflex["reaction_ms"])
            if clicks:
                landed.append((await win.wait("press", 2) - flip) * 1000)
    finally:
        video.arm = real
    out = {"failed": failed, "change_to_frame_ms": stats(seen) if seen else None,
           "change_to_click_sent_ms": stats(sent) if sent else None}
    if landed:
        out["change_to_click_received_ms"] = stats(landed)
    return out


async def screenshots(cfg, video, win: Window, n: int, n_model: int) -> dict:
    """The usual way, for comparison: take screenshots until the change shows,
    then (second row) also ask the model what to do, as computer-use agents do."""
    from .brain import system_prompt
    from .capture.gate import encode_jpeg
    from .linux.screen import SpectacleBackend
    from .providers import get_provider
    from .providers.base import Message
    from .types import Frame

    shots, d = SpectacleBackend(), video.display
    box = None

    async def change(base) -> tuple[object, float]:
        while True:
            pic = await asyncio.to_thread(shots.grab, d, cfg.max_edge)
            if sum(abs(a - b) for a, b in zip(pic.crop(box).resize((1, 1)).getpixel((0, 0)), base)) > 60:
                return pic, time.monotonic()

    async def trial() -> tuple[object, float, float]:
        nonlocal box
        pic = await asyncio.to_thread(shots.grab, d, cfg.max_edge)
        box = (pic.width // 2 - 40, pic.height // 2 - 40, pic.width // 2 + 40, pic.height // 2 + 40)
        base = pic.crop(box).resize((1, 1)).getpixel((0, 0))
        win.send(f"go {random.randint(700, 1800)}")
        looking = asyncio.create_task(change(base))
        flip = await win.wait("flip", 5)
        pic, seen = await asyncio.wait_for(looking, 15)
        return pic, flip, seen

    plain = []
    for _ in range(n):
        _, flip, seen = await trial()
        plain.append((seen - flip) * 1000)
    out = {"screenshot_loop_ms": stats(plain)}
    if n_model:
        provider = get_provider(cfg.provider, cfg)
        system = system_prompt(getattr(provider, "coordinate_space", "pixels"))  # the normal planner prompt
        if hasattr(provider, "warm"):
            await provider.warm(system)
        asked = []
        for _ in range(n_model):
            pic, flip, _seen = await trial()
            frame = Frame(jpeg=encode_jpeg(pic, cfg.jpeg_quality), width=pic.width, height=pic.height, t=0.0, display=d)
            text, at = "", None
            async for part in provider.stream([Message("system", system), Message("user", "Task: the window changed color, so click its center now. Reply with commands only.")],
                                              images=[frame], max_tokens=100):
                text += part
                if at is None and re.search(r"click \d+[ ,]+\d+", text):
                    at = time.monotonic()  # the earliest moment a click could be sent
            if at is not None:
                asked.append((at - flip) * 1000)
            await asyncio.sleep(1.5)  # let the next warm process start, as in real use
        if asked:
            out["screenshot_and_claude_ms"] = stats(asked)
    return out


async def squares(executor, ring, win: Window, seconds: int) -> dict:
    """The click test from OpenAI's Skydive video: click a square, the next one
    appears. Its results there: 12 in 60 s (old computer use), 210, 322."""
    f = ring.newest()
    cmd = Command("chase", {"box": (0, 0, f.width, f.height), "color": (0x2F, 0x80, 0xED), "ms": seconds * 1000}, "chase")
    win.send(f"squares {seconds * 1000}")
    res = await executor.execute(cmd, f)
    if res.error:
        raise RuntimeError(res.error)
    got = await win.wait("squares", 10, whole=True)
    return {"seconds": seconds, "squares": got["squares"], "missed_clicks": got["misses"],
            "ms_per_square": round(seconds * 1000 / max(1, got["squares"]), 1)}


async def live_claude(args, cfg) -> dict:
    """Claude itself looks at the stream and clicks. The local loops `when` and
    `chase` are forbidden here, so this is the speed of the model in the loop."""
    from .sky_live import LiveSession

    session = LiveSession(cfg, live=True, quiet=not args.verbose)
    await session.start()
    win = None
    out: dict = {"model": cfg.provider}
    try:
        brain = session.brain
        brain.banned = {"when", "chase"}
        win = await Window().open()
        await asyncio.sleep(0.8)
        # 1. notice a change without being asked again
        session.plan("This is a test window. Each time the large area changes color, click its middle once, then watch again. "
                     "Do not click now.", [])
        await _until(lambda: brain.state == "watch", 20)
        times = []
        for _ in range(args.n_live):
            await asyncio.sleep(random.uniform(1.2, 2.2))
            win.send("go 0")
            flip = await win.wait("flip", 5)
            try:
                times.append((await win.wait("press", 8) - flip) * 1000)
            except TimeoutError:
                times.append(None)
        got = [t for t in times if t is not None]
        out["claude_notices_and_clicks_ms"] = stats(got) if got else None
        out["not_noticed"] = len(times) - len(got)
        session.cancel()
        await asyncio.sleep(1.5)
        # 2. the click test
        if args.live:
            win.send(f"squares {args.live * 1000}")
            await asyncio.sleep(0.2)
            n0 = len(brain.looks)
            session.plan("Click test. Click the middle of the blue square. Then a new one appears at another place: click that one, and so on "
                         "until there is no square. Each reply is exactly one click line and nothing else.", [])
            got = await win.wait("squares", args.live + 10, whole=True)
            looks = brain.looks[n0:]
            out["click_test"] = {"seconds": args.live, "squares": got["squares"], "missed_clicks": got["misses"], "looks": len(looks),
                                 "per_minute": round(got["squares"] * 60 / args.live), "look_ms": stats([x["ms"] for x in looks])}
    finally:
        if win is not None:
            await win.close()
        await session.stop()
    return out


async def popups(args, cfg) -> dict:
    """Claude hears the request once and writes a rule. Then this computer
    closes each pop-up by itself."""
    from .sky_live import LiveSession

    session = LiveSession(cfg, live=True, quiet=not args.verbose)
    win = None
    try:
        await session.start()
        win = await Window().open()
        await asyncio.sleep(0.8)
        asked = time.monotonic()
        session.plan("This window shows pop-ups from time to time. Close every pop-up with Later. Go on until I say stop.", [])
        await _until(lambda: session.eyes is not None and session.eyes.rules, 30)
        out = {"claude_writes_the_rule_s": round(time.monotonic() - asked, 1)}
        times, wrong, missed = [], 0, 0
        for _ in range(args.popups):
            await asyncio.sleep(random.uniform(1.0, 2.5))
            win.send("popup")
            try:
                got = await win.wait("popup", 8, whole=True)
            except TimeoutError:
                missed += 1
                continue
            wrong += got["button"] != "Later"
            times.append((got["pressed"] - got["popup"]) * 1000)
        return {**out, "popup_to_click_ms": stats(times) if times else None, "popups": args.popups, "missed": missed, "wrong_button": wrong,
                "extra_clicks": sum(r.count for r in session.eyes.rules.values()) - len(times),
                "skydive_ms": {"default": 271, "fastest": 178}}
    finally:
        if win is not None:
            await win.close()
        await session.stop()


async def surprises(args, cfg) -> dict:
    """Pop-ups that Claude has not seen and cannot foresee. The texts come from bench_popups.json: they were written
    before and apart from the word list in linux/eyes.py."""
    from .sky_live import LiveSession

    known = json.loads(WINDOW.with_name("bench_popups.json").read_text())
    session = LiveSession(cfg, live=True, quiet=not args.verbose)
    win = None
    try:
        await session.start()
        win = await Window().open()
        await asyncio.sleep(0.8)
        session.plan("This window shows all kinds of pop-ups from time to time. Close every one, never accept what it offers. Go on until I say stop.", [])
        await _until(lambda: session.eyes is not None and session.eyes.rules, 30)
        await asyncio.sleep(2)
        times, wrong, missed = [], [], []
        for p in random.sample(known, min(args.surprise, len(known))):
            await asyncio.sleep(random.uniform(1.0, 2.0))
            win.send("surprise " + json.dumps(p))
            try:
                got = await win.wait("popup", 9.5, whole=True)
            except TimeoutError:
                missed.append(p["buttons"])
                continue
            times.append((got["pressed"] - got["popup"]) * 1000)
            if args.verbose:
                print("pressed", got["button"], "of", p["buttons"], round(times[-1]), "ms")
            if got["button"] not in [*p["right"], "X"]:
                wrong.append([got["button"], *p["buttons"]])
        return {"popups": len(times) + len(missed), "popup_to_click_ms": stats(times) if times else None,
                "within_400_ms": sum(t <= 400 for t in times), "closed_by_claude": sum(t > 1200 for t in times), "missed": missed, "wrong_button": wrong}
    finally:
        if win is not None:
            await win.close()
        await session.stop()


async def events(args, cfg) -> dict:
    """Claude hears a request, then things appear that nobody told it about (bench_events.json, written apart from the code).
    The small local model must react, or leave it alone."""
    from .sky_live import LiveSession

    goals = json.loads(WINDOW.with_name("bench_events.json").read_text())
    session = LiveSession(cfg, live=True, quiet=not args.verbose)
    win, times, claude, missed, wrong, left, clicked = None, [], [], [], [], 0, 0
    try:
        await session.start()
        win = await Window().open()
        await asyncio.sleep(0.8)
        for g in random.Random(args.seed).sample(goals, min(args.events, len(goals))):
            session.plan(g["goal"] + " (The messages come in this test window. Nothing has come yet.)", [])
            with contextlib.suppress(TimeoutError):
                await _until(lambda: session.brain.state == "watch", 25)
            await asyncio.sleep(0.5)
            if args.verbose:
                print("LINES", g["goal"], [(n.when, n.press) for n in session.executor.reactor.lines.values()] if session.executor.reactor else None)
            for e in random.sample(g["events"], len(g["events"])):
                before = session.executor.reactor.count if session.executor.reactor else 0
                win.send("surprise " + json.dumps(e))
                button = e["answer"] not in {"nothing", "ask"}
                clicked += button
                try:
                    got = await win.wait("popup", 8 if button else 4, whole=True)
                except TimeoutError:
                    got = None
                await asyncio.sleep(0.15)  # the click comes before the report
                local = session.executor.reactor is not None and session.executor.reactor.count > before
                if got is None:
                    missed += [[e["answer"], *e["buttons"]]] if button else []
                    left += not button
                    win.send("clear")
                else:
                    ms = (got["pressed"] - got["popup"]) * 1000
                    if got["button"] in {e["answer"], *e["also_ok"]}:
                        (times if local else claude).append(ms)
                    else:
                        wrong.append({"by": "local" if local else "Claude", "button": got["button"], "right": e["answer"], "text": e["text"][:80], "goal": g["goal"]})
                await asyncio.sleep(1.2)
            session.brain.stop_job()
            await asyncio.sleep(0.5)
        return {"events": 3 * min(args.events, len(goals)), "with_a_button": clicked, "local_ms": stats(times) if times else None, "local_within_500_ms": sum(t <= 500 for t in times),
                "claude_ms": stats(claude) if claude else None, "rightly_left_alone": left, "missed": missed, "wrong": wrong}
    finally:
        if win is not None:
            await win.close()
        await session.stop()


async def fast_hand(args, cfg) -> dict:
    """The click test with one order of Claude (`keep`): Claude shows one square, or with --aim the small local model looks
    for it. `when` and `chase` are forbidden."""
    from .linux.hand import Hand
    from .sky import SkyExecutor
    from .sky_live import LiveSession

    session = LiveSession(cfg, live=True, quiet=not args.verbose)
    win = None
    try:
        await session.start()
        session.brain.banned = {"when", "chase"}
        win = await Window().open()
        await asyncio.sleep(0.8)
        out = {}
        if args.aim:
            t0 = time.monotonic()
            hand = SkyExecutor.hand = Hand()
            await asyncio.to_thread(hand.start, session.video.size)
            out, SkyExecutor.examples = {"hand_start_s": round(time.monotonic() - t0, 1)}, False
        win.send(f"squares {args.hand * 1000}")
        await asyncio.sleep(0.2)
        session.plan(f"Click test for {args.hand} seconds. Click the blue square. Then a new one appears at another place: click that one, and so on "
                     "until there is no square.", [])
        got = await win.wait("squares", args.hand + 10, whole=True)
        return {**out, "seconds": args.hand, "squares": got["squares"], "missed_clicks": got["misses"],
                "per_minute": round(got["squares"] * 60 / args.hand), "looks_of_claude": len(session.brain.looks)}
    finally:
        if win is not None:
            await win.close()
        await session.stop()


STEPS = ["Contents", "Details", "Options", "Overview", "Charts", "Summary", "Account", "Library", "Profile", "Sounds", "Themes", "Planets"]


async def chain(args, cfg) -> dict:
    """Claude gets the names of N buttons. Each page shows the next one at a
    new place between five others. Then the same request again, from memory."""
    from .sky_live import LiveSession

    cfg.learn = not args.one_by_one
    session = LiveSession(cfg, live=True, quiet=not args.verbose)
    win, out, names = None, {"buttons": args.chain}, (STEPS * 2)[:args.chain]
    try:
        await session.start()
        win = await Window().open()
        if args.one_by_one:
            session.brain.banned = {"tap", "whenever"}
        for turn in ("first_time", "again"):
            win.send("wizard " + "|".join(names))
            await asyncio.sleep(1.0)
            asked = time.monotonic()
            task = session.plan("Click the buttons " + ", ".join(names) + " in order. Each click opens a page.", [])
            times, wrong = [], 0
            while len(times) < len(names):
                got = await win.wait("step", 30, whole=True)
                if got["step"] < 0:
                    wrong += 1
                else:
                    times.append(got["at"])
            gaps = [(b - a) * 1000 for a, b in zip(times, times[1:])]
            out[turn] = {"request_to_first_click_ms": round((times[0] - asked) * 1000), "request_to_last_click_ms": round((times[-1] - asked) * 1000),
                         "click_to_click_ms": stats(gaps), "clicks_per_minute": round(60000 / (sum(gaps) / len(gaps))), "wrong_clicks": wrong}
            await asyncio.wait([task], timeout=30)
            out[turn]["confirmed_by_claude_ms"] = round((time.monotonic() - asked) * 1000)
        return out
    finally:
        if win is not None:
            await win.close()
        await session.stop()


async def _until(test, limit_s: float) -> None:
    async with asyncio.timeout(limit_s):
        while not test():
            await asyncio.sleep(0.02)


async def video_rate(video, win: Window, ms: int = 2000) -> dict:
    before, t0 = video.frames, time.monotonic()
    win.send(f"spin {ms}")
    painted = await win.wait("painted", ms / 1000 + 5)
    took = time.monotonic() - t0
    return {"fps": round((video.frames - before) / took, 1), "window_fps": round(painted / took, 1),
            "our_ms_per_frame": round(video.frame_ms, 2)}


async def run(args) -> dict:
    from .act.interrupt import UserInputMonitor
    from .linux.apps import AppIndex
    from .linux.video import LiveVideo, screen_locked
    from .providers._http import aclose_all
    from .sky import SkyExecutor

    cfg = load_config(args.config)
    if not args.no_click and screen_locked():
        raise RuntimeError("the screen is locked; unlock it and try again")
    clock, ring, kill = SessionClock(), FrameRing(cfg.ring_size), KillSwitch()
    out: dict = {"mode": "timer only, no click" if args.no_click else "real clicks"}
    video = LiveVideo(clock, ring, max_edge=cfg.max_edge, quality=cfg.jpeg_quality, data_dir=cfg.data_dir)
    win = backend = None
    monitor = UserInputMonitor(kill).start()
    try:
        t0 = time.monotonic()
        await asyncio.to_thread(video.start)
        out["video_start_s"] = round(time.monotonic() - t0, 2)
        if args.no_click:
            backend = TimerBackend()
        else:
            from .linux.uinput import UInputBackend

            if monitor.error:
                raise RuntimeError(f"{monitor.error}. The stop key would not work, so real clicks are refused.")
            backend = await asyncio.to_thread(UInputBackend)
        index = AppIndex()
        executor = SkyExecutor(backend, clock, kill, True, video, index)
        win = await Window().open()
        await asyncio.sleep(0.5)
        out["video"] = await video_rate(video, win)
        out["reaction"] = await reaction(executor, video, ring, win, args.n, not args.no_click)
        out["human_median_ms"] = HUMAN_MS
        if args.squares and not args.no_click:
            out["click_test"] = await squares(executor, ring, win, args.squares)
        if args.compare:
            out["old_way"] = await screenshots(cfg, video, win, 8, 5)
            fast = out["reaction"]["change_to_click_sent_ms"]["median"]
            out["times_faster"] = {k: round(v["median"] / fast, 1) for k, v in out["old_way"].items()}
    finally:
        if win is not None:
            await win.close()
        await aclose_all()
        monitor.stop()
        if backend is not None and hasattr(backend, "close"):
            backend.close()
        video.stop()
    return out


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="skyclaude bench", description="measure the reaction time and the video")
    p.add_argument("-n", type=int, default=20, help="number of reaction tests")
    p.add_argument("--squares", type=int, default=0, metavar="SECONDS", help="also run the click test (OpenAI used 60)")
    p.add_argument("--no-click", action="store_true", help="only note the time at which the click would be sent")
    p.add_argument("--compare", action="store_true", help="also measure the screenshot way, with and without Claude")
    p.add_argument("--json", help="also write the result to this file")
    p.add_argument("--config")
    p.add_argument("--live", type=int, default=0, metavar="SECONDS", help="only test Claude itself on the live stream: notice a change, then the click test")
    p.add_argument("--popups", type=int, default=0, metavar="N", help="only test the whenever rules: Claude hears the request once, then N pop-ups come")
    p.add_argument("--chain", type=int, default=0, metavar="N", help="only test N different buttons in a row, then the same request from memory")
    p.add_argument("--events", type=int, default=0, metavar="N", help="only test N requests with 3 unforeseen events each (at most 40; needs `skyclaude quick install`)")
    p.add_argument("--seed", type=int, default=1, help="which requests (with --events)")
    p.add_argument("--surprise", type=int, default=0, metavar="N", help="only test N pop-ups with texts that nobody foresaw (at most 60)")
    p.add_argument("--hand", type=int, default=0, metavar="SECONDS", help="only the click test with one order of Claude")
    p.add_argument("--aim", action="store_true", help="with --hand: the small local model aims (skyclaude hand install)")
    p.add_argument("--one-by-one", action="store_true", help="without chains and memory: Claude looks before each click (with --chain)")
    p.add_argument("--n-live", type=int, default=8, help="number of changes that Claude must notice")
    p.add_argument("--model", help="haiku, sonnet, opus (with --live and --popups)")
    p.add_argument("--verbose", action="store_true", help="show the commands (with --live)")
    args = p.parse_args(argv)
    try:
        if args.live or args.popups or args.chain or args.surprise or args.hand or args.events:
            cfg = load_config(args.config)
            if args.model:
                cfg.provider = f"claude-code:{args.model}"
            out = asyncio.run(events(args, cfg) if args.events else surprises(args, cfg) if args.surprise else fast_hand(args, cfg) if args.hand else chain(args, cfg) if args.chain else popups(args, cfg) if args.popups else live_claude(args, cfg))
        else:
            out = asyncio.run(run(args))
    except (RuntimeError, OSError, TimeoutError) as exc:
        print(f"error: {str(exc) or type(exc).__name__}", file=sys.stderr)
        return 2
    text = json.dumps(out, indent=2)
    if args.json:
        Path(args.json).write_text(text + "\n")
    print(text)
    return 0
