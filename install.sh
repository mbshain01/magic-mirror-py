#!/usr/bin/env bash
# Install the Magic Mirror phase 1 dashboard on a fresh Raspberry Pi OS Lite (64-bit) image.
#
#   curl -fsSL <raw install.sh URL> | bash        (after cloning, simply: sudo ./install.sh)
#
# What it does:
#   - installs Chromium, a minimal Wayland kiosk compositor (labwc), wlr-randr, Python, and fonts
#   - creates a "mirror" system user and copies this checkout to /opt/magic-mirror
#   - builds a virtualenv with the pinned, hash-checked dependencies
#   - installs and enables magic-mirror.service (the dashboard) so it starts on every boot
#   - turns on console autologin for the mirror user on tty1 and starts the kiosk from .bash_profile
#   - caps the systemd journal and runs apt clean
#
# Re-running the script upgrades the code and keeps existing settings.

set -euo pipefail

APP_DIR=/opt/magic-mirror
DATA_DIR=/var/lib/magic-mirror
MIRROR_USER=mirror
PORT="${MIRROR_PORT:-8080}"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

log() { printf '\n==> %s\n' "$*"; }
die() { printf 'install.sh: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "run as root: sudo ./install.sh"

if ! grep -qi 'raspberry pi' /proc/device-tree/model 2>/dev/null && [ "${MIRROR_ALLOW_NON_PI:-0}" != "1" ]; then
  die "this does not look like a Raspberry Pi. Set MIRROR_ALLOW_NON_PI=1 to install anyway (untested)."
fi

ARCH="$(dpkg --print-architecture 2>/dev/null || uname -m)"
case "$ARCH" in
  arm64|aarch64) ;;
  *) die "expected a 64-bit (arm64) Raspberry Pi OS; found '$ARCH'." ;;
esac

. /etc/os-release || true
log "Installing on ${PRETTY_NAME:-unknown OS} ($ARCH)"
if [ "${VERSION_CODENAME:-}" != "trixie" ]; then
  printf 'warning: this script targets Raspberry Pi OS Lite "trixie"; found "%s". Continuing.\n' "${VERSION_CODENAME:-unknown}"
fi

log "Installing packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
# Chromium's package name differs between releases; pick whichever exists.
CHROMIUM_PKG=chromium
if ! apt-cache show chromium >/dev/null 2>&1; then CHROMIUM_PKG=chromium-browser; fi
apt-get install -y -q --no-install-recommends \
  "$CHROMIUM_PKG" labwc wlr-randr seatd \
  python3 python3-venv python3-pip \
  fonts-dejavu-core fonts-noto-core \
  ca-certificates curl rsync

log "Creating the $MIRROR_USER user"
if ! id "$MIRROR_USER" >/dev/null 2>&1; then
  useradd --system --create-home --home-dir "/home/$MIRROR_USER" --shell /bin/bash "$MIRROR_USER"
fi
# seatd/video/render/input let the kiosk open the display and (later) the camera without a desktop session.
for grp in video render input seat tty; do
  getent group "$grp" >/dev/null 2>&1 && usermod -aG "$grp" "$MIRROR_USER"
done
systemctl enable --now seatd.service >/dev/null 2>&1 || true

log "Copying the application to $APP_DIR"
mkdir -p "$APP_DIR" "$DATA_DIR"
rsync -a --delete \
  --exclude '.git' --exclude '.venv' --exclude '__pycache__' --exclude '.pytest_cache' --exclude 'tests' \
  "$SRC_DIR"/ "$APP_DIR"/
chown -R root:root "$APP_DIR"
chown -R "$MIRROR_USER:$MIRROR_USER" "$DATA_DIR"
chmod 750 "$DATA_DIR"

log "Building the Python environment with pinned dependencies"
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install -q --upgrade pip
"$APP_DIR/.venv/bin/pip" install -q --require-hashes -r "$APP_DIR/requirements.lock"
"$APP_DIR/.venv/bin/python" -c "import fastapi, uvicorn, httpx, jinja2, feedparser, cv2, numpy; print('python packages ok')"

log "Fetching pinned face models (YuNet MIT, SFace Apache-2.0) with SHA-256 checks"
mkdir -p "$DATA_DIR/models" "$DATA_DIR/faces"
chown -R "$MIRROR_USER:$MIRROR_USER" "$DATA_DIR"
chmod 750 "$DATA_DIR"
# Models are public weights; enrollments under faces/ stay mode 0600 when written.
"$APP_DIR/.venv/bin/python" -m mirror --data-dir "$DATA_DIR" download-models || \
  printf 'warning: face model download failed; enable faces later after: sudo -u %s %s/.venv/bin/python -m mirror --data-dir %s download-models\n' \
    "$MIRROR_USER" "$APP_DIR" "$DATA_DIR"
chown -R "$MIRROR_USER:$MIRROR_USER" "$DATA_DIR/models" "$DATA_DIR/faces"

log "Installing the dashboard service"
sed -e "s|@APP_DIR@|$APP_DIR|g" -e "s|@DATA_DIR@|$DATA_DIR|g" -e "s|@USER@|$MIRROR_USER|g" -e "s|@PORT@|$PORT|g" \
  "$SRC_DIR/systemd/magic-mirror.service" > /etc/systemd/system/magic-mirror.service
# The API applies rotation changes with wlr-randr, which needs the kiosk session's Wayland socket.
MIRROR_UID="$(id -u "$MIRROR_USER")"
mkdir -p /etc/systemd/system/magic-mirror.service.d
cat > /etc/systemd/system/magic-mirror.service.d/wayland.conf <<EOF
[Service]
Environment=XDG_RUNTIME_DIR=/run/user/$MIRROR_UID
Environment=WAYLAND_DISPLAY=wayland-0
EOF
systemctl daemon-reload
systemctl enable magic-mirror.service
systemctl restart magic-mirror.service

log "Setting up the kiosk on tty1"
# Console autologin for the mirror user, no desktop. raspi-config B2 = console autologin.
if command -v raspi-config >/dev/null 2>&1; then
  raspi-config nonint do_boot_behaviour B2 || true
  raspi-config nonint do_boot_wait 0 || true
  raspi-config nonint do_blanking 1 || true   # 1 = disable screen blanking
fi
mkdir -p /etc/systemd/system/getty@tty1.service.d
cat > /etc/systemd/system/getty@tty1.service.d/autologin.conf <<EOF
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin $MIRROR_USER --noclear %I \$TERM
EOF
systemctl daemon-reload

install -m 755 "$SRC_DIR/kiosk/kiosk.sh" "$APP_DIR/kiosk/kiosk.sh"
PROFILE="/home/$MIRROR_USER/.bash_profile"
cat > "$PROFILE" <<EOF
# Start the mirror kiosk on the first virtual terminal after autologin.
if [ -z "\${WAYLAND_DISPLAY:-}" ] && [ "\$(tty)" = "/dev/tty1" ]; then
  export MIRROR_PORT=$PORT
  exec $APP_DIR/kiosk/kiosk.sh
fi
EOF
chown "$MIRROR_USER:$MIRROR_USER" "$PROFILE"

# Hide the login banner and cursor blink on the kiosk terminal.
touch "/home/$MIRROR_USER/.hushlogin"
chown "$MIRROR_USER:$MIRROR_USER" "/home/$MIRROR_USER/.hushlogin"

log "Capping the journal and cleaning up"
mkdir -p /etc/systemd/journald.conf.d
cat > /etc/systemd/journald.conf.d/magic-mirror.conf <<'EOF'
[Journal]
SystemMaxUse=50M
RuntimeMaxUse=20M
EOF
systemctl restart systemd-journald
apt-get clean
rm -rf /var/lib/apt/lists/*

log "Waiting for the dashboard"
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; then break; fi
  sleep 1
done
curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null || die "dashboard did not start; see: journalctl -u magic-mirror"

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
cat <<EOF

Magic Mirror is installed.
  Dashboard service:  systemctl status magic-mirror
  Kiosk log:          journalctl -u magic-mirror   and   /home/$MIRROR_USER/.local/share/magic-mirror/kiosk.log
  Settings and cache: $DATA_DIR
  Setup from a phone: http://${IP:-<pi-address>}:$PORT/setup
  Reset from shell:   sudo -u $MIRROR_USER $APP_DIR/.venv/bin/python -m mirror --data-dir $DATA_DIR reset

Disk use now:
$(df -h /)

Reboot to start the kiosk:  sudo reboot
EOF
