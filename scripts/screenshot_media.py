#!/usr/bin/env python3
"""Seed mocked media data and capture landscape/portrait dashboard screenshots."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import uvicorn
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mirror.app import create_app
from mirror.secrets import SecretsStore, SpotifyTokens
from mirror.settings import SettingsStore
from tests.conftest import PORTLAND, FakeUpstream

SPOTIFY_CLIENT_ID = "0123456789abcdef0123456789abcdef"
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/magic-mirror-phase5")
PORT = 8765
DATA = OUT / "data"


def tiny_png(color: tuple[int, int, int] = (30, 30, 30), size: int = 64) -> bytes:
    """Minimal valid PNG without external deps (solid color via uncompressed IDAT is heavy);
    use a fixed 1x1 PNG and let CSS size it, or a small prebuilt palette PNG."""
    # 64x64 is nicer; generate with stdlib struct/zlib
    import struct
    import zlib

    w = h = size
    r, g, b = color
    raw = b"".join(b"\x00" + bytes([r, g, b]) * w for _ in range(h))
    compressed = zlib.compress(raw, 9)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", compressed)
        + chunk(b"IEND", b"")
    )


def seed(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    store = SettingsStore(data_dir / "settings.json")
    secrets = SecretsStore(data_dir / "secrets.json")
    settings = store.load().apply_update(
        {
            "location": PORTLAND,
            "feeds": ["https://feeds.example/rss.xml", "https://feeds.example/atom.xml"],
            "symbols": "AAPL MSFT",
            "orientation": "landscape",
            "temperature_unit": "fahrenheit",
            "clock_format": "12h",
            "spotify_enabled": True,
            "spotify_client_id": SPOTIFY_CLIENT_ID,
            "youtube_enabled": True,
            "youtube_channels": ["UCtestchannel00000000001"],
            "netflix_enabled": True,
            "netflix_region": "US",
        }
    )
    store.save(settings)
    secrets.update(
        youtube_api_key="yt-screenshot-key",
        tmdb_api_key="tmdb-screenshot-key",
        spotify=SpotifyTokens(
            access_token="access",
            refresh_token="refresh",
            expires_at=time.time() + 3600,
        ),
    )


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    if DATA.exists():
        for p in DATA.rglob("*"):
            if p.is_file():
                p.unlink()
    seed(DATA)
    upstream = FakeUpstream()
    app = create_app(data_dir=DATA, transport=upstream.transport)
    config = uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.05)
    else:
        raise RuntimeError("server did not start")

    album = tiny_png((29, 185, 84), 300)
    avatar = tiny_png((255, 0, 0), 88)
    thumb = tiny_png((80, 80, 80), 160)
    poster = tiny_png((140, 20, 30), 120)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(viewport={"width": 1920, "height": 1080})
        page = context.new_page()

        def fulfill_image(route):
            url = route.request.url
            if "scdn.co" in url or "medium" in url and "spotify" in url.lower():
                body, ctype = album, "image/png"
            elif "yt.example" in url or "ytimg.com" in url:
                body = avatar if "avatar" in url else thumb
                ctype = "image/png"
            elif "image.tmdb.org" in url:
                body, ctype = poster, "image/png"
            else:
                body, ctype = tiny_png(), "image/png"
            route.fulfill(status=200, content_type=ctype, body=body)

        page.route("**/*.{jpg,jpeg,png,webp}", fulfill_image)
        page.route("**/i.scdn.co/**", fulfill_image)
        page.route("**/yt.example/**", fulfill_image)
        page.route("**/i.ytimg.com/**", fulfill_image)
        page.route("**/image.tmdb.org/**", fulfill_image)

        page.goto(f"http://127.0.0.1:{PORT}/", wait_until="networkidle")
        page.wait_for_selector("#spotify-body .spotify-track, #spotify-body .spotify-empty")
        page.wait_for_timeout(800)
        land = OUT / "dashboard-landscape-1920x1080-media.png"
        page.screenshot(path=str(land), full_page=False)
        print(land)

        page.set_viewport_size({"width": 1080, "height": 1920})
        # orientation is from settings; switch to portrait via API then reload
        page.evaluate(
            """async () => {
              await fetch('/api/settings', {method:'PUT', headers:{'Content-Type':'application/json'},
                body: JSON.stringify({orientation:'portrait'})});
            }"""
        )
        page.goto(f"http://127.0.0.1:{PORT}/", wait_until="networkidle")
        page.wait_for_selector("#youtube-body .youtube-channel, #youtube-body .empty")
        page.wait_for_timeout(800)
        port = OUT / "dashboard-portrait-1080x1920-media.png"
        page.screenshot(path=str(port), full_page=False)
        print(port)

        # Setup page with media section
        page.set_viewport_size({"width": 1280, "height": 1600})
        page.goto(f"http://127.0.0.1:{PORT}/setup", wait_until="networkidle")
        page.wait_for_timeout(400)
        page.locator(".media-setup").scroll_into_view_if_needed()
        setup = OUT / "setup-media-widgets.png"
        page.screenshot(path=str(setup), full_page=False)
        print(setup)

        browser.close()
    server.should_exit = True


if __name__ == "__main__":
    main()
