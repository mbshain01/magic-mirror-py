#!/usr/bin/env bash
# Remove the Magic Mirror dashboard, kiosk autostart, and (with --purge) its settings.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "run as root: sudo ./uninstall.sh [--purge]" >&2; exit 1; }

systemctl disable --now magic-mirror.service 2>/dev/null || true
rm -f /etc/systemd/system/magic-mirror.service
rm -f /etc/systemd/system/getty@tty1.service.d/autologin.conf
rmdir /etc/systemd/system/getty@tty1.service.d 2>/dev/null || true
rm -f /etc/systemd/journald.conf.d/magic-mirror.conf
systemctl daemon-reload
systemctl restart systemd-journald

if [ "${1:-}" = "--purge" ]; then
  rm -rf /opt/magic-mirror /var/lib/magic-mirror
  id mirror >/dev/null 2>&1 && userdel -r mirror 2>/dev/null || true
  echo "Removed the app, the mirror user, and all settings."
else
  rm -rf /opt/magic-mirror
  echo "Removed the app. Settings remain in /var/lib/magic-mirror; pass --purge to delete them and the mirror user."
fi
echo "Packages installed by install.sh (chromium, labwc, wlr-randr, seatd) were left in place."
