"""FastAPI application: the kiosk pages and the JSON API behind them.

Routes
------
GET  /                 dashboard, or a redirect to /setup on first run
GET  /setup            first-run and settings page (also reachable from a phone on the LAN)
GET  /api/state        settings plus weather, news, quotes, and optional media widgets
GET  /api/settings     current settings (secrets never included; only *_set / connected flags)
PUT  /api/settings     partial update; media API keys in the body are stored in secrets.json
POST /api/reset        delete settings, secrets, and cached data
GET  /api/geocode?q=   Open-Meteo place search
GET  /api/hints        the Pi's timezone and locale, shown as a hint only
GET  /api/spotify/connect     start Spotify PKCE on loopback (mirror browser)
GET  /callback/spotify        Spotify redirect target (127.0.0.1 only)
POST /api/spotify/disconnect  clear Spotify tokens
POST /api/youtube/disconnect  clear YouTube API key
POST /api/netflix/disconnect  clear TMDB API key
GET  /healthz          liveness for the kiosk launcher
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets as pysecrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import __version__, display, media, sources
from .cache import RefreshCache
from .secrets import SecretsStore, SpotifyTokens
from .settings import Settings, SettingsError, SettingsStore

BASE_DIR = Path(__file__).resolve().parent


def default_data_dir() -> Path:
    """Resolved at call time so ``MIRROR_DATA_DIR`` set by the launcher is honored."""
    return Path(os.environ.get("MIRROR_DATA_DIR") or (Path.home() / ".local" / "share" / "magic-mirror"))

WEATHER_TTL = float(os.environ.get("MIRROR_WEATHER_TTL", 15 * 60))
NEWS_TTL = float(os.environ.get("MIRROR_NEWS_TTL", 10 * 60))
STOCKS_TTL = float(os.environ.get("MIRROR_STOCKS_TTL", 2 * 60))
SPOTIFY_TTL = float(os.environ.get("MIRROR_SPOTIFY_TTL", 20))
YOUTUBE_TTL = float(os.environ.get("MIRROR_YOUTUBE_TTL", 30 * 60))
NETFLIX_TTL = float(os.environ.get("MIRROR_NETFLIX_TTL", 6 * 60 * 60))
RETRY_SECONDS = float(os.environ.get("MIRROR_RETRY_SECONDS", 60))
HTTP_TIMEOUT = float(os.environ.get("MIRROR_HTTP_TIMEOUT", 12))


def _key(*parts: Any) -> str:
    return hashlib.sha1(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:16]


def _public_settings(settings: Settings, secrets_store: SecretsStore) -> dict[str, Any]:
    """Settings for the client. Secrets are never included — only presence flags."""
    data = settings.to_dict()
    sec = secrets_store.load()
    data["spotify_connected"] = sec.spotify_connected
    data["youtube_api_key_set"] = sec.youtube_api_key_set
    data["tmdb_api_key_set"] = sec.tmdb_api_key_set
    return data


def create_app(data_dir: Path | str | None = None, transport: httpx.AsyncBaseTransport | None = None,
               clock=None) -> FastAPI:
    data_path = Path(data_dir) if data_dir else default_data_dir()
    store = SettingsStore(data_path / "settings.json")
    secrets_store = SecretsStore(data_path / "secrets.json")
    cache_kwargs: dict[str, Any] = {"retry_seconds": RETRY_SECONDS, "disk_dir": data_path / "cache"}
    if clock is not None:
        cache_kwargs["clock"] = clock
    weather_cache = RefreshCache(WEATHER_TTL, **cache_kwargs)
    news_cache = RefreshCache(NEWS_TTL, **cache_kwargs)
    stocks_cache = RefreshCache(STOCKS_TTL, **cache_kwargs)
    spotify_cache = RefreshCache(SPOTIFY_TTL, **{**cache_kwargs, "disk_dir": None})  # now-playing is ephemeral
    youtube_cache = RefreshCache(YOUTUBE_TTL, **cache_kwargs)
    netflix_cache = RefreshCache(NETFLIX_TTL, **cache_kwargs)
    # Spotify 429 / quota: pause polling until this monotonic deadline.
    spotify_pause_until = {"at": 0.0}

    def now() -> float:
        return clock() if clock is not None else time.time()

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
    app.state.secrets = secrets_store
    app.state.data_dir = data_path
    app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
    templates = Jinja2Templates(directory=BASE_DIR / "templates")

    def spotify_redirect_uri(request: Request) -> str:
        """Spotify only allows loopback HTTP redirects. Phone LAN IPs are rejected."""
        port = request.url.port or int(os.environ.get("MIRROR_PORT", "8080"))
        return f"http://127.0.0.1:{port}/callback/spotify"

    # ------------------------------------------------------------ pages

    @app.get("/", response_class=HTMLResponse)
    async def dashboard(request: Request):
        settings = store.load()
        if not settings.configured:
            return RedirectResponse("/setup", status_code=303)
        return templates.TemplateResponse(
            request,
            "dashboard.html",
            {"settings": _public_settings(settings, secrets_store), "version": __version__},
        )

    @app.get("/setup", response_class=HTMLResponse)
    async def setup_page(request: Request):
        settings = store.load()
        return templates.TemplateResponse(
            request,
            "setup.html",
            {
                "settings": _public_settings(settings, secrets_store),
                "hints": display.local_hints(),
                "version": __version__,
                "spotify_redirect_uri": spotify_redirect_uri(request),
            },
        )

    @app.get("/healthz")
    async def healthz():
        return {"ok": True, "version": __version__}

    # ------------------------------------------------------------ settings

    @app.get("/api/settings")
    async def get_settings():
        return _public_settings(store.load(), secrets_store)

    @app.put("/api/settings")
    async def put_settings(request: Request):
        try:
            payload = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Body must be JSON.") from exc
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Body must be a JSON object.")

        # Pull secret fields out before settings validation. Never persist them in settings.json.
        youtube_key = payload.pop("youtube_api_key", None)
        tmdb_key = payload.pop("tmdb_api_key", None)
        # Presence flags from a previous GET must not be treated as settings fields.
        for flag in ("spotify_connected", "youtube_api_key_set", "tmdb_api_key_set", "any_media_enabled", "configured"):
            payload.pop(flag, None)

        current = store.load()
        try:
            updated = current.apply_update(payload)
        except SettingsError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if updated.spotify_enabled and not updated.spotify_client_id:
            raise HTTPException(
                status_code=422,
                detail="Enter your Spotify client ID before enabling the Spotify widget.",
            )
        if updated.youtube_enabled and not updated.youtube_channels:
            raise HTTPException(
                status_code=422,
                detail="Add at least one YouTube channel ID or @handle before enabling YouTube.",
            )

        sec = secrets_store.load()
        will_have_youtube_key = bool(
            (isinstance(youtube_key, str) and youtube_key.strip()) or sec.youtube_api_key_set
        )
        will_have_tmdb_key = bool(
            (isinstance(tmdb_key, str) and tmdb_key.strip()) or sec.tmdb_api_key_set
        )
        if updated.youtube_enabled and not will_have_youtube_key:
            raise HTTPException(
                status_code=422,
                detail="Paste a YouTube Data API key before enabling the YouTube widget.",
            )
        if updated.netflix_enabled and not will_have_tmdb_key:
            raise HTTPException(
                status_code=422,
                detail="Paste a TMDB API key before enabling the Netflix availability list.",
            )

        secret_changes: dict[str, Any] = {}
        if isinstance(youtube_key, str) and youtube_key.strip():
            secret_changes["youtube_api_key"] = youtube_key.strip()
        if isinstance(tmdb_key, str) and tmdb_key.strip():
            secret_changes["tmdb_api_key"] = tmdb_key.strip()
        if secret_changes:
            secrets_store.update(**secret_changes)

        store.save(updated)

        # Drop media caches when configuration that affects them changes.
        if "youtube_channels" in payload or "youtube_enabled" in payload:
            youtube_cache.forget_all()
        if "netflix_region" in payload or "netflix_enabled" in payload:
            netflix_cache.forget_all()
        if "spotify_enabled" in payload or "spotify_client_id" in payload:
            spotify_cache.forget_all()

        result: dict[str, Any] = {"settings": _public_settings(updated, secrets_store)}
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
        secrets_store.reset()
        weather_cache.forget_all()
        news_cache.forget_all()
        stocks_cache.forget_all()
        spotify_cache.forget_all()
        youtube_cache.forget_all()
        netflix_cache.forget_all()
        spotify_pause_until["at"] = 0.0
        return {"ok": True, "settings": _public_settings(Settings(), secrets_store)}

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

    # ------------------------------------------------------------ Spotify OAuth (PKCE, loopback)

    @app.get("/api/spotify/connect")
    async def spotify_connect(request: Request):
        settings = store.load()
        if not settings.spotify_client_id:
            raise HTTPException(status_code=400, detail="Save a Spotify client ID first.")
        verifier, challenge = media.pkce_pair()
        state = pysecrets.token_urlsafe(24)
        secrets_store.update(spotify_pkce_verifier=verifier, spotify_pkce_state=state)
        url = media.spotify_authorize_url(
            settings.spotify_client_id, spotify_redirect_uri(request), state, challenge
        )
        return RedirectResponse(url, status_code=303)

    @app.get("/callback/spotify")
    async def spotify_callback(request: Request, code: str | None = None, state: str | None = None,
                               error: str | None = None):
        if error:
            return RedirectResponse("/setup?" + urlencode({"spotify": "error", "detail": error}), status_code=303)
        if not code or not state:
            raise HTTPException(status_code=400, detail="Missing Spotify authorization code.")
        sec = secrets_store.load()
        if not sec.spotify_pkce_state or state != sec.spotify_pkce_state:
            raise HTTPException(status_code=400, detail="Spotify login state mismatch. Start connect again.")
        if not sec.spotify_pkce_verifier:
            raise HTTPException(status_code=400, detail="Spotify login verifier missing. Start connect again.")
        settings = store.load()
        try:
            tokens = await media.spotify_exchange_code(
                request_client(app),
                client_id=settings.spotify_client_id,
                code=code,
                redirect_uri=spotify_redirect_uri(request),
                code_verifier=sec.spotify_pkce_verifier,
            )
        except media.SpotifyError as exc:
            return RedirectResponse(
                "/setup?" + urlencode({"spotify": "error", "detail": str(exc)}), status_code=303
            )
        secrets_store.update(
            spotify=SpotifyTokens(
                access_token=tokens["access_token"],
                refresh_token=tokens["refresh_token"],
                expires_at=tokens["expires_at"],
                scope=tokens["scope"],
                token_type=tokens["token_type"],
            ),
            spotify_pkce_verifier="",
            spotify_pkce_state="",
        )
        spotify_cache.forget_all()
        spotify_pause_until["at"] = 0.0
        return RedirectResponse("/setup?" + urlencode({"spotify": "connected"}), status_code=303)

    @app.post("/api/spotify/disconnect")
    async def spotify_disconnect():
        secrets_store.update(spotify=None, spotify_pkce_verifier="", spotify_pkce_state="")
        spotify_cache.forget_all()
        spotify_pause_until["at"] = 0.0
        return {"ok": True, "settings": _public_settings(store.load(), secrets_store)}

    @app.post("/api/youtube/disconnect")
    async def youtube_disconnect():
        secrets_store.update(youtube_api_key="")
        youtube_cache.forget_all()
        settings = store.load()
        if settings.youtube_enabled:
            store.save(settings.apply_update({"youtube_enabled": False}))
        return {"ok": True, "settings": _public_settings(store.load(), secrets_store)}

    @app.post("/api/netflix/disconnect")
    async def netflix_disconnect():
        secrets_store.update(tmdb_api_key="")
        netflix_cache.forget_all()
        settings = store.load()
        if settings.netflix_enabled:
            store.save(settings.apply_update({"netflix_enabled": False}))
        return {"ok": True, "settings": _public_settings(store.load(), secrets_store)}

    # ------------------------------------------------------------ state

    async def _spotify_access_token(client: httpx.AsyncClient, settings: Settings) -> str | None:
        sec = secrets_store.load()
        if not sec.spotify:
            return None
        tokens = sec.spotify
        if tokens.access_token and tokens.expires_at > now():
            return tokens.access_token
        if not tokens.refresh_token:
            return tokens.access_token or None
        refreshed = await media.spotify_refresh_token(
            client, client_id=settings.spotify_client_id, refresh_token=tokens.refresh_token
        )
        secrets_store.update(
            spotify=SpotifyTokens(
                access_token=refreshed["access_token"],
                refresh_token=refreshed["refresh_token"],
                expires_at=refreshed["expires_at"],
                scope=refreshed["scope"],
                token_type=refreshed["token_type"],
            )
        )
        return refreshed["access_token"]

    async def _fetch_spotify(client: httpx.AsyncClient, settings: Settings) -> dict[str, Any]:
        if now() < spotify_pause_until["at"]:
            raise media.SpotifyError(
                "Spotify temporarily unavailable (waiting after rate limit)",
                status=429,
                reason="paused",
                retry_after=spotify_pause_until["at"] - now(),
            )
        token = await _spotify_access_token(client, settings)
        if not token:
            return {
                "is_playing": False,
                "empty": True,
                "track": None,
                "missing_token": True,
                "attribution": media.SPOTIFY_BRAND,
                "attribution_url": media.SPOTIFY_HOME,
            }
        try:
            return await media.fetch_spotify_now_playing(client, token)
        except media.SpotifyError as exc:
            if exc.status == 401 and secrets_store.load().spotify and secrets_store.load().spotify.refresh_token:
                # Force refresh once, then retry.
                sec = secrets_store.load()
                refreshed = await media.spotify_refresh_token(
                    client,
                    client_id=settings.spotify_client_id,
                    refresh_token=sec.spotify.refresh_token,
                )
                secrets_store.update(
                    spotify=SpotifyTokens(
                        access_token=refreshed["access_token"],
                        refresh_token=refreshed["refresh_token"],
                        expires_at=refreshed["expires_at"],
                        scope=refreshed["scope"],
                        token_type=refreshed["token_type"],
                    )
                )
                return await media.fetch_spotify_now_playing(client, refreshed["access_token"])
            if exc.status == 429:
                wait = exc.retry_after if exc.retry_after is not None else 60.0
                if exc.reason == "QUOTA_EXCEEDED":
                    wait = max(wait, 3600.0)
                spotify_pause_until["at"] = now() + wait
            raise

    def _youtube_view(block: dict[str, Any]) -> dict[str, Any]:
        """Drop YouTube public data cached longer than 30 days (policy)."""
        if not block.get("ok") or not block.get("data"):
            return block
        age = block.get("age_seconds")
        if age is not None and age > media.YOUTUBE_MAX_CACHE_SECONDS:
            return {
                **block,
                "data": None,
                "ok": False,
                "stale": True,
                "error": "YouTubeCacheExpired: public YouTube data older than 30 days was dropped",
            }
        return block

    @app.get("/api/state")
    async def state(force: bool = False):
        settings = store.load()
        client = request_client(app)
        out: dict[str, Any] = {
            "settings": _public_settings(settings, secrets_store),
            "weather": None,
            "news": None,
            "stocks": None,
            "spotify": None,
            "youtube": None,
            "netflix": None,
        }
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
        if settings.spotify_enabled:
            out["spotify"] = await spotify_cache.get(
                "spotify-now",
                lambda: _fetch_spotify(client, settings),
                force=force,
            )
        if settings.youtube_enabled and settings.youtube_channels:
            sec = secrets_store.load()
            if sec.youtube_api_key:
                key = sec.youtube_api_key
                channels = list(settings.youtube_channels)
                out["youtube"] = _youtube_view(
                    await youtube_cache.get(
                        "youtube-" + _key(channels),
                        lambda: media.fetch_youtube_channels(client, key, channels),
                        force=force,
                    )
                )
            else:
                out["youtube"] = {
                    "data": None,
                    "stale": False,
                    "age_seconds": None,
                    "fetched_at": None,
                    "error": "YouTubeApiKeyMissing",
                    "ok": False,
                }
        if settings.netflix_enabled:
            sec = secrets_store.load()
            if sec.tmdb_api_key:
                key = sec.tmdb_api_key
                region = settings.netflix_region
                out["netflix"] = await netflix_cache.get(
                    "netflix-" + _key(region),
                    lambda: media.fetch_netflix_availability(client, key, region),
                    force=force,
                )
            else:
                out["netflix"] = {
                    "data": None,
                    "stale": False,
                    "age_seconds": None,
                    "fetched_at": None,
                    "error": "TmdbApiKeyMissing",
                    "ok": False,
                }
        return JSONResponse(out, headers={"Cache-Control": "no-store"})

    return app


def request_client(app: FastAPI) -> httpx.AsyncClient:
    return app.state.client


app = create_app()
