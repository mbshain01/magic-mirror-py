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
    """Mock transport standing in for Open-Meteo, feeds, and Yahoo. Records calls and can be told to fail."""

    def __init__(self):
        self.calls: list[str] = []
        self.fail: set[str] = set()  # any of "geocode", "forecast", "feed", "quote"
        self.forecast_unit_seen: list[str] = []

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
