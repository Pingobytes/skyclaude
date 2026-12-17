"""The fast hand: a small vision model that says where the pointer must go. It never moves the mouse itself.

Runs in its own Python (with PyTorch), without network and without your files (hand.py puts it in a box).
The model is Dexter-1 0.8B (Steelman Labs, Apache-2.0); `skyclaude hand install` gets it.

argv: MODEL_DIR WIDTH HEIGHT. stdin, after "ready": a JSON line {"path": [[x, y], ...], "goal": "Click the blue square"},
then WIDTH*HEIGHT*3 bytes RGB. stdout, JSON lines: {"ready": 1, "vram_mb": N}, {"x", "y", "click", "gone"}; x, y from 0 to 1.
"""
import json
import os
import sys
from pathlib import Path


def main() -> None:
    folder, w, h = Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
    out = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)  # the libraries print

    import numpy as np
    import torch
    from dexter_model.episode import PixelSize, format_task_prompt
    from dexter_server.runner import ModelRunner

    runner = ModelRunner.load(folder, "cuda:0", (PixelSize(width=w, height=h),))
    n = runner.checkpoint.n_history_cursor_states
    times = [i / 30 for i in range(n)]

    def look(rgb: bytes, path: list, goal: str) -> dict:
        frame = torch.from_numpy(np.frombuffer(rgb, np.uint8).reshape(h, w, 3).transpose(2, 0, 1).copy())
        rows = [[*p, 0, 0, 0] for p in path for _ in range(3)]  # each earlier place was there for 0.1 s
        rows = ([[*path[0], 0, 0, 0]] * n + rows)[-n:]
        batch = runner.backend.prepare_batch([[frame, frame]], [[torch.tensor(r, dtype=torch.float32) for r in rows]],
                                             [format_task_prompt(goal, "pc", w, h)], obs_times_B=[times])
        actions, _, _, pointer, status = runner.backend.run_prepared(batch)
        x, y = (float(v) for v in np.asarray(pointer[0]).reshape(-1)[:2])
        return {"x": x, "y": y, "click": float(np.asarray(actions[0])[:, 2].max()), "gone": float(np.asarray(status[0]).reshape(-1)[2])}

    for _ in range(4):  # the first passes compile
        look(bytes(w * h * 3), [[0.5, 0.5]], "Click the button")
    print(json.dumps({"ready": 1, "vram_mb": torch.cuda.memory_reserved() >> 20}), file=out, flush=True)
    read = sys.stdin.buffer
    while line := read.readline():
        ask = json.loads(line)
        print(json.dumps(look(read.read(w * h * 3), ask["path"], ask["goal"])), file=out, flush=True)


if __name__ == "__main__":
    main()
