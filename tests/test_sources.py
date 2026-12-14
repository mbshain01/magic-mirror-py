import asyncio

import httpx
import pytest

from mirror import sources
from tests.conftest import load_fixture


def run(coro):
    return asyncio.run(coro)


def client_for(upstream):
    return httpx.AsyncClient(transport=upstream.transport)


def test_parse_geocode_builds_labels_and_skips_incomplete_rows():
    payload = load_fixture("geocode_portland.json")
    payload["results"].append({"name": "No coords"})
    results = sources.parse_geocode(payload)
    assert len(results) == 2
    assert results[0]["label"] == "Portland, Oregon, United States"
    assert results[0]["country_code"] == "US"
    assert results[0]["timezone"] == "America/Los_Angeles"
    assert sources.parse_geocode({}) == []


def test_geocode_city_and_postal_code_fallback(upstream):
    async def scenario():
        async with client_for(upstream) as c:
            city = await sources.geocode(c, "Portland")
            postal = await sources.geocode(c, "97201")  # fixture returns nothing for 97201, then 972 matches
            none = await sources.geocode(c, "zzzz")
            short = await sources.geocode(c, "x")
            return city, postal, none, short

    city, postal, none, short = run(scenario())
    assert [r["name"] for r in city] == ["Portland", "Portland"]
    assert postal and postal[0]["name"] == "Portland"
    assert none == []
    assert short == []
    assert any("name=972&" in u or u.endswith("name=972") or "name=972" in u for u in upstream.calls)


def test_postal_code_detection():
    assert sources.is_postal_code("97201")
    assert sources.is_postal_code("10115")
    assert sources.is_postal_code("K1A 0B1")
    assert not sources.is_postal_code("Portland")


def test_parse_forecast_current_and_daily():
    w = sources.parse_forecast(load_fixture("forecast.json"), "fahrenheit")
    assert w["current"]["temperature"] == 41.2
    assert w["current"]["summary"] == "Light rain"
    assert w["current"]["is_day"] is False
    assert w["temperature_symbol"] == "°F" and w["wind_symbol"] == "mph"
    assert len(w["daily"]) == 5
    assert w["daily"][0]["high"] == 46.1 and w["daily"][2]["summary"] == "Clear sky"
    assert w["attribution"] == "Weather data by Open-Meteo.com"
    assert w["attribution_url"] == "https://open-meteo.com/"
    c = sources.parse_forecast(load_fixture("forecast.json"), "celsius")
    assert c["temperature_symbol"] == "°C" and c["wind_symbol"] == "km/h"


def test_fetch_weather_sends_units(upstream):
    async def scenario():
        async with client_for(upstream) as c:
            return await sources.fetch_weather(c, 45.5, -122.7, "America/Los_Angeles", "celsius")

    w = run(scenario())
    assert upstream.forecast_unit_seen == ["celsius"]
    assert "wind_speed_unit=kmh" in upstream.calls[-1]
    assert "timezone=America%2FLos_Angeles" in upstream.calls[-1]
    assert w["unit"] == "celsius"


def test_describe_weather_handles_unknown_codes():
    assert sources.describe_weather(0) == "Clear sky"
    assert sources.describe_weather(1234) == "Unknown"
    assert sources.describe_weather(None) == "Unknown"


def test_parse_rss_and_atom_feeds_clean_markup():
    rss = sources.parse_feed(load_fixture("feed_rss.xml"), "https://feeds.example/rss.xml")
    assert rss["source"] == "Example News"
    titles = [e["title"] for e in rss["entries"]]
    assert titles[0] == "Council approves new bridge & bike lane"
    assert titles[1] == "Storm warning issued for the coast"
    assert rss["entries"][0]["published"].startswith("2026-12-13T18:00:00")
    assert rss["entries"][2]["published"] is None
    atom = sources.parse_feed(load_fixture("feed_atom.xml"), "https://feeds.example/atom.xml")
    assert atom["source"] == "Example Atom"
    assert [e["title"] for e in atom["entries"]] == ["Atom headline one", "Atom headline two"]


def test_parse_feed_rejects_garbage():
    with pytest.raises(ValueError):
        sources.parse_feed("this is not xml or a feed", "https://feeds.example/junk")


def test_fetch_news_keeps_working_feeds_when_one_fails(upstream):
    async def scenario():
        async with client_for(upstream) as c:
            return await sources.fetch_news(
                c, ["https://feeds.example/rss.xml", "https://feeds.example/broken.xml", "https://feeds.example/atom.xml"]
            )

    news = run(scenario())
    assert len(news["sources"]) == 2
    assert news["errors"] == [{"url": "https://feeds.example/broken.xml", "error": "HTTPStatusError"}]
    assert len(news["headlines"]) == 5
    assert news["headlines"][0]["source"] == "Example News"


def test_fetch_news_raises_when_every_feed_fails(upstream):
    upstream.fail.add("feed")

    async def scenario():
        async with client_for(upstream) as c:
            return await sources.fetch_news(c, ["https://feeds.example/rss.xml"])

    with pytest.raises(RuntimeError):
        run(scenario())


def test_parse_quote_price_and_change():
    q = sources.parse_quote(load_fixture("quote.json"), "AAPL")
    assert q["symbol"] == "AAPL"
    assert q["price"] == 248.13
    assert q["change"] == pytest.approx(2.63)
    assert q["change_percent"] == pytest.approx(1.07)
    assert q["currency"] == "USD"
    with pytest.raises(ValueError):
        sources.parse_quote({"chart": {"result": None, "error": {"code": "Not Found"}}}, "NOPE")
    with pytest.raises(ValueError):
        sources.parse_quote({"chart": {"result": [{"meta": {"symbol": "X"}}]}}, "X")


def test_fetch_stocks_skips_bad_symbols(upstream):
    async def scenario():
        async with client_for(upstream) as c:
            return await sources.fetch_stocks(c, ["AAPL", "NOPE", "MSFT"])

    out = run(scenario())
    assert [q["symbol"] for q in out["quotes"]] == ["AAPL", "MSFT"]
    assert out["errors"][0]["symbol"] == "NOPE"


def test_fetch_stocks_raises_when_all_fail(upstream):
    upstream.fail.add("quote")

    async def scenario():
        async with client_for(upstream) as c:
            return await sources.fetch_stocks(c, ["AAPL"])

    with pytest.raises(RuntimeError):
        run(scenario())
