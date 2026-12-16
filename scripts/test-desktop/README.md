# Private test desktop

Runs SkyClaude on an invisible KWin desktop, also while the real screen is
locked. Its clicks and keys do not reach the real desktop, and it does not see
your real mouse and keyboard. It has no system bus, so it cannot change
Bluetooth, the network or the power state. But your home folder is the real
one: do not test requests that change or delete files.

    scripts/test-desktop/run.sh .venv/bin/python scripts/test-desktop/nested.py \
        --config ~/.cache/skytest/cfg.toml --text "open the calculator"
    ... nested.py bench --squares 60 --config ~/.cache/skytest/cfg.toml

It uses your Claude plan. Wait two seconds between runs.
