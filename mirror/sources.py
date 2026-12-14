"""Data sources: Open-Meteo geocoding and forecast, RSS/Atom feeds, and stock quotes.

Each fetch function takes an ``httpx.AsyncClient`` so tests can swap in a mock
transport. Parsing is separated from fetching so it can be tested on fixtures.
"""

from __future__ import annotations

import asyncio
import html
import re
from datetime import datetime, timezone
from typing import Any

import feedparser
import httpx

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
QUOTE_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"

OPEN_METEO_ATTRIBUTION = "Weather data by Open-Meteo.com"
OPEN_METEO_URL = "https://open-meteo.com/"

USER_AGENT = "magic-mirror-py/0.1 (+https://github.com/; personal smart mirror)"

MAX_HEADLINES_PER_FEED = 12
MAX_HEADLINES_TOTAL = 40

# WMO weather interpretation codes, as used by Open-Meteo.
WMO_CODES: dict[int, str] = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Rime fog",
    51: "Light drizzle",
    53: "Drizzle",
    55: "Heavy drizzle",
    56: "Freezing drizzle",
    57: "Freezing drizzle",
    61: "Light rain",
    63: "Rain",
    65: "Heavy rain",
    66: "Freezing rain",
    67: "Freezing rain",
    71: "Light snow",
    73: "Snow",
    75: "Heavy snow",
    77: "Snow grains",
    80: "Light showers",
    81: "Showers",
    82: "Violent showers",
    85: "Snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with hail",
    99: "Thunderstorm with hail",
}


def describe_weather(code: Any) -> str:
    try:
        return WMO_CODES.get(int(code), "Unknown")
    except (TypeError, ValueError):
        return "Unknown"


# ---------------------------------------------------------------- geocoding


def parse_geocode(payload: dict[str, Any]) -> list[dict[str, Any]]:
    results = payload.get("results") or []
    out = []
    for r in results:
        if not isinstance(r, dict) or "latitude" not in r or "longitude" not in r:
            continue
        out.append(
            {
                "id": r.get("id"),
                "name": r.get("name", ""),
                "latitude": r["latitude"],
                "longitude": r["longitude"],
                "timezone": r.get("timezone") or "auto",
                "country": r.get("country", ""),
                "country_code": (r.get("country_code") or "").upper(),
                "admin1": r.get("admin1", ""),
                "admin2": r.get("admin2", ""),
                "postcodes": r.get("postcodes") or [],
            }
        )
    for item in out:
        parts = [item["name"]]
        if item["admin1"] and item["admin1"] != item["name"]:
            parts.append(item["admin1"])
        if item["country"]:
            parts.append(item["country"])
        item["label"] = ", ".join(parts)
    return out


def is_postal_code(query: str) -> bool:
    q = query.strip()
    return bool(re.fullmatch(r"\d{4,10}", q)) or bool(re.fullmatch(r"[A-Za-z]\d[A-Za-z][ -]?\d[A-Za-z]\d", q))


async def geocode(client: httpx.AsyncClient, query: str, count: int = 8) -> list[dict[str, Any]]:
    """Look up a city name or postal code. Open-Meteo matches both on the same endpoint.

    For a postal code that returns nothing, retry with the first three characters,
    which is how Open-Meteo documents partial postal matching.
    """
    q = query.strip()
    if len(q) < 2:
        return []
    params = {"name": q, "count": count, "language": "en", "format": "json"}
    resp = await client.get(GEOCODE_URL, params=params)
    resp.raise_for_status()
    results = parse_geocode(resp.json())
    if not results and is_postal_code(q) and len(q) > 3:
        params["name"] = q[:3]
        resp = await client.get(GEOCODE_URL, params=params)
        resp.raise_for_status()
        results = parse_geocode(resp.json())
    return results


# ---------------------------------------------------------------- weather


def parse_forecast(payload: dict[str, Any], unit: str) -> dict[str, Any]:
    current = payload.get("current") or {}
    daily = payload.get("daily") or {}
    days = []
    times = daily.get("time") or []
    for i, day in enumerate(times):
        days.append(
            {
                "date": day,
                "code": _at(daily.get("weather_code"), i),
                "summary": describe_weather(_at(daily.get("weather_code"), i)),
                "high": _at(daily.get("temperature_2m_max"), i),
                "low": _at(daily.get("temperature_2m_min"), i),
                "precip_probability": _at(daily.get("precipitation_probability_max"), i),
            }
        )
    code = current.get("weather_code")
    return {
        "unit": unit,
        "temperature_symbol": "°F" if unit == "fahrenheit" else "°C",
        "wind_symbol": "mph" if unit == "fahrenheit" else "km/h",
        "timezone": payload.get("timezone"),
        "current": {
            "time": current.get("time"),
            "temperature": current.get("temperature_2m"),
            "apparent": current.get("apparent_temperature"),
            "humidity": current.get("relative_humidity_2m"),
            "wind": current.get("wind_speed_10m"),
            "is_day": bool(current.get("is_day", 1)),
            "code": code,
            "summary": describe_weather(code),
        },
        "daily": days[:5],
        "attribution": OPEN_METEO_ATTRIBUTION,
        "attribution_url": OPEN_METEO_URL,
    }


def _at(seq: Any, i: int) -> Any:
    if isinstance(seq, list) and i < len(seq):
        return seq[i]
    return None


async def fetch_weather(
    client: httpx.AsyncClient, latitude: float, longitude: float, timezone_name: str, unit: str
) -> dict[str, Any]:
    params = {
        "latitude": latitude,
        "longitude": longitude,
        "timezone": timezone_name or "auto",
        "temperature_unit": unit,
        "wind_speed_unit": "mph" if unit == "fahrenheit" else "kmh",
        "forecast_days": 5,
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code,is_day",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
    }
    resp = await client.get(FORECAST_URL, params=params)
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("error"):
        raise RuntimeError(str(payload.get("reason") or "Open-Meteo returned an error"))
    return parse_forecast(payload, unit)


# ---------------------------------------------------------------- news

_TAG_RE = re.compile(r"<[^>]+>")


def clean_text(value: Any) -> str:
    text = html.unescape(_TAG_RE.sub("", str(value or "")))
    return re.sub(r"\s+", " ", text).strip()


def parse_feed(content: bytes | str, source_url: str) -> dict[str, Any]:
    parsed = feedparser.parse(content)
    title = clean_text(parsed.feed.get("title")) if getattr(parsed, "feed", None) else ""
    entries = []
    for entry in parsed.entries[:MAX_HEADLINES_PER_FEED]:
        headline = clean_text(entry.get("title"))
        if not headline:
            continue
        published = None
        for key in ("published_parsed", "updated_parsed"):
            t = entry.get(key)
            if t:
                published = datetime(*t[:6], tzinfo=timezone.utc).isoformat()
                break
        entries.append({"title": headline[:300], "published": published})
    if not entries and parsed.bozo and not parsed.entries:
        raise ValueError(f"Could not read feed {source_url}")
    return {"source": title or source_url, "url": source_url, "entries": entries}


async def fetch_news(client: httpx.AsyncClient, feeds: list[str]) -> dict[str, Any]:
    """Fetch every feed. A feed that fails is reported but does not sink the others."""

    async def one(url: str) -> dict[str, Any]:
        resp = await client.get(url, headers={"User-Agent": USER_AGENT}, follow_redirects=True)
        resp.raise_for_status()
        return parse_feed(resp.content, url)

    results = await asyncio.gather(*(one(u) for u in feeds), return_exceptions=True)
    headlines: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for url, res in zip(feeds, results):
        if isinstance(res, BaseException):
            errors.append({"url": url, "error": type(res).__name__})
            continue
        sources.append({"source": res["source"], "url": url, "count": len(res["entries"])})
        for e in res["entries"]:
            headlines.append({"title": e["title"], "source": res["source"], "published": e["published"]})
    if feeds and not sources:
        raise RuntimeError("Every feed failed: " + ", ".join(e["url"] for e in errors))
    # Interleave nothing; keep feed order, which the owner controls, and cap the total.
    return {"headlines": headlines[:MAX_HEADLINES_TOTAL], "sources": sources, "errors": errors}


# ---------------------------------------------------------------- stocks


def parse_quote(payload: dict[str, Any], symbol: str) -> dict[str, Any]:
    chart = payload.get("chart") or {}
    if chart.get("error"):
        raise ValueError(f"Quote error for {symbol}: {chart['error']}")
    results = chart.get("result") or []
    if not results:
        raise ValueError(f"No quote for {symbol}")
    meta = results[0].get("meta") or {}
    price = meta.get("regularMarketPrice")
    prev = meta.get("chartPreviousClose", meta.get("previousClose"))
    if price is None:
        raise ValueError(f"No price for {symbol}")
    change = None
    change_pct = None
    if isinstance(prev, (int, float)) and prev:
        change = round(float(price) - float(prev), 4)
        change_pct = round(change / float(prev) * 100.0, 2)
    return {
        "symbol": meta.get("symbol") or symbol,
        "name": meta.get("shortName") or meta.get("longName") or "",
        "price": float(price),
        "previous_close": float(prev) if isinstance(prev, (int, float)) else None,
        "change": change,
        "change_percent": change_pct,
        "currency": meta.get("currency") or "",
        "market_time": meta.get("regularMarketTime"),
    }


async def fetch_stocks(client: httpx.AsyncClient, symbols: list[str]) -> dict[str, Any]:
    """Fetch quotes one symbol at a time. Symbols that fail are listed; the rest still show."""

    async def one(sym: str) -> dict[str, Any]:
        resp = await client.get(
            QUOTE_URL.format(symbol=sym),
            params={"interval": "1d", "range": "1d"},
            headers={"User-Agent": "Mozilla/5.0 " + USER_AGENT},
        )
        resp.raise_for_status()
        return parse_quote(resp.json(), sym)

    results = await asyncio.gather(*(one(s) for s in symbols), return_exceptions=True)
    quotes = []
    errors = []
    for sym, res in zip(symbols, results):
        if isinstance(res, BaseException):
            errors.append({"symbol": sym, "error": type(res).__name__})
        else:
            quotes.append(res)
    if symbols and not quotes:
        raise RuntimeError("Every quote failed: " + ", ".join(e["symbol"] for e in errors))
    return {"quotes": quotes, "errors": errors}
