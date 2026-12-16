#!/bin/sh
# Installs SkyClaude for your user: .venv in this folder, the command
# ~/.local/bin/skyclaude, speech recognition, two small models and the icon.
# Nothing is installed system-wide and no password or key is asked for.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
step() { printf '\n==> %s\n' "$1"; }
fail() { printf '\nerror: %s\n' "$1" >&2; exit 1; }
[ "$(uname -s)" = Linux ] || fail "SkyClaude needs Linux with KDE Plasma 6 (Wayland)."
command -v uv >/dev/null 2>&1 || fail "uv is missing. See https://docs.astral.sh/uv/getting-started/installation/"
command -v claude >/dev/null 2>&1 || echo "note: Claude Code is missing. Install it and log in: https://code.claude.com/docs"

step "Python packages (.venv)"
[ -x .venv/bin/python ] || uv venv --quiet --python ">=3.11" .venv
uv pip install --quiet --python .venv/bin/python -e ".[eyes]"
mkdir -p "$HOME/.local/bin"
ln -sfn "$ROOT/.venv/bin/skyclaude" "$HOME/.local/bin/skyclaude"
echo "    command: ~/.local/bin/skyclaude"

step "Speech recognition (runs on this computer, about 1.6 to 2.1 GB)"
WHISPER="$HOME/.local/share/uv/tools/whisper-ctranslate2/bin/python"
[ -x "$WHISPER" ] || uv tool install --quiet whisper-ctranslate2
"$WHISPER" -I -c 'from faster_whisper.utils import download_model as d; d("mobiuslabsgmbh/faster-whisper-large-v3-turbo")' >/dev/null 2>&1 ||
  echo "    the speech model is not complete; run this script again for the microphone"

if command -v nvidia-smi >/dev/null 2>&1; then  # it answers when the graphics card is busy or full
  "$WHISPER" -I -c 'from faster_whisper.utils import download_model as d; d("small")' >/dev/null 2>&1 || true
fi

step "Model for quick first steps (about 130 MB)"
.venv/bin/python -m skyclaude.guess || echo "    not complete (SkyClaude works without it)"

step "Icon"
.venv/bin/skyclaude app --install

step "System packages"
MISSING=""
need() { eval "$2" >/dev/null 2>&1 || MISSING="$MISSING $1"; }
need tesseract-ocr "ldconfig -p | grep -q libtesseract.so.5"
need python3-gi "/usr/bin/python3 -c 'import gi'"
need gir1.2-atspi-2.0 "/usr/bin/python3 -c 'import gi; gi.require_version(\"Atspi\", \"2.0\")'"
need python3-dbus "/usr/bin/python3 -c 'import dbus'"
need python3-pyside6.qtwidgets "/usr/bin/python3 -c 'import PySide6.QtWidgets'"
need pipewire-bin "command -v pw-record"
need gstreamer1.0-pipewire "gst-inspect-1.0 pipewiresrc || ls /usr/lib/*/gstreamer-1.0/libgstpipewire.so"
need kdialog "command -v kdialog"
if [ -n "$MISSING" ]; then echo "    still needed: sudo apt install$MISSING"; else echo "    all there"; fi
id -nG | grep -qw input || echo "    needed for the stop key (Esc twice): sudo usermod -aG input \$USER   (then log out and in)"
[ -w /dev/uinput ] || echo "    /dev/uinput is not writable, see \"Mouse and keyboard\" in the README"

step "Ready. Click the SkyClaude icon, or run: skyclaude app"
