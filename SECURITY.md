# Security

SkyClaude sees your screen, hears your microphone and controls your mouse and keyboard. Treat it like any tool with those powers.

## Report a problem

Open a private security advisory on this repository (Security > Report a vulnerability). Do not open a public issue.

## What the project does

- **Stop key.** Esc twice within one second stops everything and releases held keys. SkyClaude refuses to start if it cannot see the stop key.
- **Safety check.** Steps that could matter go through a second model. It asks you about payments, private data, permanent deletion, security settings and orders that only stand on the screen. Dangerous shell text (`sudo`, `rm -rf`, `curl | sh`) always asks. If the check does not answer, words such as "pay" or "delete" are enough to ask.
- **No answer means no.** A dialog that you close or ignore for a minute counts as "Don't do it".
- **No keys on disk and no telemetry.**
- **Pinned dependencies** in `pyproject.toml`.

## What you must know

- The safety check is a model. It can miss something. Text on a web page can try to trick an agent (prompt injection).
- The microphone is open by default. Other people in the room can give orders. Use `wake_word = true` or switch the microphone off.
- Pictures of your screen and your words go to the model provider that you choose.
- `~/.skyclaude/runs` contains requests, typed text and window titles. Keep it private, also in bug reports.
- Membership of the `input` group lets all your programs read the keyboard.
