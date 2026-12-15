"""Unit and API tests for Phase 5 media widgets. All network calls are mocked."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mirror import media
from mirror.app import create_app
from mirror.secrets import SecretsStore, SpotifyTokens
from mirror.settings import SettingsError, clean_spotify_client_id, clean_youtube_channels, normalize_youtube_channel
from tests.conftest import PORTLAND
from tests.test_sources import client_for, run

FEEDS = ["https://feeds.example/rss.xml"]
SPOTIFY_CLIENT_ID = "0123456789abcdef0123456789abcdef"
YOUTUBE_KEY = "yt-test-key-not-real"
TMDB_KEY = "tmdb-test-key-not-real"


@pytest.fixture
def make_client(tmp_path, upstream, clock):
    def factory():
        app = create_app(data_dir=tmp_path, transport=upstream.transport, clock=clock)
        return TestClient(app)

    return factory


def configure_base(client, **overrides):
    payload = {
        "location": PORTLAND,
        "feeds": FEEDS,
        "symbols": "AAPL",
        "orientation": "landscape",
        "rotation": 0,
    }
    payload.update(overrides)
    r = client.put("/api/settings", json=payload)
    assert r.status_code == 200, r.text
    return r.json()["settings"]


# ---------------------------------------------------------------- parsing / helpers


def test_pkce_pair_is_url_safe_and_unique():
    a, ca = media.pkce_pair()
    b, cb = media.pkce_pair()
    assert a != b and ca != cb
    assert len(a) >= 43
    assert "=" not in ca


def test_parse_currently_playing_empty_and_track():
    empty = media.parse_currently_playing(None, 204)
    assert empty["empty"] is True and empty["track"] is None
    from tests.conftest import load_fixture

    playing = media.parse_currently_playing(load_fixture("spotify_now.json"), 200)
    assert playing["is_playing"] is True
    assert playing["track"]["name"] == "Test Track"
    assert playing["track"]["artists"] == ["Test Artist", "Featured"]
    assert playing["track"]["art_url"] == "https://i.scdn.co/image/medium"
    assert playing["attribution_url"].startswith("https://open.spotify.com")


def test_youtube_channel_normalization():
    assert normalize_youtube_channel("UCtestchannel00000000001") == "UCtestchannel00000000001"
    assert normalize_youtube_channel("@Some_Channel") == "@Some_Channel"
    assert normalize_youtube_channel("https://www.youtube.com/channel/UCtestchannel00000000001") == (
        "UCtestchannel00000000001"
    )
    assert normalize_youtube_channel("https://youtube.com/@HandleName") == "@HandleName"
    assert clean_youtube_channels("UCtestchannel00000000001\n@Other") == [
        "UCtestchannel00000000001",
        "@Other",
    ]
    with pytest.raises(SettingsError):
        normalize_youtube_channel("https://youtube.com/c/CustomName")
    with pytest.raises(SettingsError):
        clean_spotify_client_id("not-a-client-id")
    assert clean_spotify_client_id(SPOTIFY_CLIENT_ID) == SPOTIFY_CLIENT_ID


def test_fetch_spotify_youtube_tmdb_against_mock(upstream):
    async def scenario():
        async with client_for(upstream) as c:
            now = await media.fetch_spotify_now_playing(c, "token")
            yt = await media.fetch_youtube_channels(c, YOUTUBE_KEY, ["UCtestchannel00000000001"])
            nf = await media.fetch_netflix_availability(c, TMDB_KEY, "US", limit=4)
            return now, yt, nf

    now, yt, nf = run(scenario())
    assert now["track"]["name"] == "Test Track"
    assert yt["channels"][0]["title"] == "Mirror Test Channel"
    assert yt["channels"][0]["uploads"][0]["video_id"] == "vid001"
    assert all("search" not in u for u in upstream.calls)
    assert nf["titles"] and "not endorsed" in nf["attribution"].lower()
    assert "JustWatch" in nf["justwatch_attribution"]
    assert "This is not Netflix" in nf["disclaimer"]


def test_spotify_403_and_429(upstream):
    async def scenario():
        async with client_for(upstream) as c:
            upstream.spotify_status = 403
            try:
                await media.fetch_spotify_now_playing(c, "token")
            except media.SpotifyError as exc:
                err403 = exc
            else:
                err403 = None
            upstream.spotify_status = 429
            try:
                await media.fetch_spotify_now_playing(c, "token")
            except media.SpotifyError as exc:
                err429 = exc
            else:
                err429 = None
            return err403, err429

    err403, err429 = run(scenario())
    assert err403 and err403.status == 403
    assert err429 and err429.status == 429 and err429.retry_after == 2.0


# ---------------------------------------------------------------- API / secrets


def test_media_off_by_default_and_phase1_state_unchanged(make_client):
    with make_client() as c:
        s = configure_base(c)
        assert s["spotify_enabled"] is False
        assert s["youtube_enabled"] is False
        assert s["netflix_enabled"] is False
        assert s["spotify_connected"] is False
        assert s["youtube_api_key_set"] is False
        assert s["tmdb_api_key_set"] is False
        state = c.get("/api/state").json()
        assert state["spotify"] is None and state["youtube"] is None and state["netflix"] is None
        page = c.get("/").text
        assert "has-media" not in page
        assert "Weather data by Open-Meteo.com" in page


def test_secrets_never_returned_to_client(make_client, tmp_path):
    with make_client() as c:
        configure_base(
            c,
            youtube_enabled=True,
            youtube_channels=["UCtestchannel00000000001"],
            youtube_api_key=YOUTUBE_KEY,
            netflix_enabled=True,
            netflix_region="US",
            tmdb_api_key=TMDB_KEY,
        )
        settings = c.get("/api/settings").json()
        state = c.get("/api/state").json()
        blob = json.dumps(settings) + json.dumps(state) + c.get("/setup").text + c.get("/").text
        assert YOUTUBE_KEY not in blob
        assert TMDB_KEY not in blob
        assert settings["youtube_api_key_set"] is True
        assert settings["tmdb_api_key_set"] is True
        secrets_path = tmp_path / "secrets.json"
        assert secrets_path.exists()
        mode = secrets_path.stat().st_mode & 0o777
        assert mode == 0o600
        on_disk = json.loads(secrets_path.read_text())
        assert on_disk["youtube_api_key"] == YOUTUBE_KEY
        assert on_disk["tmdb_api_key"] == TMDB_KEY


def test_youtube_widget_fetches_without_search_list(make_client, upstream):
    with make_client() as c:
        configure_base(
            c,
            youtube_enabled=True,
            youtube_channels=["UCtestchannel00000000001"],
            youtube_api_key=YOUTUBE_KEY,
        )
        state = c.get("/api/state").json()
        assert state["youtube"]["ok"]
        ch = state["youtube"]["data"]["channels"][0]
        assert ch["title"] == "Mirror Test Channel"
        assert ch["subscriber_count"] == 12345
        assert ch["uploads"][0]["title"] == "Latest Upload One"
        assert any("/youtube/v3/channels" in u for u in upstream.calls)
        assert any("/youtube/v3/playlistItems" in u for u in upstream.calls)
        assert not any("/youtube/v3/search" in u for u in upstream.calls)
        assert "YouTube" in c.get("/").text


def test_youtube_quota_keeps_last_and_marks_stale(make_client, upstream, clock):
    with make_client() as c:
        configure_base(
            c,
            youtube_enabled=True,
            youtube_channels=["@MirrorTest"],
            youtube_api_key=YOUTUBE_KEY,
        )
        first = c.get("/api/state").json()["youtube"]
        assert first["ok"] and not first["stale"]
        upstream.youtube_quota = True
        clock.advance(31 * 60)
        second = c.get("/api/state").json()["youtube"]
        assert second["ok"] is True and second["stale"] is True
        assert second["data"] == first["data"]


def test_netflix_list_is_tmdb_attributed_not_netflix_api(make_client, upstream):
    with make_client() as c:
        configure_base(
            c,
            netflix_enabled=True,
            netflix_region="GB",
            tmdb_api_key=TMDB_KEY,
        )
        state = c.get("/api/state").json()
        block = state["netflix"]
        assert block["ok"]
        data = block["data"]
        assert data["region"] == "GB"
        assert data["provider_id"] == 8
        assert data["titles"]
        assert "TMDB" in data["attribution"]
        assert "JustWatch" in data["justwatch_attribution"]
        assert "not Netflix" in data["disclaimer"] or "Not Netflix" in data["disclaimer"] or "not endorsed" in data["attribution"]
        page = c.get("/").text
        assert "not Netflix" in page or "Not Netflix" in page or "via TMDB" in page
        assert "JustWatch" in page
        assert any("with_watch_providers=8" in u for u in upstream.calls)
        assert any("watch_region=GB" in u for u in upstream.calls)


def test_spotify_now_playing_and_empty_state(make_client, upstream, tmp_path, clock):
    with make_client() as c:
        configure_base(c, spotify_enabled=True, spotify_client_id=SPOTIFY_CLIENT_ID)
        # No token yet: quiet missing-token empty state, not an error crash.
        state = c.get("/api/state").json()
        assert state["spotify"]["ok"]
        assert state["spotify"]["data"]["missing_token"] is True

        SecretsStore(tmp_path / "secrets.json").update(
            spotify=SpotifyTokens(
                access_token="access",
                refresh_token="refresh",
                expires_at=clock() + 3600,
            )
        )
        clock.advance(21)  # past Spotify TTL so the missing-token cache entry is refreshed
        playing = c.get("/api/state").json()["spotify"]
        assert playing["data"]["track"]["name"] == "Test Track"
        assert playing["data"]["track"]["art_url"].endswith("/medium")

        upstream.spotify_now_empty = True
        clock.advance(30)
        empty = c.get("/api/state").json()["spotify"]
        assert empty["data"]["empty"] is True


def test_spotify_connect_requires_client_id_and_uses_loopback_redirect(make_client):
    with make_client() as c:
        configure_base(c)
        assert c.get("/api/spotify/connect", follow_redirects=False).status_code == 400
        configure_base(c, spotify_enabled=True, spotify_client_id=SPOTIFY_CLIENT_ID)
        r = c.get("/api/spotify/connect", follow_redirects=False)
        assert r.status_code == 303
        loc = r.headers["location"]
        assert loc.startswith("https://accounts.spotify.com/authorize?")
        assert "code_challenge" in loc
        assert "redirect_uri=http%3A%2F%2F127.0.0.1" in loc
        setup = c.get("/setup").text
        assert "127.0.0.1" in setup and "callback/spotify" in setup


def test_spotify_callback_stores_tokens(make_client, tmp_path):
    with make_client() as c:
        configure_base(c, spotify_enabled=True, spotify_client_id=SPOTIFY_CLIENT_ID)
        # Seed PKCE state as connect would.
        SecretsStore(tmp_path / "secrets.json").update(
            spotify_pkce_verifier="verifier",
            spotify_pkce_state="state123",
        )
        r = c.get(
            "/callback/spotify",
            params={"code": "auth-code", "state": "state123"},
            follow_redirects=False,
        )
        assert r.status_code == 303
        assert "spotify=connected" in r.headers["location"]
        sec = SecretsStore(tmp_path / "secrets.json").load()
        assert sec.spotify_connected
        assert sec.spotify.access_token
        assert not sec.spotify_pkce_verifier


def test_enable_youtube_without_key_rejected(make_client):
    with make_client() as c:
        configure_base(c)
        r = c.put(
            "/api/settings",
            json={"youtube_enabled": True, "youtube_channels": ["UCtestchannel00000000001"]},
        )
        assert r.status_code == 422
        assert c.get("/api/settings").json()["youtube_enabled"] is False


def test_disconnect_and_reset_clear_media_secrets(make_client, tmp_path):
    with make_client() as c:
        configure_base(
            c,
            spotify_enabled=True,
            spotify_client_id=SPOTIFY_CLIENT_ID,
            youtube_enabled=True,
            youtube_channels=["UCtestchannel00000000001"],
            youtube_api_key=YOUTUBE_KEY,
            netflix_enabled=True,
            tmdb_api_key=TMDB_KEY,
        )
        SecretsStore(tmp_path / "secrets.json").update(
            spotify=SpotifyTokens(access_token="a", refresh_token="r", expires_at=9e12)
        )
        assert c.post("/api/spotify/disconnect").json()["settings"]["spotify_connected"] is False
        assert c.post("/api/youtube/disconnect").json()["settings"]["youtube_api_key_set"] is False
        assert c.post("/api/netflix/disconnect").json()["settings"]["tmdb_api_key_set"] is False
        # Re-add keys then full reset.
        c.put(
            "/api/settings",
            json={
                "youtube_enabled": True,
                "youtube_channels": ["UCtestchannel00000000001"],
                "youtube_api_key": YOUTUBE_KEY,
                "netflix_enabled": True,
                "tmdb_api_key": TMDB_KEY,
            },
        )
        assert (tmp_path / "secrets.json").exists()
        c.post("/api/reset", json={"confirm": "RESET"})
        assert not (tmp_path / "secrets.json").exists()
        assert not (tmp_path / "settings.json").exists()


def test_media_panels_in_portrait_and_landscape_markup(make_client):
    with make_client() as c:
        configure_base(
            c,
            orientation="portrait",
            youtube_enabled=True,
            youtube_channels=["UCtestchannel00000000001"],
            youtube_api_key=YOUTUBE_KEY,
            netflix_enabled=True,
            tmdb_api_key=TMDB_KEY,
            spotify_enabled=True,
            spotify_client_id=SPOTIFY_CLIENT_ID,
        )
        page = c.get("/").text
        assert 'class="mirror portrait has-media"' in page
        assert "spotify-panel" in page and "youtube-panel" in page and "netflix-panel" in page
        c.put("/api/settings", json={"orientation": "landscape"})
        assert 'class="mirror landscape has-media"' in c.get("/").text
