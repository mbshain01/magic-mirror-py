#!/usr/bin/env bash
# Kiosk launcher. Started from the mirror user's .bash_profile on tty1.
# Runs labwc (a minimal Wayland compositor) which in turn runs kiosk-session.sh.
set -u

APP_DIR=/opt/magic-mirror
LOG_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/magic-mirror"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/kiosk.log"

export XDG_SESSION_TYPE=wayland
export MOZ_ENABLE_WAYLAND=1
export MIRROR_PORT="${MIRROR_PORT:-8080}"

# Restart the compositor if it ever exits; the mirror should never sit at a shell prompt.
while true; do
  echo "$(date -Is) starting labwc" >> "$LOG"
  labwc -C "$APP_DIR/kiosk/labwc" >> "$LOG" 2>&1
  echo "$(date -Is) labwc exited with $?; restarting in 3s" >> "$LOG"
  sleep 3
done
