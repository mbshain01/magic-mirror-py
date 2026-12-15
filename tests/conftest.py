import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def load_fixture(name: str):
    text = (FIXTURES / name).read_text(encoding="utf-8")
    return json.loads(text) if name.endswith(".json") else text


class FakeClock:
    def __init__(self, start: float = 1_000_000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeUpstream:
    """Mock transport for Open-Meteo, feeds, Yahoo, Spotify, YouTube, and TMDB."""

    def __init__(self):
        self.calls: list[str] = []
        self.fail: set[str] = set()  # geocode, forecast, feed, quote, spotify, youtube, tmdb, spotify_token
        self.forecast_unit_seen: list[str] = []
        self.spotify_now_empty = False
        self.spotify_status = 200
        self.spotify_retry_after = "2"
        self.youtube_quota = False
        self.seen_api_keys: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        path = request.url.path
        self.calls.append(str(request.url))
        if host == "geocoding-api.open-meteo.com":
            if "geocode" in self.fail:
                return httpx.Response(503)
            name = request.url.params.get("name", "")
            if name.lower().startswith("port"):
                return httpx.Response(200, json=load_fixture("geocode_portland.json"))
            if name.lower().startswith("ber"):
                return httpx.Response(200, json=load_fixture("geocode_berlin.json"))
            if name == "972":
                return httpx.Response(200, json=load_fixture("geocode_portland.json"))
            return httpx.Response(200, json={"generationtime_ms": 0.1})
        if host == "api.open-meteo.com":
            if "forecast" in self.fail:
                return httpx.Response(500)
            self.forecast_unit_seen.append(request.url.params.get("temperature_unit", ""))
            return httpx.Response(200, json=load_fixture("forecast.json"))
        if host == "feeds.example":
            if "feed" in self.fail or path == "/broken.xml":
                return httpx.Response(404)
            if path == "/atom.xml":
                return httpx.Response(200, text=load_fixture("feed_atom.xml"))
            return httpx.Response(200, text=load_fixture("feed_rss.xml"))
        if host == "query1.finance.yahoo.com":
            if "quote" in self.fail:
                return httpx.Response(429)
            symbol = path.rsplit("/", 1)[-1]
            if symbol == "NOPE":
                return httpx.Response(200, json={"chart": {"result": None, "error": {"code": "Not Found"}}})
            data = load_fixture("quote.json")
            data["chart"]["result"][0]["meta"]["symbol"] = symbol
            return httpx.Response(200, json=data)
        if host == "accounts.spotify.com":
            if path.endswith("/api/token"):
                if "spotify_token" in self.fail:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                return httpx.Response(
                    200,
                    json={
                        "access_token": "access-from-refresh",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                        "refresh_token": "refresh-keep",
                        "scope": "user-read-currently-playing",
                    },
                )
            return httpx.Response(404)
        if host == "api.spotify.com":
            if "spotify" in self.fail or self.spotify_status >= 400:
                status = self.spotify_status if self.spotify_status >= 400 else 500
                headers = {}
                body: dict = {"error": {"status": status, "message": "fail"}}
                if status == 429:
                    headers["Retry-After"] = self.spotify_retry_after
                    body["error"]["reason"] = "rate_limit"
                if status == 403:
                    body = {"error": {"status": 403, "message": "Forbidden", "reason": "FORBIDDEN"}}
                return httpx.Response(status, json=body, headers=headers)
            if self.spotify_now_empty:
                return httpx.Response(204)
            return httpx.Response(200, json=load_fixture("spotify_now.json"))
        if host == "www.googleapis.com" and path.startswith("/youtube/v3/"):
            key = request.url.params.get("key", "")
            self.seen_api_keys.append(key)
            if "youtube" in self.fail or self.youtube_quota:
                return httpx.Response(
                    403,
                    json={"error": {"code": 403, "message": "quota", "errors": [{"reason": "quotaExceeded"}]}},
                )
            if path.endswith("/channels"):
                return httpx.Response(200, json=load_fixture("youtube_channels.json"))
            if path.endswith("/playlistItems"):
                return httpx.Response(200, json=load_fixture("youtube_playlist.json"))
            if "search" in path:
                # Phase 5 must not call search.list on the normal refresh path.
                return httpx.Response(500, json={"error": {"message": "search.list must not be used"}})
            return httpx.Response(404)
        if host == "api.themoviedb.org":
            if "tmdb" in self.fail:
                return httpx.Response(401, json={"status_code": 7, "status_message": "Invalid API key"})
            if path.endswith("/discover/movie"):
                return httpx.Response(200, json=load_fixture("tmdb_discover_movie.json"))
            if path.endswith("/discover/tv"):
                return httpx.Response(200, json=load_fixture("tmdb_discover_tv.json"))
            return httpx.Response(404)
        return httpx.Response(404)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)


@pytest.fixture
def upstream() -> FakeUpstream:
    return FakeUpstream()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


PORTLAND = {
    "name": "Portland",
    "latitude": 45.52345,
    "longitude": -122.67621,
    "timezone": "America/Los_Angeles",
    "country": "United States",
    "country_code": "US",
    "admin1": "Oregon",
}

BERLIN = {
    "name": "Berlin",
    "latitude": 52.52437,
    "longitude": 13.41053,
    "timezone": "Europe/Berlin",
    "country": "Germany",
    "country_code": "DE",
    "admin1": "State of Berlin",
}
