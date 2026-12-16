"""Live screen video on Windows. Same protocol as linux/video_worker.py.

argv: monitor x, y, width, height, longest edge, name of the shared memory.
The pictures are only in memory, never in a file. A picture that did not
change is not sent, so "no picture" means "no change".
"""
import ctypes
import json
import mmap
import os
import sys
import threading
import time

import cv2
import mss
import numpy as np

SLOTS = 6
FPS = 30.0


def emit(**msg) -> None:
    try:
        os.write(1, json.dumps(msg).encode() + b"\n")
    except OSError:
        os._exit(0)


def main() -> None:
    x, y, width, height, max_edge = map(int, sys.argv[1:6])
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    ctypes.windll.winmm.timeBeginPeriod(1)
    scale = min(1.0, max_edge / max(width, height))
    w, h = round(width * scale) // 4 * 4, round(height * scale) // 2 * 2
    gw, gh, gray_at = width // 4 * 4, height, w * h * 3 * SLOTS
    memory = mmap.mmap(-1, gray_at + gw * gh * SLOTS, tagname=sys.argv[6])
    rgb = np.frombuffer(memory, np.uint8, gray_at).reshape(SLOTS, h, w, 3)
    grays = np.frombuffer(memory, np.uint8, gw * gh * SLOTS, gray_at).reshape(SLOTS, gh, gw)
    emit(stream={"x": x, "y": y, "width": width, "height": height, "w": w, "h": h, "slots": SLOTS,
                 "gray": {"offset": gray_at, "w": gw, "h": gh, "slots": SLOTS}})

    def parent() -> None:  # it holds our stdin open: when it goes away, so do we
        sys.stdin.buffer.read()
        os._exit(0)

    threading.Thread(target=parent, daemon=True).start()
    area, seq, before, failed = {"left": x, "top": y, "width": width, "height": height}, 0, None, 0
    camera = mss.MSS()
    while True:
        began = time.monotonic()
        try:
            shot = np.frombuffer(camera.grab(area).bgra, np.uint8).reshape(height, width, 4)
            failed = 0
        except Exception as exc:  # the lock screen or a UAC question: no pictures until it is gone
            failed += 1
            if failed > 1200:
                emit(error=f"no pictures of the screen: {exc}"[:200])
                return
            time.sleep(0.5)
            camera = mss.MSS()
            continue
        if before is None or not np.array_equal(shot, before):
            before, slot = shot, seq % SLOTS
            small = shot if (w, h) == (width, height) else cv2.resize(shot, (w, h), interpolation=cv2.INTER_AREA)
            cv2.cvtColor(small, cv2.COLOR_BGRA2RGB, dst=rgb[slot])
            seq += 1
            emit(f=[seq, slot, w, h, began])
            cv2.cvtColor(shot[:, :gw], cv2.COLOR_BGRA2GRAY, dst=grays[slot])
            emit(g=[seq, slot, began])
        time.sleep(max(0.001, 1 / FPS - (time.monotonic() - began)))


if __name__ == "__main__":
    main()
