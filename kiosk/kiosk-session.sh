#!/usr/bin/env bash
# Runs inside the labwc session: waits for the dashboard, applies the saved display rotation,
# hides the pointer, and keeps Chromium open on the dashboard.
set -u

APP_DIR=/opt/magic-mirror
DATA_DIR=/var/lib/magic-mirror
PORT="${MIRROR_PORT:-8080}"
URL="http://127.0.0.1:$PORT/"
LOG_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/magic-mirror"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/kiosk.log"

CHROMIUM="$(command -v chromium || command -v chromium-browser || true)"
[ -n "$CHROMIUM" ] || { echo "$(date -Is) chromium not found" >> "$LOG"; exit 1; }

# Wait for the dashboard service, up to two minutes.
for _ in $(seq 1 120); do
  curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1 && break
  sleep 1
done

# Apply the saved rotation so a sideways panel reads upright.
"$APP_DIR/.venv/bin/python" -m mirror --data-dir "$DATA_DIR" apply-rotation >> "$LOG" 2>&1 || true

# Blank the pointer after a second of inactivity if unclutter is present; otherwise Chromium hides it via CSS.
command -v unclutter >/dev/null 2>&1 && unclutter --timeout 1 --hide-on-touch &

# Re-apply the rotation whenever the saved setting changes, so the setup page toggle works live.
(
  last=""
  while true; do
    current="$(sed -n 's/.*"rotation": *\([0-9]*\).*/\1/p' "$DATA_DIR/settings.json" 2>/dev/null || true)"
    if [ -n "$current" ] && [ "$current" != "$last" ]; then
      "$APP_DIR/.venv/bin/python" -m mirror --data-dir "$DATA_DIR" apply-rotation >> "$LOG" 2>&1 || true
      last="$current"
    fi
    [ -z "$current" ] && last=""
    sleep 3
  done
) &

PROFILE_DIR="$LOG_DIR/chromium-profile"
mkdir -p "$PROFILE_DIR"

while true; do
  echo "$(date -Is) starting chromium" >> "$LOG"
  "$CHROMIUM" \
    --kiosk \
    --ozone-platform=wayland \
    --user-data-dir="$PROFILE_DIR" \
    --no-first-run \
    --noerrdialogs \
    --disable-infobars \
    --disable-session-crashed-bubble \
    --disable-features=TranslateUI \
    --autoplay-policy=no-user-gesture-required \
    --check-for-update-interval=31536000 \
    --password-store=basic \
    --app="$URL" >> "$LOG" 2>&1
  echo "$(date -Is) chromium exited; restarting in 3s" >> "$LOG"
  sleep 3
done
