"""Optional media widgets: Spotify now-playing, YouTube channel stats, TMDB Netflix list.

Each fetch takes an ``httpx.AsyncClient`` so tests mock the network. Secrets and
API keys are passed in by the caller; this module never reads files or logs them.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from typing import Any
from urllib.parse import urlencode

import httpx

from .sources import USER_AGENT

# ---------------------------------------------------------------- Spotify

SPOTIFY_AUTH_URL = "https://accounts.spotify.com/authorize"
SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"
SPOTIFY_NOW_URL = "https://api.spotify.com/v1/me/player/currently-playing"
SPOTIFY_SCOPES = "user-read-currently-playing"
SPOTIFY_BRAND = "Spotify"
SPOTIFY_HOME = "https://open.spotify.com/"


class SpotifyError(RuntimeError):
    """Raised for Spotify API failures that the UI should explain."""

    def __init__(self, message: str, *, status: int | None = None, reason: str | None = None,
                 retry_after: float | None = None):
        super().__init__(message)
        self.status = status
        self.reason = reason
        self.retry_after = retry_after


def pkce_pair() -> tuple[str, str]:
    """Return (code_verifier, code_challenge) for Authorization Code with PKCE."""
    verifier = secrets.token_urlsafe(64)[:128]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def spotify_authorize_url(client_id: str, redirect_uri: str, state: str, code_challenge: str) -> str:
    params = {
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": SPOTIFY_SCOPES,
        "state": state,
        "code_challenge_method": "S256",
        "code_challenge": code_challenge,
    }
    return f"{SPOTIFY_AUTH_URL}?{urlencode(params)}"


async def spotify_exchange_code(
    client: httpx.AsyncClient,
    *,
    client_id: str,
    code: str,
    redirect_uri: str,
    code_verifier: str,
) -> dict[str, Any]:
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "code_verifier": code_verifier,
    }
    resp = await client.post(
        SPOTIFY_TOKEN_URL,
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": USER_AGENT},
    )
    if resp.status_code >= 400:
        raise SpotifyError(f"Spotify token exchange failed ({resp.status_code})", status=resp.status_code)
    payload = resp.json()
    return {
        "access_token": payload["access_token"],
        "refresh_token": payload.get("refresh_token") or "",
        "expires_at": time.time() + float(payload.get("expires_in") or 3600) - 30,
        "scope": payload.get("scope") or SPOTIFY_SCOPES,
        "token_type": payload.get("token_type") or "Bearer",
    }


async def spotify_refresh_token(
    client: httpx.AsyncClient, *, client_id: str, refresh_token: str
) -> dict[str, Any]:
    data = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": client_id,
    }
    resp = await client.post(
        SPOTIFY_TOKEN_URL,
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": USER_AGENT},
    )
    if resp.status_code >= 400:
        raise SpotifyError(f"Spotify token refresh failed ({resp.status_code})", status=resp.status_code)
    payload = resp.json()
    return {
        "access_token": payload["access_token"],
        "refresh_token": payload.get("refresh_token") or refresh_token,
        "expires_at": time.time() + float(payload.get("expires_in") or 3600) - 30,
        "scope": payload.get("scope") or SPOTIFY_SCOPES,
        "token_type": payload.get("token_type") or "Bearer",
    }


def parse_currently_playing(payload: dict[str, Any] | None, status_code: int) -> dict[str, Any]:
    """Normalize currently-playing. Empty/204 becomes a quiet blank panel."""
    if status_code == 204 or not payload:
        return {
            "is_playing": False,
            "empty": True,
            "track": None,
            "attribution": SPOTIFY_BRAND,
            "attribution_url": SPOTIFY_HOME,
        }
    item = payload.get("item") or {}
    artists = [a.get("name") for a in (item.get("artists") or []) if isinstance(a, dict) and a.get("name")]
    images = item.get("album", {}).get("images") if isinstance(item.get("album"), dict) else None
    art_url = None
    if isinstance(images, list) and images:
        # Prefer a mid-size image; leave uncropped — the UI must not crop or overlay.
        art_url = images[0].get("url") if isinstance(images[0], dict) else None
        for img in images:
            if isinstance(img, dict) and isinstance(img.get("width"), int) and 200 <= img["width"] <= 400:
                art_url = img.get("url")
                break
    duration_ms = item.get("duration_ms")
    progress_ms = payload.get("progress_ms")
    external = (item.get("external_urls") or {}).get("spotify") if isinstance(item.get("external_urls"), dict) else None
    return {
        "is_playing": bool(payload.get("is_playing")),
        "empty": False,
        "track": {
            "name": item.get("name") or "",
            "artists": artists,
            "album": (item.get("album") or {}).get("name") if isinstance(item.get("album"), dict) else "",
            "art_url": art_url,
            "duration_ms": duration_ms,
            "progress_ms": progress_ms,
            "spotify_url": external or SPOTIFY_HOME,
        },
        "attribution": SPOTIFY_BRAND,
        "attribution_url": SPOTIFY_HOME,
    }


async def fetch_spotify_now_playing(client: httpx.AsyncClient, access_token: str) -> dict[str, Any]:
    resp = await client.get(
        SPOTIFY_NOW_URL,
        params={"additional_types": "track"},
        headers={"Authorization": f"Bearer {access_token}", "User-Agent": USER_AGENT},
    )
    if resp.status_code == 204:
        return parse_currently_playing(None, 204)
    if resp.status_code == 401:
        raise SpotifyError("Spotify access token expired", status=401, reason="unauthorized")
    if resp.status_code == 403:
        body_reason = None
        try:
            body_reason = (resp.json() or {}).get("error", {}).get("reason")
        except ValueError:
            pass
        raise SpotifyError(
            "Spotify returned 403. In Development Mode the owner needs Premium and the "
            "signed-in user must be on the app's allowlist (owner plus up to five users).",
            status=403,
            reason=body_reason or "forbidden",
        )
    if resp.status_code == 429:
        retry = resp.headers.get("Retry-After")
        try:
            retry_after = float(retry) if retry is not None else 60.0
        except ValueError:
            retry_after = 60.0
        reason = None
        try:
            reason = (resp.json() or {}).get("error", {}).get("reason")
        except ValueError:
            pass
        raise SpotifyError(
            "Spotify rate limit or quota exceeded",
            status=429,
            reason=reason or "rate_limit",
            retry_after=retry_after,
        )
    if resp.status_code >= 400:
        raise SpotifyError(f"Spotify now-playing failed ({resp.status_code})", status=resp.status_code)
    return parse_currently_playing(resp.json(), resp.status_code)


# ---------------------------------------------------------------- YouTube

YOUTUBE_API = "https://www.googleapis.com/youtube/v3"
YOUTUBE_HOME = "https://www.youtube.com/"
YOUTUBE_BRAND = "YouTube"
# YouTube developer policies: non-authorized public data may be cached at most 30 days.
YOUTUBE_MAX_CACHE_SECONDS = 30 * 24 * 60 * 60
NETFLIX_PROVIDER_ID = 8  # confirmed from TMDB watch-provider list
TMDB_API = "https://api.themoviedb.org/3"
TMDB_IMAGE = "https://image.tmdb.org/t/p/w185"
TMDB_HOME = "https://www.themoviedb.org/"
JUSTWATCH_HOME = "https://www.justwatch.com/"
NETFLIX_HOME = "https://www.netflix.com/"


class YouTubeError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, reason: str | None = None):
        super().__init__(message)
        self.status = status
        self.reason = reason


class TmdbError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None):
        super().__init__(message)
        self.status = status


def _youtube_error(resp: httpx.Response) -> YouTubeError:
    reason = None
    try:
        err = (resp.json() or {}).get("error") or {}
        reason = err.get("reason") or (err.get("errors") or [{}])[0].get("reason")
        message = err.get("message") or f"YouTube API error ({resp.status_code})"
    except ValueError:
        message = f"YouTube API error ({resp.status_code})"
    if resp.status_code == 403 and reason in ("quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"):
        return YouTubeError("YouTube quota exceeded", status=403, reason=reason)
    return YouTubeError(message, status=resp.status_code, reason=reason)


async def resolve_youtube_channel(
    client: httpx.AsyncClient, api_key: str, channel_ref: str
) -> dict[str, Any]:
    """Resolve a UC… ID or @handle via channels.list (never search.list)."""
    params: dict[str, Any] = {
        "part": "snippet,statistics,contentDetails",
        "key": api_key,
        "maxResults": 1,
    }
    if channel_ref.startswith("UC"):
        params["id"] = channel_ref
    elif channel_ref.startswith("@"):
        params["forHandle"] = channel_ref.lstrip("@")
    else:
        raise YouTubeError(f"Unsupported channel reference: {channel_ref}")
    resp = await client.get(f"{YOUTUBE_API}/channels", params=params, headers={"User-Agent": USER_AGENT})
    if resp.status_code >= 400:
        raise _youtube_error(resp)
    items = (resp.json() or {}).get("items") or []
    if not items:
        raise YouTubeError(f"No YouTube channel found for {channel_ref}", status=404)
    ch = items[0]
    snippet = ch.get("snippet") or {}
    stats = ch.get("statistics") or {}
    related = (ch.get("contentDetails") or {}).get("relatedPlaylists") or {}
    thumbs = snippet.get("thumbnails") or {}
    thumb = (thumbs.get("medium") or thumbs.get("default") or {}).get("url")
    return {
        "id": ch.get("id"),
        "title": snippet.get("title") or "",
        "thumbnail": thumb,
        "subscriber_count": _int_or_none(stats.get("subscriberCount")),
        "hidden_subscriber_count": bool(stats.get("hiddenSubscriberCount")),
        "uploads_playlist_id": related.get("uploads"),
        "channel_url": f"https://www.youtube.com/channel/{ch.get('id')}" if ch.get("id") else YOUTUBE_HOME,
    }


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value) if value is not None and value != "" else None
    except (TypeError, ValueError):
        return None


async def fetch_youtube_uploads(
    client: httpx.AsyncClient, api_key: str, playlist_id: str, limit: int = 5
) -> list[dict[str, Any]]:
    resp = await client.get(
        f"{YOUTUBE_API}/playlistItems",
        params={
            "part": "snippet,contentDetails",
            "playlistId": playlist_id,
            "maxResults": limit,
            "key": api_key,
        },
        headers={"User-Agent": USER_AGENT},
    )
    if resp.status_code >= 400:
        raise _youtube_error(resp)
    out = []
    for item in (resp.json() or {}).get("items") or []:
        snippet = item.get("snippet") or {}
        video_id = (item.get("contentDetails") or {}).get("videoId") or (snippet.get("resourceId") or {}).get(
            "videoId"
        )
        if not video_id:
            continue
        thumbs = snippet.get("thumbnails") or {}
        thumb = (thumbs.get("medium") or thumbs.get("default") or {}).get("url")
        out.append(
            {
                "video_id": video_id,
                "title": snippet.get("title") or "",
                "published_at": snippet.get("publishedAt"),
                "thumbnail": thumb,
                "url": f"https://www.youtube.com/watch?v={video_id}",
            }
        )
    return out


async def fetch_youtube_channels(
    client: httpx.AsyncClient, api_key: str, channels: list[str], uploads_per_channel: int = 5
) -> dict[str, Any]:
    """Public channel stats and latest uploads. Does not call search.list."""
    results = []
    for ref in channels:
        channel = await resolve_youtube_channel(client, api_key, ref)
        uploads = []
        if channel.get("uploads_playlist_id"):
            uploads = await fetch_youtube_uploads(
                client, api_key, channel["uploads_playlist_id"], limit=uploads_per_channel
            )
        results.append({**channel, "uploads": uploads})
    return {
        "channels": results,
        "attribution": YOUTUBE_BRAND,
        "attribution_url": YOUTUBE_HOME,
        "max_cache_seconds": YOUTUBE_MAX_CACHE_SECONDS,
    }


# ---------------------------------------------------------------- TMDB / Netflix availability list


def parse_tmdb_discover(payload: dict[str, Any], media_type: str, region: str) -> list[dict[str, Any]]:
    out = []
    for item in payload.get("results") or []:
        if not isinstance(item, dict):
            continue
        title = item.get("title") or item.get("name") or ""
        if not title:
            continue
        poster = item.get("poster_path")
        tmdb_id = item.get("id")
        path = "movie" if media_type == "movie" else "tv"
        search_q = urlencode({"q": title})
        out.append(
            {
                "id": tmdb_id,
                "media_type": media_type,
                "title": title,
                "year": _year(item.get("release_date") or item.get("first_air_date")),
                "poster_url": f"{TMDB_IMAGE}{poster}" if poster else None,
                "tmdb_url": f"{TMDB_HOME}{path}/{tmdb_id}" if tmdb_id else TMDB_HOME,
                "netflix_search_url": f"{NETFLIX_HOME}search?{search_q}",
                "overview": (item.get("overview") or "")[:200],
            }
        )
    return out


def _year(value: Any) -> str | None:
    text = str(value or "")
    return text[:4] if len(text) >= 4 and text[:4].isdigit() else None


async def fetch_netflix_availability(
    client: httpx.AsyncClient, api_key: str, region: str, limit: int = 12
) -> dict[str, Any]:
    """Titles TMDB reports as available on Netflix in ``region``. Not a Netflix integration."""
    common = {
        "api_key": api_key,
        "watch_region": region.upper(),
        "with_watch_providers": str(NETFLIX_PROVIDER_ID),
        "with_watch_monetization_types": "flatrate",
        "sort_by": "popularity.desc",
        "page": 1,
        "language": "en-US",
    }
    movie_resp = await client.get(
        f"{TMDB_API}/discover/movie", params=common, headers={"User-Agent": USER_AGENT}
    )
    if movie_resp.status_code >= 400:
        raise TmdbError(f"TMDB discover movie failed ({movie_resp.status_code})", status=movie_resp.status_code)
    tv_resp = await client.get(
        f"{TMDB_API}/discover/tv", params=common, headers={"User-Agent": USER_AGENT}
    )
    if tv_resp.status_code >= 400:
        raise TmdbError(f"TMDB discover TV failed ({tv_resp.status_code})", status=tv_resp.status_code)

    movies = parse_tmdb_discover(movie_resp.json(), "movie", region)
    shows = parse_tmdb_discover(tv_resp.json(), "tv", region)
    # Interleave a few of each so the panel is not movies-only.
    titles: list[dict[str, Any]] = []
    for i in range(max(len(movies), len(shows))):
        if i < len(movies):
            titles.append(movies[i])
        if i < len(shows):
            titles.append(shows[i])
        if len(titles) >= limit:
            break
    return {
        "region": region.upper(),
        "provider": "Netflix",
        "provider_id": NETFLIX_PROVIDER_ID,
        "titles": titles[:limit],
        "disclaimer": (
            "Titles TMDB reports as available on Netflix in this region. "
            "This is not Netflix, not your account, and not Netflix recommendations. "
            "Availability can lag."
        ),
        "netflix_url": NETFLIX_HOME,
        "attribution": "This product uses the TMDB API but is not endorsed or certified by TMDB.",
        "attribution_url": TMDB_HOME,
        "justwatch_attribution": "Watch-provider data by JustWatch",
        "justwatch_url": JUSTWATCH_HOME,
    }
