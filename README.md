# Magic Mirror

An open-source smart mirror for a Raspberry Pi 5. The public screen shows a
clock, local weather, scrolling news headlines, and a stock ticker, full-screen
in Chromium on Raspberry Pi OS Lite. Optional media widgets (Spotify
now-playing, YouTube channel stats, and a TMDB list of titles on Netflix) can be
turned on from setup. Settings are entered on the mirror itself, or from a phone
on the same Wi-Fi, and stay on the Pi.

Later phases add per-user Gmail and face recognition. They are not in this code.

## What you need

| Item | Choice |
| --- | --- |
| Computer | Raspberry Pi 5, 4 GB (Pi 4 is best-effort) |
| OS | Raspberry Pi OS Lite, 64-bit, Trixie, freshly flashed |
| Card | 32 GB A1 or larger |
| Power and cooling | Official 27 W USB-C supply, active cooler |
| Display | Any HDMI screen, landscape or portrait. micro-HDMI cable for the Pi 5 |
| Network | Wi-Fi or Ethernet with internet access |

No camera and no Google account are needed for the base screen. Optional media
widgets need developer keys or a Spotify client ID that you create and paste in
setup; they stay off until you enable them.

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
6. Optionally enable media widgets (see below).
7. Save. The mirror shows the dashboard.

The same page is reached later from the small gear in the bottom-right corner of
the dashboard, or from the phone URL. Every choice can be changed there without
reinstalling.

The mirror does not guess your location from its IP address. The Pi's timezone
and locale are shown on the setup page only as a hint.

## Optional media widgets

Each widget is off by default and can be enabled on its own from setup. Keys and
tokens are stored in `/var/lib/magic-mirror/secrets.json` with mode `0600`. They
are never sent to the browser after you save them and are never logged.

### Spotify (now-playing only)

Shows the track, artist, album art, and progress for whatever is already playing
on your phone, computer, or speaker. There are no play/pause/skip controls.

1. Create a Spotify developer app at [developer.spotify.com](https://developer.spotify.com/).
2. Add the redirect URI shown on the setup page
   (`http://127.0.0.1:8080/callback/spotify` by default).
3. Paste the client ID into setup, enable the widget, save, then press
   **Connect Spotify**.

Sign-in uses Authorization Code with PKCE. Spotify only allows HTTP redirects on
loopback (`127.0.0.1`). A phone on Wi-Fi therefore cannot finish Spotify login
against the Pi's LAN address. Finish Connect Spotify in the mirror's own
Chromium kiosk, or from a computer that reaches the Pi through an SSH local
forward to `127.0.0.1:8080`. A phone can still enter the client ID and other
settings.

New Spotify apps start in Development Mode: the app owner needs Spotify Premium,
and the owner plus up to five allowlisted users can use that client ID. Users
who are not on the allowlist can finish the login screen, then API calls return
403.

An optional “hide until a face is recognized” checkbox is stored for a later
faces phase; faces are not built yet, so the panel still shows when enabled.

### YouTube (public channels)

Paste a YouTube Data API key (restrict it to the YouTube Data API) and one or
more channel IDs (`UC…`) or `@handles`. The panel shows the channel name,
subscriber count, and latest uploads as titles and thumbnails that link out. There
is no embedded player. Refresh uses `channels.list` and `playlistItems.list`
only — not `search.list`. Results are cached; a quota error keeps the last list
and marks it stale. Cached public YouTube data older than 30 days is dropped.

### Titles on Netflix (TMDB list — not Netflix)

Netflix has no public API. This widget does **not** sign in to Netflix, scrape
Netflix, or read your account. It shows titles [TMDB](https://www.themoviedb.org/)
reports as available on Netflix in the region you choose, with TMDB and
JustWatch attribution, plus a link to open Netflix or search for a title.
Availability can lag. Paste your own TMDB API key in setup.

## Reset

Open settings and press **Reset the mirror**, or over SSH:

```bash
sudo -u mirror /opt/magic-mirror/.venv/bin/python -m mirror --data-dir /var/lib/magic-mirror reset
```

Reset deletes the location, units, feeds, symbols, orientation, rotation, media
widget settings, API keys, OAuth tokens, and the cached weather, headlines,
quotes, and media data. The next load shows first-run setup.

## Where things are

| What | Path |
| --- | --- |
| Application | `/opt/magic-mirror` |
| Settings and cache | `/var/lib/magic-mirror/settings.json`, `/var/lib/magic-mirror/cache/` |
| Secrets (API keys, Spotify tokens) | `/var/lib/magic-mirror/secrets.json` (mode `0600`) |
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
- Spotify: [Spotify Web API](https://developer.spotify.com/) currently-playing,
  with Spotify branding and a link back to the track. Personal, non-commercial use.
- YouTube: [YouTube Data API](https://developers.google.com/youtube/v3) public
  channel data, with YouTube branding next to that panel.
- Netflix availability list: [TMDB](https://www.themoviedb.org/) discover with
  Netflix as watch provider. This product uses the TMDB API but is not endorsed
  or certified by TMDB. Watch-provider data by JustWatch. This is not a Netflix
  product or integration.

Weather refreshes every 15 minutes, news every 10, quotes every 2, Spotify about
every 20 seconds while enabled, YouTube every 30 minutes, and the TMDB Netflix
list every 6 hours. A failed refresh keeps the last good data, marks it stale on
screen, and retries after a minute. The last good values (except ephemeral
Spotify now-playing) are also kept on disk, so a reboot without network still
shows the previous screen, marked stale.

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
