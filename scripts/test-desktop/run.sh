#!/bin/bash
# Run a command on a private, invisible KWin desktop. It shares nothing with
# the real session but PipeWire. Input goes to KWin's test protocol, never to
# /dev/uinput. usage: run.sh COMMAND...   ($SKYTEST = its folder)
export SKYTEST=${SKYTEST:-$HOME/.cache/skytest}
mkdir -p "$SKYTEST"/{rt,data,conf,ff/runs}; chmod 700 "$SKYTEST/rt"; rm -f "$SKYTEST"/rt/skynest* "$SKYTEST/kwin-env.txt"
export HERE=$(cd "$(dirname "$0")" && pwd)
export PIPEWIRE_RUNTIME_DIR=/run/user/$UID XDG_RUNTIME_DIR=$SKYTEST/rt XDG_DATA_HOME=$SKYTEST/data XDG_CONFIG_HOME=$SKYTEST/conf
export XDG_CURRENT_DESKTOP=KDE KWIN_WAYLAND_NO_PERMISSION_CHECKS=1 QT_QPA_PLATFORM=wayland QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1 QT_ACCESSIBILITY=1
unset DISPLAY WAYLAND_DISPLAY
# No system bus: without this, Bluetooth, network, users and power of the real PC can be changed from here.
export DBUS_SYSTEM_BUS_ADDRESS=unix:path=$SKYTEST/no-system-bus
[ -f "$SKYTEST/cfg.toml" ] || cat > "$SKYTEST/cfg.toml" <<C
data_dir = "$SKYTEST/ff"
runs_dir = "$SKYTEST/ff/runs"
provider = "claude-code:sonnet"
decider = "structured:claude-code:haiku"
stt = "whisper:mobiuslabsgmbh/faster-whisper-large-v3-turbo"
risk_timeout_s = 8
max_turns = 12
C
# Without a color scheme, some apps write white on white and the agent cannot read them.
[ -f "$SKYTEST/conf/kdeglobals" ] && grep -q Colors "$SKYTEST/conf/kdeglobals" || cp /usr/share/color-schemes/BreezeLight.colors "$SKYTEST/conf/kdeglobals"
cp -n ~/.config/mimeapps.list "$SKYTEST/conf/" 2>/dev/null  # same default browser, empty profile
exec dbus-run-session -- bash -c '
kwin_wayland --no-lockscreen --xwayland --virtual --width 1920 --height 1080 --socket skynest "bash -c \"env > $SKYTEST/kwin-env.txt\"" >$SKYTEST/kwin.log 2>&1 & K=$!
for i in $(seq 50); do [ -S $XDG_RUNTIME_DIR/skynest ] && break; sleep .1; done
export WAYLAND_DISPLAY=skynest
for i in $(seq 50); do [ -s $SKYTEST/kwin-env.txt ] && break; sleep .1; done
export $(grep -E "^(DISPLAY|XAUTHORITY)=" $SKYTEST/kwin-env.txt)
dbus-update-activation-environment --all 2>/dev/null
L=$(ls -d /usr/libexec /usr/lib/x86_64-linux-gnu/libexec 2>/dev/null)
find $L -name "xdg-permission-store" -exec {} \; & sleep .4
find $L -name "xdg-desktop-portal-kde" -exec {} \; >/dev/null 2>&1 & sleep 1
/usr/libexec/xdg-desktop-portal >/dev/null 2>&1 & sleep 2
[ -f $SKYTEST/ff/screen-share.token ] || timeout 12 /usr/bin/python3 $HERE/press.py >$SKYTEST/press.txt 2>&1 &
"$@"; kill $K; kill $(jobs -p) 2>/dev/null; exit 0' x "$@"
