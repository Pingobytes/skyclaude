![SkyClaude: say it, and Claude does it on your own desktop](assets/banner.png)

# SkyClaude

**Talk to your Linux or Windows desktop and Claude does it.** Click one icon, say "open a browser and search for the weather", and it happens. SkyClaude sees your screen as live video, uses your mouse and keyboard, and runs on your own Claude plan. No API key.

![The round button: gray is off, red listens, blue works](assets/button-states.png)

> Unofficial project. Not made by, or connected to, Anthropic or OpenAI. "Claude" is a trademark of Anthropic.
> SkyClaude controls your mouse and keyboard. Read [Safety and privacy](#safety-and-privacy) first.

## What you need

- **Windows 11**, or Linux with **KDE Plasma 6 on Wayland** (made and used every day on Kubuntu 26.04, Plasma 6.6)
- [Claude Code](https://code.claude.com/docs), logged in with your Claude plan
- [uv](https://docs.astral.sh/uv/)
- A microphone. An NVIDIA GPU makes speech recognition much faster; without one it runs on the CPU.

## Install on Windows

In PowerShell, with [Git](https://git-scm.com) installed:

```powershell
winget install astral-sh.uv
irm https://claude.ai/install.ps1 | iex     # Claude Code, if you do not have it
```

Open a new PowerShell window, so that it finds both programs. Then:

```powershell
claude auth login
git clone https://github.com/Pingobytes/skyclaude; cd skyclaude
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

It needs no administrator rights. Allow the microphone for desktop apps in Settings > Privacy & security > Microphone.

**The Windows version is new.** It was tested on one Windows 11 test machine with one screen: the installer, the button, speech from 48 recordings, apps, windows, typing, clicks, sound, play and pause, dark mode, screenshots, new folders, the stop key and the safety question. There, a stand-in gave the answers of Claude. Not tested yet: a logged-in Claude on Windows, a real microphone, the brightness, a graphics card, several screens, Windows 10. Please [report](https://github.com/Pingobytes/skyclaude/issues) what does not work.

## Install on Linux

```bash
sudo apt install tesseract-ocr python3-gi gir1.2-atspi-2.0 python3-dbus \
  python3-pyside6.qtwidgets pipewire-bin gstreamer1.0-pipewire gstreamer1.0-plugins-base kdialog
git clone https://github.com/Pingobytes/skyclaude && cd skyclaude
scripts/install.sh
```

The script tells you what is still missing. It installs only for your user.

**Mouse and keyboard.** SkyClaude writes to `/dev/uinput` and reads the stop key from `/dev/input`:

```bash
sudo usermod -aG input $USER
echo 'KERNEL=="uinput", GROUP="input", MODE="0660", OPTIONS+="static_node=uinput"' | sudo tee /etc/udev/rules.d/60-skyclaude.rules
sudo udevadm control --reload && sudo udevadm trigger /dev/uinput
```

Log out and in again. Note: every program that you start can then read the keyboard, not only SkyClaude.

## Use

1. Click the **SkyClaude** icon on the desktop or in the app menu (Start menu).
2. If KDE asks, choose the screen to share.
3. Talk. You need no name or wake word: "open up a browser", "can you make that bigger", "reply that I come at six".

The round button in the corner:

| Color | Meaning |
|---|---|
| Gray | The microphone is off |
| Red | It listens. The ring gets thicker while it hears you |
| Blue | Claude works. It still listens, and new words join the task |
| Blue with a turning ring | Claude thinks. After 3 s the button counts the seconds |
| Blue with an eye | It waits for something on the screen |
| Orange with "?" | It needs an answer from you |
| Orange with "!" | It is stuck, or Claude does not answer. A short text next to the button says why |

- **Click** it to switch the microphone on or off.
- **Drag** it to another place.
- **Right-click** it to open the window (type requests, see details), stop a task, switch the voice off or quit.
- Press **Esc twice** to stop everything at once.

### It talks back

SkyClaude says its answers, questions and results aloud. It stops as soon as you speak.

- Say **"be quiet"** to stop this answer. Say **"don't talk"** to switch the voice off, and **"talk to me again"** to switch it on. The window has a check box for it, too.
- On Linux it uses the Kokoro voice of the claude-voice service if that runs (the sound begins after about 0.1 s), else `spd-say`. On Windows it uses the voice of Windows; this is not tested yet. No text is sent anywhere for this.
- With loudspeakers, the microphone hears the voice too. SkyClaude compares the words and drops its own.

### Quick write: hold a key and talk

This works in almost any text field, also when the microphone is off.

- **Hold Right Ctrl** alone and talk. The speech recognition runs on your computer, so nothing goes to Claude, and it works while you still hold the key. When you stop talking for 0.2 s, your words wait on the clipboard, so letting go only pastes them: they are there at once. If you let go while you still talk, it takes about 0.17 s. A quiet last word that comes late is added about 0.05 s later. "Um" and "uh" are left out.
- **Hold Right Alt** alone and talk to let Claude write. If text is selected, Claude changes it as you say: "make it shorter", "friendlier", "translate to German". If nothing is selected, Claude writes new text from your words and the screen: "answer that I come on Friday". Claude begins when you stop talking, and its words are typed as they come: the first ones about 1 s after you let go. A new line in Claude's text is pasted, never pressed as Enter.

A key counts only if you press no other key while you hold it, so Right Ctrl+C still copies. A new line never presses Enter, so nothing sends a chat message too early. In a terminal, the text only goes to the clipboard. To use other keys, set `quick_write_key` and `quick_ask_key` in the config (`""` switches a key off).

### Updates

Open the window. **Check for updates** looks on GitHub and then becomes **Update now**. With **Update automatically** ticked, SkyClaude checks every 6 hours, updates when it has nothing to do, and starts again. If you changed files in your copy, it does not update and tells you why. From a terminal: `skyclaude update` (or `--check`, `--auto on`).

## What it understands

- **Simple steps at once.** "Open the calculator", "open YouTube", "search up cats on YouTube", "put it on the left half" and "scroll down" run on this computer, in milliseconds, also while Claude works on something else.
- **Everyday requests, too.** Sound, microphone, music, brightness, dark mode, screenshots, tabs, zoom, "close this window", timers and reminders, the time in a city, sums, units, spelling, new folders and text files, the name of the song that plays, web searches for prices, news and opening times, and "type ..." into a text field. On Windows, the night light, Bluetooth, do not disturb and "keep this window on top" go to Claude; a reminder there needs SkyClaude to stay open.
- **Direct control, without Claude.** For everything that has no easy name:

  | Say | What happens |
  |---|---|
  | "show numbers", then "five" | Each button gets a number; the number clicks it |
  | "show the grid", then "seven" | A 3 x 3 grid gets smaller with each number, for places without a button |
  | "click Save", "double click", "right click" | Clicks the named button, or at the pointer |
  | "keep scrolling down", "faster", "stop" | Scrolls until you say stop or touch the mouse |
  | "start dictation", "scratch that", "stop dictation" | Writes what you say; takes the last part back |
  | "again" | Repeats the last harmless step |
  | "tab three", "find invoice on this page", "next desktop" | Browser tabs, search in the page, desktops |
  | "tell me when it says complete" | Watches the screen for a word, up to 30 minutes |
  | "do not disturb", "turn off Bluetooth", "cancel the timer" | System switches (Linux) |

  These are new. They were tested on the private KDE desktop, but not yet on Windows, and the system switches not yet on a real system.
- **Voice without a wait.** The action comes about 0.15 s after your last word (recorded test voices, RTX 5070 Ti). If a game or another model fills the graphics card, a small model on the processor takes over (0.2 s). On a Windows computer without such a card it is about 0.4 s. Closing a window, locking and typing wait for a longer silence, so that a breath in the middle of a sentence cannot cause them. While the screen is locked, SkyClaude ignores all speech.
- **Short requests (Linux).** You can say less: a part of the name of a page, a chat or a tab on the screen ("paper boat racing"), "a bit more" after a scroll or a volume step, "make that sixty", or "just send it" after SkyClaude typed a text. With the optional short mind (see below), loose sentences such as "can you go to the night sky one" also run on this computer.
- **Everything else goes to Claude**, which sees the screen about every 0.7 s and clicks, types and checks the result.
- **Talk that is not for it.** Small talk is dropped on this computer. Sound that your speakers play (a video) is recognized by its loudness curve and dropped. Claude ignores the rest if it asks for nothing.
- **Noise.** A small neural network (Silero) decides what is speech, so a loud hum does not matter. A filter takes out the rumble below 90 Hz that many microphone inputs have. In a test with 120 sentences and such a rumble, it raised the number of right sentences from 96 to 103, and from 93 to 97 with a quieter voice.
- **Hard tasks.** If you are not happy with a result, or if two steps in a row bring nothing, Claude first makes a plan with other ways. After four it tells you that it is stuck and asks. It remembers your last 20 requests, so "turn it back on" works.
- **No idle waits.** Claude guesses how long a page needs ("wait 2 seconds"). SkyClaude goes on as soon as a large part of the screen has changed and is still. If you name a time ("wait ten seconds"), it waits exactly that long. On Windows it always waits to the end. Several strokes on a canvas go about three times as fast as before. In a test with ten small tasks and fixed answers in place of Claude, the steps took about 10 s (three runs: 9.3 to 10.7 s) instead of 23 s (one run).
- **Drawings.** "Draw a cat with a hat" becomes one picture that Claude writes and pastes into the paint program, not hundreds of mouse strokes. It needs Chrome or Chromium on Linux.
- **Reflexes.** "Close every pop-up" becomes a local rule that reacts in about 0.1 s. It knows the usual ways to say no ("Not now", "Skip", "Reject all"). If a small new window has no such button, it closes it with the X after 0.25 s. Before each click it asks the program which button is there now. In the last tests, 419 of 420 pop-ups with texts that Claude had not seen were closed, 412 of them within 0.4 s, and none was accepted. It leaves windows that you opened, that have a text field, or that belong to the system. Pop-ups inside a web page without a known button still need Claude (about 3 s). Closing with the X: Linux only.
- **Many fast clicks (Linux).** "Click each target as soon as it appears": Claude shows one example, then this computer finds and clicks everything with the same color and shape, about 10 times a second. For things that are not one plain color there is an optional small vision model (see below), about 5 times a second.
- **Memory.** A finished request runs from memory the next time, and Claude only checks the result. It also knows the request with other words in it: after "search for cats in Spotify" it can do "look for the Beatles in Spotify".
- **It checks its own result.** Your computer compares what the program says before and after the last step. If there is clear proof (a new "Saved.", "Add to cart" became "In cart", exactly the archived rows are gone), the task ends at once. If there is an error text, an open question or no proof, Claude looks again. Before it presses "Send", it also checks that the typed text, the switches and the options are really in the form. This works in programs that give their texts to screen readers, on Linux only; on Windows, Claude looks as before.
- **Long web pages.** Claude also gets the part of the page that is below or above the picture, as text, and can press a button there without scrolling. The page then moves to that button, so that you see it. Linux only.
- **You see what it does.** A small blue pointer glides to each click and leaves a ring. Your own mouse pointer stays where you had it, and no click waits for the picture of the pointer.
- **Your rules.** Text in `~/.config/skyclaude/skyclaude.md` goes into every request, for example "Use Thunderbird for email".

### Optional: the fast hand

```bash
skyclaude hand install    # asks first; skyclaude hand remove deletes it
```

This downloads [Dexter-1 0.8B](https://huggingface.co/SteelmanLabs/Dexter-1-0.8B) (Steelman Labs, Apache-2.0) and PyTorch, 13 GB on the disk. It needs an NVIDIA card with 4 GB free, 6 GB of free memory, `git` and `uv`. The model runs only on this computer, in its own process without network and without access to your files. It loads when a request needs it (about 15 s) and goes away after five minutes. It is good at words, numbers and single things. It is bad at two shapes that are nearly the same: of the clicks on "the yellow square" among yellow circles, a third was wrong.

### Optional: the quick mind

```bash
skyclaude quick install    # asks first; skyclaude quick remove deletes it
```

Claude needs 2 to 3 seconds for a change that no rule covers. With the quick mind, Claude thinks once, before, and writes lines such as `expect "the database is down" press "sound the alarm"`. When something new appears, a small local model recognises the situation and presses the button that means this. In a test with 40 requests and 120 events on a private desktop, it made 30 of the 66 needed clicks itself, each in 0.20 to 0.47 s (median 0.24 s), and one wrong click. Claude or its label rules took the rest, with a median of 1.8 s. The test was also used during development, so expect somewhat less.

Newer numbers (December 2026, 3 runs with 15 events each): when a dialog opens, KWin tells SkyClaude at once, and the quick mind reads the button names of the program directly, without a screen picture. Its clicks came 57 to 154 ms after the dialog appeared (median of each run 80 to 133 ms). When the quick mind is not sure, Claude looks at once: a look at an older picture stops, the safety check for the buttons runs while Claude looks, and Claude hears that its lines do not fit. Claude's clicks then came after a median of 1.0 to 1.3 s. About 0.75 s of that is the time until Claude's first word, which SkyClaude cannot change.

The model is [qev-0.8b](https://huggingface.co/Labqoat/qev-0.8b) (Labqoat, Apache-2.0), run by [llama.cpp](https://github.com/ggml-org/llama.cpp) (MIT, Vulkan): 0.9 GB on the disk, 1.3 GB on the graphics card, 4 GB of free memory to start. It runs on Linux in its own process without network and without access to your files, and goes away after ten minutes without a question. It recognises; it does not think. It cannot count, compare, judge or know facts, so these cases stay with Claude. If a window is about money, passwords, permission or deletion and Claude's line does not say so, the click waits for Claude, too.

### Optional: the short mind (Linux)

A sentence that no rule knows is often one small step: open that page, go back, a bit louder. Claude needs 1 to 2 seconds for it. If the file `Qwen3-4B-Instruct-2507-Q4_K_M.gguf` ([Qwen3-4B](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507), Apache-2.0, 2.5 GB) is in `~/.skyclaude/quick` next to the quick mind, that model chooses the step in about 30 ms. There is no installer for it yet.

It can only choose from a fixed list: a page, chat or tab that is on the screen now, an open window, scroll, back, sound and music. It cannot press buttons that save, send, pay or delete, and it cannot type. If it is not sure, or if the sentence asks for more than one step, Claude gets the sentence as before. In a spoken test on the private desktop, four page changes came 0.22 to 0.63 s after the last word, and 1.24 to 1.90 s through Claude (one run). In 45 lines of ordinary talk it did nothing wrong. The model takes 3.3 GB on the graphics card and does not start if less than 4.5 GB are free.

## Safety and privacy

**It just does it.** SkyClaude does not ask before normal steps, also not before it sends the message that you asked for. A click on something clearly harmless (a text field, a tab, "Next") runs at once, because the program itself says what it is. So does a button that you named ("... and archive it"), if it does not pay, delete, share or agree to something. A second, fast model (Haiku) looks at each other step that could matter. If it finds a button harmless, that answer counts for 30 days for the same button in the same, unchanged window. It is never kept for a button that can pay, send, delete, confirm or share. If a page only asks again what you said already ("Apply the changes?" after "Save changes"), SkyClaude presses yes. If that question has any new word or number ("to all 14 teams?", "cannot be undone"), Claude reads it first. Some steps that are no click on a button need no question either: strokes in a paint program, closing one browser tab when you asked for it, and a search in the address line if you said each of its words yourself. It asks you, in plain words, only if a step would:

- pay, buy or agree to a contract (always)
- give away passwords, keys or private data
- delete something for good that you did not name
- switch off protection, give remote access, or run an unknown program
- send something that you did not ask for, or follow an order that only stands on the screen

You can click the answer or say it: "do it", "go ahead" or "no". A plain "yes" or "yeah" is not enough, because it can be meant for somebody else. If you ask for something new, the open question counts as "no".

Commands such as `sudo`, `rm -rf` and `Remove-Item -Recurse` always ask, and only a click allows them. This check is a model and **can be wrong**. Do not leave SkyClaude alone with accounts or files that you cannot lose.

**What leaves your computer.** While Claude works on a request, pictures of the shared screen, your words, and from the active window the names of its buttons and (on Linux) the text of a web page outside the picture go to Anthropic through Claude Code. With the open microphone this includes every sentence that is not dropped here, so switch the microphone off for private talks, or use the wake word. Speech recognition runs on this computer. Sound is never sent or saved.

**What stays on your computer.** `~/.skyclaude/runs` has logs of the requests, the steps and window titles. `~/.skyclaude/learned.json` has the remembered steps (`skyclaude --forget` deletes them). `~/.skyclaude/safe.json` has fingerprints of buttons that the safety check found harmless, without names; `--forget` deletes them, too. To check that its own text arrived, SkyClaude compares it with the text fields of the window on your computer; what else stands there is not passed on, and password fields are not touched. There is no telemetry.

## Commands

On Windows, write `.venv\Scripts\skyclaude.exe` in place of `skyclaude`.

```
skyclaude app             the round button and the window (what the icon starts)
skyclaude                 type requests in the terminal
skyclaude --voice         listen, in the terminal
skyclaude --wake-word     react only to sentences that start with "Claude"
skyclaude --text "..."    one request, then exit
skyclaude --dry-run       plan only, no mouse or keyboard
skyclaude --forget        delete the remembered requests
skyclaude update          get the newest version (--check: only look)
skyclaude hand install    the optional model for fast clicks (Linux, NVIDIA)
skyclaude quick install   the optional model for fast reactions (Linux)
skyclaude doctor          check what is missing
skyclaude bench           measure the speed on this computer (Linux)
```

## Settings

Optional, in `~/.config/skyclaude/config.toml`:

```toml
provider = "claude-code:sonnet"            # or claude-code:claude-opus-5-6, claude-code:haiku
decider = "structured:claude-code:haiku"   # the safety check
stt = "whisper:mobiuslabsgmbh/faster-whisper-large-v3-turbo"
wake_word = false                          # true: only sentences that start with "Claude"
learn = true                               # remember finished requests
first_step = true                          # click a button that clearly fits before Claude looks
speak = true                               # say the answers aloud
speak_voice = "af_heart"                   # a Kokoro voice
speak_speed = 1.12
```

Opus is the fastest choice if your plan has room for it. Sonnet 5.6 thinks silently before almost every answer, and Claude Code cannot
switch that off. With 30 real requests, the first word came after 0.9 s with Opus 5.6 and after 1.6 s with Sonnet 5.6. One look with
Opus uses about twice as much of the plan.

## How it works

```mermaid
flowchart LR
    M[Microphone] --> V[Silero: is it speech?<br/>is it my own speakers?] --> W[Whisper, on this computer]
    W --> I{Simple step?}
    I -->|yes, in ms| E[Mouse, keyboard, windows]
    I -->|no| C[Claude, one open conversation]
    S[Screen as live video] --> C
    S --> R[Local rules and reflexes] --> E
    S --> Q[Quick mind: which expected situation is this?] --> E
    C -->|expect| Q
    C -->|one command per line| G[Safety check] --> E
    E --> S
```

- `src/skyclaude/sky.py`, `sky_live.py`: the session, the voice listener, the conversation with Claude
- `src/skyclaude/instant.py`, `everyday.py`, `hands.py`: what runs on this computer without Claude
- `src/skyclaude/linux/`: video, input, windows, text reader, the app
- `src/skyclaude/windows/`: the same parts for Windows (SendInput, raw input, UI Automation, Windows text recognition)
- `src/skyclaude/audio/`: speech detection and recognition
- `src/skyclaude/safety/`: the gate that each command passes, and the stop key

## Limits

- On Linux, KDE Plasma 6 on Wayland only. macOS is not supported. One screen at a time (on Windows the main one; `display` in the config chooses another).
- On Windows, SkyClaude cannot use a window that runs as administrator. Windows does not allow it.
- Claude sees single pictures, about one each 0.7 s. Only the local rules and the quick mind react faster.
- The quick local steps know English only. In tests with requests that the rules had not seen, 9 to 22 of 100 ran completely on the computer, most of them everyday controls. The rest needs Claude.
- Claude needs 0.6 s or more for its first word. No setting makes that shorter.
- Each request uses your Claude plan. An open microphone uses more of it than typed requests.
- On Linux, `type` expects a US-style keyboard layout; other characters go through the clipboard. On Windows, text for newer apps such as Notepad goes through the clipboard. In both cases the old content comes back.

## Development

```bash
uv pip install --python .venv/bin/python -e ".[eyes,dev]"
.venv/bin/python -m pytest
```

`scripts/test-desktop/` runs SkyClaude on a private, invisible KDE desktop. See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

## Credits

SkyClaude is built on [Freefall](https://github.com/walidboulanouar/freefall) (MIT) by Walid Boulanouar and contributors: the command language, the safety gate and the provider layer come from there. Some macOS code of Freefall is still in the package, but it is not supported here. The idea of live screen video comes from what OpenAI has published about Skydive; no OpenAI code is used. The way to combine accessibility positions with KWin window positions comes from [kwin-mcp](https://github.com/isac322/kwin-mcp) (MIT; own code). Four ideas come from other open projects of this kind, again with own code: to read the whole page and press its buttons directly ([opensky](https://github.com/Abhishek764/opensky), [swoop](https://github.com/kareem-g/swoop), [paraglide](https://github.com/priyanshusaini105/paraglide)), that a small local model can aim while a large one plans ([Dexter](https://github.com/Steelman-Labs/dexter), [openskydive](https://github.com/vipulgote1999/openskydive)), that a decision model can react to what was planned before (localdive, [DeskDive](https://github.com/lymvista/DeskDive)), and the pointer that glides to each click ([joyride](https://github.com/fundotinc/joyride), [localdive](https://github.com/EschatiaLabs/localdive)).

Also used: [faster-whisper](https://github.com/SYSTRAN/faster-whisper), [Silero VAD](https://github.com/snakers4/silero-vad), [Model2Vec](https://github.com/MinishLab/model2vec), [Tesseract](https://github.com/tesseract-ocr/tesseract).

## License

[MIT](LICENSE)
