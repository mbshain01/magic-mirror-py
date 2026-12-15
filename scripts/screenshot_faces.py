#!/usr/bin/env python3
"""Seed mocked face presence/enrollment and capture setup + dashboard screenshots."""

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
from mirror.faces.engine import FakeFaceEngine, _tag_embedding
from mirror.faces.service import build_test_service
from mirror.settings import SettingsStore
from tests.conftest import PORTLAND, FakeUpstream

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/magic-mirror-faces")
PORT = 8766
DATA = OUT / "data"


def seed(data_dir: Path, service) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    store = SettingsStore(data_dir / "settings.json")
    settings = store.load().apply_update(
        {
            "location": PORTLAND,
            "feeds": ["https://feeds.example/rss.xml", "https://feeds.example/atom.xml"],
            "symbols": "AAPL MSFT",
            "orientation": "landscape",
            "temperature_unit": "fahrenheit",
            "clock_format": "12h",
            "faces_enabled": True,
            "camera_device": "0",
            "camera_mirror": True,
            "camera_position": "behind_glass",
            "face_threshold": 0.40,
            "presence_timeout_seconds": 30,
            "face_process_fps": 2.0,
        }
    )
    store.save(settings)
    service.store.add_user("Alex", [_tag_embedding("alex"), _tag_embedding("alex2")])
    service.store.add_user("Sam", [_tag_embedding("sam")])
    service.configure(
        enabled=True,
        camera_device="0",
        camera_mirror=True,
        match_threshold=0.40,
        presence_timeout_seconds=30,
        process_fps=2.0,
    )
    service.presence.status = "recognized"
    service.presence.user_name = "Alex"
    service.presence.user_id = service.store.load().users[0].id
    service.presence.score = 0.72
    service.presence.faces_enabled = True
    service.presence.updated_at = time.time()
    service.presence.last_seen_at = time.time()


def capture(page, path: Path, width: int, height: int, url: str) -> None:
    page.set_viewport_size({"width": width, "height": height})
    page.goto(url, wait_until="networkidle")
    page.wait_for_timeout(1200)
    page.screenshot(path=str(path), full_page=False)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    if DATA.exists():
        for p in DATA.rglob("*"):
            if p.is_file():
                p.unlink()

    upstream = FakeUpstream()
    service = build_test_service(DATA, engine=FakeFaceEngine(), auto_start=False)
    seed(DATA, service)
    app = create_app(data_dir=DATA, transport=upstream.transport, face_service=service)
    config = uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.05)
    else:
        raise RuntimeError("server failed to start")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()

        capture(page, OUT / "setup-faces.png", 1280, 900, f"http://127.0.0.1:{PORT}/setup")
        # Scroll face section into view for a tighter crop-friendly second shot.
        page.goto(f"http://127.0.0.1:{PORT}/setup", wait_until="networkidle")
        page.locator("#faces_enabled").scroll_into_view_if_needed()
        page.wait_for_timeout(400)
        page.screenshot(path=str(OUT / "setup-faces-section.png"), full_page=False)

        capture(
            page,
            OUT / "dashboard-greeting-landscape.png",
            1920,
            1080,
            f"http://127.0.0.1:{PORT}/",
        )

        # Enrollment overlay on the dashboard.
        service.start_enrollment("Jordan")
        capture(
            page,
            OUT / "dashboard-enrollment-prompt.png",
            1920,
            1080,
            f"http://127.0.0.1:{PORT}/",
        )
        service.cancel_enrollment()

        # Portrait greeting.
        store = SettingsStore(DATA / "settings.json")
        s = store.load().apply_update({"orientation": "portrait"})
        store.save(s)
        service.presence.status = "recognized"
        service.presence.user_name = "Alex"
        capture(
            page,
            OUT / "dashboard-greeting-portrait.png",
            1080,
            1920,
            f"http://127.0.0.1:{PORT}/",
        )

        browser.close()

    print(f"Wrote screenshots under {OUT}")


if __name__ == "__main__":
    main()
