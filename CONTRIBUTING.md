# Contributing

```bash
scripts/install.sh
uv pip install --python .venv/bin/python -e ".[eyes,dev]"
.venv/bin/python -m pytest
```

On Windows: `scripts\install.ps1`, then `uv pip install --python .venv\Scripts\python.exe -e ".[eyes,dev]"` and `.venv\Scripts\python.exe -m pytest`.

`linux/` and `windows/` have modules with the same functions; `desktop.py` chooses. If you change one side, look at the other side, too. `assets/source/banner.html` makes the pictures.

1. **Tests stay offline.** No network, no real screen, no real input.
2. **Everything that moves the mouse or types** goes through the executor, the safety gate and the stop key.
3. **Test voice with real noise.** `scripts/test-desktop/noise.py FOLDER` mixes spoken WAV files into the live noise of your microphone. Clean recordings hide real problems.
4. **Test on the private desktop**, not on your own: `scripts/test-desktop/README.md`. `SKYTEST_MOUSE=1` adds a mouse that never stops moving.
5. **No telemetry, no vendor SDKs, exact versions** for new dependencies.
6. **No secrets and no personal data** in code, tests, pictures or git history.
