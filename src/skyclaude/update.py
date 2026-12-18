"""`skyclaude update`: get the newest SkyClaude from GitHub.

    skyclaude update             update now (only if nothing was changed here by hand)
    skyclaude update --check     only say whether there is something new
    skyclaude update --auto on   the app updates by itself when it is idle (off: by hand)

SkyClaude is a git clone (see the README), so an update is a fast-forward of
that clone. Local changes and local commits are never touched: then the update
stops and says why. If the list of packages changed, they are installed again.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG = Path.home() / ".config" / "skyclaude"
AUTO = CONFIG / "auto-update"  # exists: the app updates by itself
NEEDS_INSTALL = ("pyproject.toml",)


class UpdateError(RuntimeError):
    pass


def git(*args: str, timeout: float = 60) -> str:
    try:
        out = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=timeout,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError as exc:
        raise UpdateError("Git is missing. Install it, then try again.") from exc
    except subprocess.TimeoutExpired as exc:
        raise UpdateError("GitHub did not answer in time. Check the internet connection.") from exc
    if out.returncode:
        raise UpdateError((out.stderr or out.stdout).strip().splitlines()[-1] if (out.stderr or out.stdout).strip() else f"git {args[0]} failed")
    return out.stdout.strip()


def check(fetch: bool = True) -> dict:
    """What is new on GitHub. Raises UpdateError if this is not a clone that can update."""
    if not (ROOT / ".git").exists():
        raise UpdateError(f"{ROOT} is not a git clone, so it cannot update itself.")
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    upstream = git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}") if branch != "HEAD" else ""
    if not upstream:
        raise UpdateError("This copy follows no branch on GitHub.")
    if fetch:
        git("fetch", "--quiet", upstream.split("/", 1)[0], timeout=90)
    behind, ahead = (int(n) for n in git("rev-list", "--left-right", "--count", f"{upstream}...HEAD").split())
    news = git("log", "--format=%s", f"HEAD..{upstream}").splitlines() if behind else []
    dirty = bool(git("status", "--porcelain", "--untracked-files=no"))
    return {"version": git("rev-parse", "--short", "HEAD"), "upstream": upstream, "behind": behind, "ahead": ahead,
            "dirty": dirty, "news": news[:20]}


def apply() -> dict:
    state = check()
    if not state["behind"]:
        return {**state, "updated": False}
    if state["dirty"] or state["ahead"]:
        raise UpdateError("This copy has changes of its own, so it does not update by itself. Update it by hand with git.")
    old = git("rev-parse", "HEAD")
    git("merge", "--ff-only", "--quiet", state["upstream"])
    changed = git("diff", "--name-only", old, "HEAD").splitlines()
    if any(name in NEEDS_INSTALL for name in changed):
        install()
    return {**state, "updated": True, "from": old[:7], "version": git("rev-parse", "--short", "HEAD"), "behind": 0}


def install() -> None:
    """The packages again, into the same .venv."""
    cmd = ["uv", "pip", "install", "--quiet", "--python", sys.executable, "-e", f"{ROOT}[eyes]"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=900, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        raise UpdateError(f"The new packages could not be installed: {exc}") from exc
    if out.returncode:
        raise UpdateError("The new packages could not be installed: " + (out.stderr.strip().splitlines() or ["uv failed"])[-1])


def auto(on: bool | None = None) -> bool:
    if on is not None:
        CONFIG.mkdir(parents=True, exist_ok=True)
        AUTO.touch() if on else AUTO.unlink(missing_ok=True)
    return AUTO.exists()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="skyclaude update", description="get the newest SkyClaude from GitHub")
    p.add_argument("--check", action="store_true", help="only say whether there is something new")
    p.add_argument("--auto", choices=["on", "off"], help="update by itself when idle (the app does this)")
    p.add_argument("--json", action="store_true", help="one line of JSON, for the app")
    args = p.parse_args(argv)
    if args.auto:
        auto(args.auto == "on")
        print(f"Automatic updates are {args.auto}.")
        return 0
    try:
        result = check() if args.check else apply()
        result["auto"] = auto()
    except UpdateError as exc:
        if args.json:
            print(json.dumps({"error": str(exc), "auto": auto()}))
        else:
            print(f"error: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result))
    elif result.get("updated"):
        print(f"Updated from {result['from']} to {result['version']}:")
        print("\n".join(f"  - {n}" for n in result["news"]))
        print("Quit SkyClaude and start it again to use the new version.")
    elif result["behind"]:
        print(f"{result['behind']} new change(s) on GitHub:")
        print("\n".join(f"  - {n}" for n in result["news"]))
        print("Run: skyclaude update")
    else:
        print(f"SkyClaude is up to date ({result['version']}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
