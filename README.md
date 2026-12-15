# Magic Mirror

An open-source smart mirror for a Raspberry Pi 5. The public screen shows a
clock, local weather, scrolling news headlines, and a stock ticker, full-screen
in Chromium on Raspberry Pi OS Lite. Optional on-device face recognition adds a
greeting and household enrollments. Settings are entered on the mirror itself,
or from a phone on the same Wi-Fi, and stay on the Pi.

Per-user Gmail is a later phase and is not in this code yet. Optional media
widgets may land in a separate PR; this branch stays independent of that work.

## What you need

| Item | Choice |
| --- | --- |
| Computer | Raspberry Pi 5, 4 GB (Pi 4 is best-effort) |
| OS | Raspberry Pi OS Lite, 64-bit, Trixie, freshly flashed |
| Card | 32 GB A1 or larger |
| Power and cooling | Official 27 W USB-C supply, active cooler |
| Display | Any HDMI screen, landscape or portrait. micro-HDMI cable for the Pi 5 |
| Network | Wi-Fi or Ethernet with internet access |
| Camera (optional) | Camera Module 3 (libcamera/V4L2) or a USB webcam, behind the glass or beside the mirror |

No camera is required for the public screen. Face recognition needs a camera and
downloads the YuNet and SFace model files at install time (checksum-pinned).

## Install

1. Flash Raspberry Pi OS Lite (64-bit) with Raspberry Pi Imager. In the Imager
   settings, set a hostname, a user, Wi-Fi if needed, and enable SSH. Boot the Pi
   once and let it finish first-boot updates.
2. Copy this repository to the Pi, for example:

   ```bash
   sudo apt-get install -y git
   git clone <repository URL> magic-mirror-py
   cd magic-mirror-py
   ```

3. Run the install script:

   ```bash
   sudo ./install.sh
   ```

   It installs Chromium, labwc, Python, and fonts; creates a `mirror` user;
   installs the app in `/opt/magic-mirror` with pinned, hash-checked Python
   packages; enables `magic-mirror.service`; sets console autologin on tty1 and
   starts the kiosk from there; caps the journal; and runs `apt clean`. The
   script prints the disk use when it finishes.

4. Reboot:

   ```bash
   sudo reboot
   ```

The Pi boots straight to the setup page. There is no desktop and no login prompt.

## First run

On the mirror, or from a phone or laptop on the same network at
`http://<pi-address>:8080/setup`:

1. Type a city or postal code and press Search. Pick the right match. The
   mirror stores the latitude, longitude, place name, and timezone.
2. Units default from the place: Fahrenheit and a 12-hour clock for US places,
   Celsius and a 24-hour clock elsewhere. Change either if you like.
3. Pick Landscape or Portrait. If the panel itself is mounted turned, also set
   Display rotation to 90, 180, or 270 so the picture is upright.
4. Enter news feed URLs, one per line.
5. Enter stock symbols separated by spaces or commas.
6. Save. The mirror shows the dashboard.

The same page is reached later from the small gear in the bottom-right corner of
the dashboard, or from the phone URL. Every choice can be changed there without
reinstalling.

The mirror does not guess your location from its IP address. The Pi's timezone
and locale are shown on the setup page only as a hint.

## Face recognition

Face recognition is **off by default**. Turn it on in setup section 6.

- **On-device only.** OpenCV YuNet (MIT) detects faces; SFace (Apache-2.0)
  encodes them. Models are fetched with pinned SHA-256 checksums into
  `/var/lib/magic-mirror/models/` (see `NOTICE`). There is no cloud face API.
- **Enrollment** is guided on the mirror: look straight, turn slightly, and so
  on. Any number of household people can be enrolled, each with a name. Raw
  photos are deleted after encoding. Only embeddings stay, in
  `/var/lib/magic-mirror/faces/users.json` with mode `0600`.
- **Camera:** device index or path (USB or Pi camera via libcamera/V4L2),
  mirror-image option, behind-glass or beside-glass mount note, and a low
  processing frame rate to keep CPU and heat down.
- **Presence** is exposed on `/api/state` as `presence` (`nobody`, `unknown`,
  or `recognized` with a name), with a configurable timeout. The dashboard shows
  a short greeting when someone known is present.
- **Controls:** enable/disable, enroll, rename, delete one person, reset all
  faces. Resetting the whole mirror also clears faces. Unknown faces are never
  stored.
- **Not authentication.** Matching a face is a convenience gate for greetings
  (and later personal panels). It does not lock the setup page or the LAN API.
  See `SECURITY.md` and `PRIVACY.md`.

### Media “hide until a face is recognized” hook

PR #1 (optional Spotify / YouTube / TMDB widgets) stores a
`spotify_hide_until_face` setting but does not yet hide the panel. This branch
exposes `presence.recognized` on `/api/state` and
`window.mirrorPresenceAllowsPrivate(presence)` in `dashboard.js`. After both
PRs merge, wire that flag to hide private media unless `presence.recognized` is
true. Until media lands, the hook is documented and ready.

Re-download models after install if needed:

```bash
sudo -u mirror /opt/magic-mirror/.venv/bin/python -m mirror --data-dir /var/lib/magic-mirror download-models
```

## Reset

Open settings and press **Reset the mirror**, or over SSH:

```bash
sudo -u mirror /opt/magic-mirror/.venv/bin/python -m mirror --data-dir /var/lib/magic-mirror reset
```

Reset deletes the location, units, feeds, symbols, orientation, rotation, face
enrollments, and the cached weather, headlines, and quotes. The next load shows
first-run setup. **Reset all faces** in setup clears only enrollments.

## Where things are

| What | Path |
| --- | --- |
| Application | `/opt/magic-mirror` |
| Settings and cache | `/var/lib/magic-mirror/settings.json`, `/var/lib/magic-mirror/cache/` |
| Face embeddings | `/var/lib/magic-mirror/faces/users.json` (mode `0600`) |
| Face models | `/var/lib/magic-mirror/models/` |
| Dashboard service | `systemctl status magic-mirror`, `journalctl -u magic-mirror` |
| Kiosk log | `/home/mirror/.local/share/magic-mirror/kiosk.log` |
| Kiosk launcher | `/opt/magic-mirror/kiosk/kiosk.sh`, started from `/home/mirror/.bash_profile` on tty1 |

The dashboard listens on port 8080 on all interfaces so a phone can reach the
setup page. Keep the mirror on your home network; do not forward the port to the
internet.

## Data sources and attribution

- Weather and place search: [Open-Meteo](https://open-meteo.com/). Weather data
  by Open-Meteo.com, licensed CC BY 4.0. The dashboard shows the credit with a link.
- News: the RSS or Atom feeds you enter. Headlines are shown on your mirror only.
- Stock quotes: Yahoo Finance's public chart endpoint. It is unofficial, needs no
  key, and can change or stop working. When a refresh fails the mirror keeps the
  last good quotes and marks them as possibly out of date.

Weather refreshes every 15 minutes, news every 10, quotes every 2. A failed
refresh keeps the last good data, marks it stale on screen, and retries after a
minute. The last good values are also kept on disk, so a reboot without network
still shows the previous screen, marked stale.

## Develop on a laptop

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.lock --require-hashes
pip install pytest==9.2.0
python -m pytest
MIRROR_DATA_DIR=./data python -m mirror serve --port 8080
```

Open `http://127.0.0.1:8080/`. Delete `./data` to start over. The layout is
responsive; resize the window or use the browser's device toolbar to check
portrait and landscape sizes.

## Phase 1 acceptance checklist

The plan defines nine acceptance criteria. Items 1, 6, and 8 need a real Pi and
are confirmed on the device; the rest can be checked on the Pi or a laptop.

1. Fresh card, install script, boot to the setup page with no keyboard or login.
2. City or postal code search shows matches; choosing one shows current weather and a forecast, with the Open-Meteo credit and link.
3. Units follow the place by default; Fahrenheit/Celsius and the clock format can be switched and survive a reboot.
4. Two or three feeds scroll headlines; two or more symbols scroll quotes; a failed refresh keeps the last good data and marks it stale.
5. Portrait and landscape show clock, weather, news, and quotes without clipped text on a wide and a tall resolution; switching needs no reinstall.
6. Unplug and boot again: same screen, same settings, no setup prompt.
7. Reset clears location, feeds, symbols, and orientation; next boot shows first-run setup.
8. After install, `df` shows ample free space on a 32 GB card. Record the number.
9. This README holds the steps to repeat the install on a second Pi 5.

## Remove

```bash
sudo ./uninstall.sh          # keeps settings in /var/lib/magic-mirror
sudo ./uninstall.sh --purge  # removes settings and the mirror user too
```

## License

Apache-2.0. See `LICENSE` and `NOTICE`. Contributions are accepted under the
same license with a sign-off; see `CONTRIBUTING.md`. Security reports: `SECURITY.md`.
Privacy: `PRIVACY.md`.
