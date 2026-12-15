"""End-to-end tests of the HTTP surface with the upstream services mocked."""

import pytest
from fastapi.testclient import TestClient

from mirror.app import create_app
from tests.conftest import BERLIN, PORTLAND

FEEDS = ["https://feeds.example/rss.xml", "https://feeds.example/atom.xml"]


@pytest.fixture
def make_client(tmp_path, upstream, clock):
    def factory():
        from mirror.faces.service import build_test_service

        faces = build_test_service(tmp_path, clock=clock, auto_start=False)
        app = create_app(
            data_dir=tmp_path,
            transport=upstream.transport,
            clock=clock,
            face_service=faces,
        )
        return TestClient(app)

    return factory


def configure(client, **overrides):
    payload = {"location": PORTLAND, "feeds": FEEDS, "symbols": "AAPL MSFT", "orientation": "landscape", "rotation": 0}
    payload.update(overrides)
    r = client.put("/api/settings", json=payload)
    assert r.status_code == 200, r.text
    return r.json()["settings"]


def test_first_run_redirects_to_setup_and_health_is_up(make_client):
    with make_client() as c:
        r = c.get("/", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/setup"
        page = c.get("/setup")
        assert page.status_code == 200
        assert "Set up your mirror" in page.text
        assert c.get("/healthz").json()["ok"] is True
        assert c.get("/api/settings").json()["configured"] is False


def test_geocode_endpoint_returns_matches(make_client):
    with make_client() as c:
        r = c.get("/api/geocode", params={"q": "Portland"})
        assert r.status_code == 200
        results = r.json()["results"]
        assert results[0]["label"] == "Portland, Oregon, United States"
        assert c.get("/api/geocode", params={"q": "p"}).json()["results"] == []


def test_geocode_upstream_failure_is_a_502(make_client, upstream):
    upstream.fail.add("geocode")
    with make_client() as c:
        assert c.get("/api/geocode", params={"q": "Portland"}).status_code == 502


def test_setup_then_dashboard_shows_weather_news_quotes_and_attribution(make_client):
    with make_client() as c:
        s = configure(c)
        assert s["configured"] is True
        assert s["temperature_unit"] == "fahrenheit"  # US place, default
        assert s["clock_format"] == "12h"
        page = c.get("/")
        assert page.status_code == 200
        assert 'data-orientation="landscape"' in page.text
        assert "Weather data by Open-Meteo.com" in page.text
        assert 'href="https://open-meteo.com/"' in page.text
        assert 'data-clock="12h"' in page.text

        state = c.get("/api/state").json()
        assert state["weather"]["ok"] and not state["weather"]["stale"]
        assert state["weather"]["data"]["current"]["temperature"] == 41.2
        assert len(state["weather"]["data"]["daily"]) == 5
        assert len(state["news"]["data"]["headlines"]) == 5
        assert [q["symbol"] for q in state["stocks"]["data"]["quotes"]] == ["AAPL", "MSFT"]


def test_non_us_place_defaults_to_celsius_and_owner_can_switch(make_client, upstream, clock):
    with make_client() as c:
        s = configure(c, location=BERLIN)
        assert s["temperature_unit"] == "celsius" and s["clock_format"] == "24h"
        c.get("/api/state")
        assert upstream.forecast_unit_seen[-1] == "celsius"
        r = c.put("/api/settings", json={"temperature_unit": "fahrenheit", "clock_format": "12h"})
        assert r.json()["settings"]["temperature_unit"] == "fahrenheit"
        clock.advance(1)
        c.get("/api/state")
        assert upstream.forecast_unit_seen[-1] == "fahrenheit"
        assert 'data-clock="12h"' in c.get("/").text


def test_settings_survive_a_restart(make_client):
    with make_client() as c:
        configure(c, orientation="portrait", rotation=90, temperature_unit="celsius")
    # New app instance, same data directory: what a reboot does.
    with make_client() as c:
        s = c.get("/api/settings").json()
        assert s["configured"] and s["orientation"] == "portrait" and s["rotation"] == 90
        assert s["temperature_unit"] == "celsius"
        assert s["feeds"] == FEEDS and s["symbols"] == ["AAPL", "MSFT"]
        r = c.get("/", follow_redirects=False)
        assert r.status_code == 200
        assert 'class="mirror portrait"' in r.text


def test_orientation_switch_needs_no_reinstall(make_client):
    with make_client() as c:
        configure(c)
        c.put("/api/settings", json={"orientation": "portrait"})
        assert 'class="mirror portrait"' in c.get("/").text
        c.put("/api/settings", json={"orientation": "landscape"})
        assert 'class="mirror landscape"' in c.get("/").text


def test_invalid_settings_are_rejected_with_a_message(make_client):
    with make_client() as c:
        assert c.put("/api/settings", json={"feeds": "javascript:alert(1)"}).status_code == 422
        assert c.put("/api/settings", json={"symbols": "AAPL; rm"}).status_code == 422
        assert c.put("/api/settings", json={"orientation": "upside"}).status_code == 422
        assert c.put("/api/settings", json={"rotation": 30}).status_code == 422
        assert c.put("/api/settings", json={"location": {"name": "nowhere"}}).status_code == 422
        r = c.put("/api/settings", content=b"not json", headers={"Content-Type": "application/json"})
        assert r.status_code == 400
        assert c.get("/api/settings").json()["configured"] is False


def test_failed_refresh_keeps_last_good_data_and_marks_stale(make_client, upstream, clock):
    with make_client() as c:
        configure(c)
        first = c.get("/api/state").json()
        assert first["weather"]["stale"] is False
        upstream.fail.update({"forecast", "feed", "quote"})
        clock.advance(16 * 60)  # past every TTL
        second = c.get("/api/state").json()
        for block in ("weather", "news", "stocks"):
            assert second[block]["ok"] is True, block
            assert second[block]["stale"] is True, block
            assert second[block]["data"] == first[block]["data"], block
        upstream.fail.clear()
        clock.advance(61)  # past the retry backoff
        third = c.get("/api/state").json()
        assert third["weather"]["stale"] is False and third["news"]["stale"] is False


def test_no_data_at_all_reports_not_ok_without_crashing(make_client, upstream):
    upstream.fail.update({"forecast", "feed", "quote"})
    with make_client() as c:
        configure(c)
        state = c.get("/api/state").json()
        assert state["weather"]["ok"] is False and state["weather"]["data"] is None
        assert state["news"]["ok"] is False
        assert state["stocks"]["ok"] is False
        assert c.get("/").status_code == 200


def test_state_without_feeds_or_symbols_has_null_blocks(make_client):
    with make_client() as c:
        configure(c, feeds=[], symbols=[])
        state = c.get("/api/state").json()
        assert state["news"] is None and state["stocks"] is None
        assert state["weather"]["ok"]


def test_reset_clears_everything_and_returns_to_first_run(make_client, tmp_path):
    with make_client() as c:
        configure(c)
        c.get("/api/state")
        assert list((tmp_path / "cache").glob("*.json"))
        assert c.post("/api/reset", json={}).status_code == 400  # needs explicit confirmation
        r = c.post("/api/reset", json={"confirm": "RESET"})
        assert r.status_code == 200 and r.json()["settings"]["configured"] is False
        assert not (tmp_path / "settings.json").exists()
        assert list((tmp_path / "cache").glob("*.json")) == []
        assert c.get("/", follow_redirects=False).status_code == 303
        state = c.get("/api/state").json()
        assert state["weather"] is None and state["news"] is None


def test_rotation_change_is_reported(make_client):
    with make_client() as c:
        configure(c)
        r = c.put("/api/settings", json={"rotation": 270})
        body = r.json()
        assert body["settings"]["rotation"] == 270
        assert "rotation" in body  # applied flag depends on whether wlr-randr exists here


def test_static_assets_are_served(make_client):
    with make_client() as c:
        assert c.get("/static/mirror.css").status_code == 200
        assert c.get("/static/dashboard.js").status_code == 200
        assert c.get("/static/setup.js").status_code == 200
