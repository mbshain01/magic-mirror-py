"""FastAPI application: the kiosk pages and the JSON API behind them.

Routes
------
GET  /                 dashboard, or a redirect to /setup on first run
GET  /setup            first-run and settings page (also reachable from a phone on the LAN)
GET  /api/state        settings plus the current weather, news, and quotes, each with a stale flag
GET  /api/settings     current settings
PUT  /api/settings     partial update; a newly chosen place sets default units and clock format
POST /api/reset        delete settings and cached data; the next load shows first-run setup
GET  /api/geocode?q=   Open-Meteo place search
GET  /api/hints        the Pi's timezone and locale, shown as a hint only
GET  /healthz          liveness for the kiosk launcher
"""

from __future__ import annotations

import hashlib
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import __version__, display, sources
from .cache import RefreshCache
from .settings import Settings, SettingsError, SettingsStore

BASE_DIR = Path(__file__).resolve().parent


def default_data_dir() -> Path:
    """Resolved at call time so ``MIRROR_DATA_DIR`` set by the launcher is honored."""
    return Path(os.environ.get("MIRROR_DATA_DIR") or (Path.home() / ".local" / "share" / "magic-mirror"))

WEATHER_TTL = float(os.environ.get("MIRROR_WEATHER_TTL", 15 * 60))
NEWS_TTL = float(os.environ.get("MIRROR_NEWS_TTL", 10 * 60))
STOCKS_TTL = float(os.environ.get("MIRROR_STOCKS_TTL", 2 * 60))
RETRY_SECONDS = float(os.environ.get("MIRROR_RETRY_SECONDS", 60))
HTTP_TIMEOUT = float(os.environ.get("MIRROR_HTTP_TIMEOUT", 12))


def _key(*parts: Any) -> str:
    return hashlib.sha1(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:16]


def create_app(data_dir: Path | str | None = None, transport: httpx.AsyncBaseTransport | None = None,
               clock=None) -> FastAPI:
    data_path = Path(data_dir) if data_dir else default_data_dir()
    store = SettingsStore(data_path / "settings.json")
    cache_kwargs: dict[str, Any] = {"retry_seconds": RETRY_SECONDS, "disk_dir": data_path / "cache"}
    if clock is not None:
        cache_kwargs["clock"] = clock
    weather_cache = RefreshCache(WEATHER_TTL, **cache_kwargs)
    news_cache = RefreshCache(NEWS_TTL, **cache_kwargs)
    stocks_cache = RefreshCache(STOCKS_TTL, **cache_kwargs)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.client = httpx.AsyncClient(
            timeout=HTTP_TIMEOUT,
            transport=transport,
            headers={"User-Agent": sources.USER_AGENT},
        )
        try:
            yield
        finally:
            await app.state.client.aclose()

    app = FastAPI(title="Magic Mirror", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.store = store
    app.state.data_dir = data_path
    app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
    templates = Jinja2Templates(directory=BASE_DIR / "templates")

    # ------------------------------------------------------------ pages

    @app.get("/", response_class=HTMLResponse)
    async def dashboard(request: Request):
        settings = store.load()
        if not settings.configured:
            return RedirectResponse("/setup", status_code=303)
        return templates.TemplateResponse(
            request, "dashboard.html", {"settings": settings.to_dict(), "version": __version__}
        )

    @app.get("/setup", response_class=HTMLResponse)
    async def setup_page(request: Request):
        settings = store.load()
        return templates.TemplateResponse(
            request,
            "setup.html",
            {"settings": settings.to_dict(), "hints": display.local_hints(), "version": __version__},
        )

    @app.get("/healthz")
    async def healthz():
        return {"ok": True, "version": __version__}

    # ------------------------------------------------------------ settings

    @app.get("/api/settings")
    async def get_settings():
        return store.load().to_dict()

    @app.put("/api/settings")
    async def put_settings(request: Request):
        try:
            payload = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Body must be JSON.") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Body must be a JSON object.")
        current = store.load()
        try:
            updated = current.apply_update(payload)
        except SettingsError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        store.save(updated)
        result: dict[str, Any] = {"settings": updated.to_dict()}
        if updated.rotation != current.rotation or "rotation" in payload:
            result["rotation"] = display.apply_rotation(updated.rotation)
        return result

    @app.post("/api/reset")
    async def reset(request: Request):
        try:
            payload = await request.json()
        except ValueError:
            payload = {}
        if not isinstance(payload, dict) or payload.get("confirm") != "RESET":
            raise HTTPException(status_code=400, detail='Send {"confirm": "RESET"} to reset the mirror.')
        store.reset()
        weather_cache.forget_all()
        news_cache.forget_all()
        stocks_cache.forget_all()
        return {"ok": True, "settings": Settings().to_dict()}

    @app.get("/api/hints")
    async def hints():
        return display.local_hints()

    @app.get("/api/geocode")
    async def geocode(q: str = Query("", max_length=100)):
        try:
            results = await sources.geocode(request_client(app), q)
        except httpx.HTTPError as exc:
            raise HTTPException(status_code=502, detail=f"Place search failed: {type(exc).__name__}") from exc
        return {"query": q, "results": results}

    # ------------------------------------------------------------ state

    @app.get("/api/state")
    async def state(force: bool = False):
        settings = store.load()
        client = request_client(app)
        out: dict[str, Any] = {"settings": settings.to_dict(), "weather": None, "news": None, "stocks": None}
        if settings.location is not None:
            loc = settings.location
            unit = settings.temperature_unit
            out["weather"] = await weather_cache.get(
                "weather-" + _key(loc.latitude, loc.longitude, loc.timezone, unit),
                lambda: sources.fetch_weather(client, loc.latitude, loc.longitude, loc.timezone, unit),
                force=force,
            )
        if settings.feeds:
            out["news"] = await news_cache.get(
                "news-" + _key(settings.feeds),
                lambda: sources.fetch_news(client, settings.feeds),
                force=force,
            )
        if settings.symbols:
            out["stocks"] = await stocks_cache.get(
                "stocks-" + _key(settings.symbols),
                lambda: sources.fetch_stocks(client, settings.symbols),
                force=force,
            )
        return JSONResponse(out, headers={"Cache-Control": "no-store"})

    return app


def request_client(app: FastAPI) -> httpx.AsyncClient:
    return app.state.client


app = create_app()
