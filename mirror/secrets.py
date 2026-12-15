"""Restrictive local storage for API keys and OAuth tokens.

Secrets live in a separate file from settings.json so a settings dump never
includes them. The file is created with mode 0o600. Secrets are never returned
by the public JSON API and must not be logged.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def _chmod_private(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


@dataclass
class SpotifyTokens:
    access_token: str = ""
    refresh_token: str = ""
    expires_at: float = 0.0
    scope: str = ""
    token_type: str = "Bearer"

    def to_dict(self) -> dict[str, Any]:
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": self.expires_at,
            "scope": self.scope,
            "token_type": self.token_type,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "SpotifyTokens | None":
        if not isinstance(data, dict):
            return None
        access = str(data.get("access_token") or "")
        refresh = str(data.get("refresh_token") or "")
        if not access and not refresh:
            return None
        try:
            expires_at = float(data.get("expires_at") or 0)
        except (TypeError, ValueError):
            expires_at = 0.0
        return cls(
            access_token=access,
            refresh_token=refresh,
            expires_at=expires_at,
            scope=str(data.get("scope") or ""),
            token_type=str(data.get("token_type") or "Bearer"),
        )


@dataclass
class Secrets:
    spotify: SpotifyTokens | None = None
    youtube_api_key: str = ""
    tmdb_api_key: str = ""
    # One-time PKCE verifier for an in-flight Spotify auth; cleared after exchange.
    spotify_pkce_verifier: str = ""
    spotify_pkce_state: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "spotify": self.spotify.to_dict() if self.spotify else None,
            "youtube_api_key": self.youtube_api_key,
            "tmdb_api_key": self.tmdb_api_key,
            "spotify_pkce_verifier": self.spotify_pkce_verifier,
            "spotify_pkce_state": self.spotify_pkce_state,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Secrets":
        return cls(
            spotify=SpotifyTokens.from_dict(data.get("spotify") if isinstance(data.get("spotify"), dict) else None),
            youtube_api_key=str(data.get("youtube_api_key") or ""),
            tmdb_api_key=str(data.get("tmdb_api_key") or ""),
            spotify_pkce_verifier=str(data.get("spotify_pkce_verifier") or ""),
            spotify_pkce_state=str(data.get("spotify_pkce_state") or ""),
        )

    @property
    def spotify_connected(self) -> bool:
        return bool(self.spotify and (self.spotify.refresh_token or self.spotify.access_token))

    @property
    def youtube_api_key_set(self) -> bool:
        return bool(self.youtube_api_key)

    @property
    def tmdb_api_key_set(self) -> bool:
        return bool(self.tmdb_api_key)


class SecretsStore:
    """Reads and writes secrets.json with restrictive permissions."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> Secrets:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return Secrets()
        except OSError:
            return Secrets()
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                return Secrets()
            return Secrets.from_dict(data)
        except ValueError:
            return Secrets()

    def save(self, secrets: Secrets) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.path.parent, 0o700)
        except OSError:
            pass
        payload = json.dumps(secrets.to_dict(), indent=2, sort_keys=True) + "\n"
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".secrets-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            _chmod_private(Path(tmp))
            os.replace(tmp, self.path)
            _chmod_private(self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def reset(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass

    def update(self, **changes: Any) -> Secrets:
        """Apply field updates and save. Empty string keys clear that secret."""
        current = self.load()
        if "spotify" in changes:
            value = changes["spotify"]
            if value is None:
                current.spotify = None
            elif isinstance(value, SpotifyTokens):
                current.spotify = value
            elif isinstance(value, dict):
                current.spotify = SpotifyTokens.from_dict(value)
        if "youtube_api_key" in changes:
            key = changes["youtube_api_key"]
            if key is None:
                pass
            else:
                current.youtube_api_key = str(key).strip()
        if "tmdb_api_key" in changes:
            key = changes["tmdb_api_key"]
            if key is None:
                pass
            else:
                current.tmdb_api_key = str(key).strip()
        if "spotify_pkce_verifier" in changes:
            current.spotify_pkce_verifier = str(changes["spotify_pkce_verifier"] or "")
        if "spotify_pkce_state" in changes:
            current.spotify_pkce_state = str(changes["spotify_pkce_state"] or "")
        self.save(current)
        return current
