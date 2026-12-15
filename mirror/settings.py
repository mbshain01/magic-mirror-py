"""Local settings for the mirror.

Everything the owner enters at first run lives in one JSON file on the Pi.
Nothing is sent to a project server. Writes are atomic so a power cut in the
middle of a save leaves either the old file or the new one, never half of one.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ORIENTATIONS = ("landscape", "portrait")
ROTATIONS = (0, 90, 180, 270)
TEMPERATURE_UNITS = ("fahrenheit", "celsius")
CLOCK_FORMATS = ("12h", "24h")

MAX_FEEDS = 10
MAX_SYMBOLS = 20
MAX_YOUTUBE_CHANNELS = 5
SYMBOL_RE = re.compile(r"^[A-Z0-9^][A-Z0-9.\-^=]{0,14}$")
# Spotify client IDs are opaque hex strings from the developer dashboard.
SPOTIFY_CLIENT_ID_RE = re.compile(r"^[0-9a-fA-F]{32}$")
# ISO 3166-1 alpha-2 region codes for TMDB watch_region.
REGION_RE = re.compile(r"^[A-Za-z]{2}$")

# Countries that use Fahrenheit for everyday temperatures.
FAHRENHEIT_COUNTRIES = frozenset({"US", "BS", "BZ", "KY", "PW", "FM", "MH", "LR"})


class SettingsError(ValueError):
    """Raised when submitted settings are not valid. The message is shown to the user."""


def default_temperature_unit(country_code: str | None) -> str:
    """Fahrenheit for US locations (and the few other Fahrenheit countries), Celsius otherwise."""
    if country_code and country_code.upper() in FAHRENHEIT_COUNTRIES:
        return "fahrenheit"
    return "celsius"


def default_clock_format(country_code: str | None) -> str:
    """12-hour clock for the US and a few others, 24-hour elsewhere. Only a default; the owner can switch."""
    if country_code and country_code.upper() in {"US", "CA", "AU", "NZ", "PH", "IN", "PK", "EG", "SA", "MX", "CO"}:
        return "12h"
    return "24h"


@dataclass
class Location:
    name: str
    latitude: float
    longitude: float
    timezone: str
    country: str = ""
    country_code: str = ""
    admin1: str = ""

    @property
    def label(self) -> str:
        parts = [self.name]
        if self.admin1 and self.admin1 != self.name:
            parts.append(self.admin1)
        if self.country:
            parts.append(self.country)
        return ", ".join(parts)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Location":
        try:
            lat = float(data["latitude"])
            lon = float(data["longitude"])
        except (KeyError, TypeError, ValueError) as exc:
            raise SettingsError("Choose a place from the search results.") from exc
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            raise SettingsError("The chosen place has coordinates outside the valid range.")
        name = str(data.get("name") or "").strip()
        if not name:
            raise SettingsError("The chosen place has no name.")
        tz = str(data.get("timezone") or "").strip() or "auto"
        return cls(
            name=name[:120],
            latitude=lat,
            longitude=lon,
            timezone=tz[:64],
            country=str(data.get("country") or "").strip()[:80],
            country_code=str(data.get("country_code") or "").strip().upper()[:2],
            admin1=str(data.get("admin1") or "").strip()[:80],
        )


def clean_feed_urls(values: Any) -> list[str]:
    """Accept a list or newline/comma separated text. Keep http(s) URLs only, in order, no duplicates."""
    if values is None:
        return []
    if isinstance(values, str):
        raw = re.split(r"[\n,]+", values)
    elif isinstance(values, (list, tuple)):
        raw = [str(v) for v in values]
    else:
        raise SettingsError("Feed URLs must be a list or text.")
    out: list[str] = []
    for item in raw:
        url = item.strip()
        if not url:
            continue
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise SettingsError(f"Feed URL must start with http:// or https://: {url}")
        if len(url) > 500:
            raise SettingsError("A feed URL is too long.")
        if url not in out:
            out.append(url)
    if len(out) > MAX_FEEDS:
        raise SettingsError(f"Use at most {MAX_FEEDS} feeds.")
    return out


def clean_symbols(values: Any) -> list[str]:
    """Accept a list or text separated by spaces, commas, or newlines. Uppercase, unique, ticker-shaped."""
    if values is None:
        return []
    if isinstance(values, str):
        raw = re.split(r"[\s,]+", values)
    elif isinstance(values, (list, tuple)):
        raw = [str(v) for v in values]
    else:
        raise SettingsError("Stock symbols must be a list or text.")
    out: list[str] = []
    for item in raw:
        sym = item.strip().upper()
        if not sym:
            continue
        if not SYMBOL_RE.match(sym):
            raise SettingsError(f"Not a valid stock symbol: {item.strip()}")
        if sym not in out:
            out.append(sym)
    if len(out) > MAX_SYMBOLS:
        raise SettingsError(f"Use at most {MAX_SYMBOLS} symbols.")
    return out


def clean_bool(value: Any, field_name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("1", "true", "yes", "on"):
            return True
        if lowered in ("0", "false", "no", "off", ""):
            return False
    raise SettingsError(f"{field_name} must be true or false.")


def clean_spotify_client_id(value: Any) -> str:
    if value is None:
        return ""
    client_id = str(value).strip()
    if not client_id:
        return ""
    if not SPOTIFY_CLIENT_ID_RE.match(client_id):
        raise SettingsError("Spotify client ID must be the 32-character hex ID from the Spotify developer dashboard.")
    return client_id.lower()


def clean_youtube_channels(values: Any) -> list[str]:
    """Accept channel IDs, /channel/ URLs, or @handles, one per line or as a list."""
    if values is None:
        return []
    if isinstance(values, str):
        raw = re.split(r"[\n,]+", values)
    elif isinstance(values, (list, tuple)):
        raw = [str(v) for v in values]
    else:
        raise SettingsError("YouTube channels must be a list or text.")
    out: list[str] = []
    for item in raw:
        channel = normalize_youtube_channel(item.strip())
        if not channel:
            continue
        if channel not in out:
            out.append(channel)
    if len(out) > MAX_YOUTUBE_CHANNELS:
        raise SettingsError(f"Use at most {MAX_YOUTUBE_CHANNELS} YouTube channels.")
    return out


def normalize_youtube_channel(value: str) -> str:
    """Return a UC… channel ID, an @handle, or empty if the text is blank."""
    text = value.strip()
    if not text:
        return ""
    if text.startswith("@"):
        handle = text[1:].strip()
        if not re.fullmatch(r"[A-Za-z0-9._\-]{3,30}", handle):
            raise SettingsError(f"Not a valid YouTube handle: {value}")
        return "@" + handle
    parsed = urlparse(text)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        path = parsed.path.strip("/")
        parts = path.split("/")
        if len(parts) >= 2 and parts[0] == "channel" and parts[1].startswith("UC"):
            return parts[1][:64]
        if len(parts) >= 1 and parts[0].startswith("@"):
            return normalize_youtube_channel(parts[0])
        if len(parts) >= 2 and parts[0] == "c":
            raise SettingsError(
                "Custom /c/ YouTube URLs are not supported; paste the channel ID (UC…) or an @handle."
            )
        raise SettingsError(f"Could not read a YouTube channel from: {value}")
    if text.startswith("UC") and re.fullmatch(r"UC[A-Za-z0-9_\-]{20,}", text):
        return text[:64]
    if re.fullmatch(r"[A-Za-z0-9._\-]{3,30}", text):
        # Bare handle without @ — treat as a handle.
        return "@" + text
    raise SettingsError(f"Not a valid YouTube channel ID or handle: {value}")


def clean_region(value: Any, default: str = "US") -> str:
    if value is None or value == "":
        return default
    region = str(value).strip().upper()
    if not REGION_RE.match(region):
        raise SettingsError("Netflix region must be a two-letter country code such as US or GB.")
    return region


@dataclass
class Settings:
    location: Location | None = None
    temperature_unit: str = "celsius"
    clock_format: str = "24h"
    feeds: list[str] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)
    orientation: str = "landscape"
    rotation: int = 0
    # Optional media widgets (Phase 5). All off by default.
    spotify_enabled: bool = False
    spotify_client_id: str = ""
    # Stub for Phase 3 faces: when True, the dashboard will hide now-playing
    # until a face is recognized. Faces are not built yet, so the panel still
    # shows; the flag is stored for later.
    spotify_hide_until_face: bool = False
    youtube_enabled: bool = False
    youtube_channels: list[str] = field(default_factory=list)
    netflix_enabled: bool = False
    netflix_region: str = "US"

    @property
    def configured(self) -> bool:
        """First run is done once a weather location has been chosen."""
        return self.location is not None

    @property
    def any_media_enabled(self) -> bool:
        return self.spotify_enabled or self.youtube_enabled or self.netflix_enabled

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["configured"] = self.configured
        data["any_media_enabled"] = self.any_media_enabled
        if self.location is not None:
            data["location"]["label"] = self.location.label
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Settings":
        loc = data.get("location")
        location = Location.from_dict(loc) if isinstance(loc, dict) else None
        unit = str(data.get("temperature_unit") or "").lower()
        if unit not in TEMPERATURE_UNITS:
            unit = default_temperature_unit(location.country_code if location else None)
        clock = str(data.get("clock_format") or "").lower()
        if clock not in CLOCK_FORMATS:
            clock = default_clock_format(location.country_code if location else None)
        orientation = str(data.get("orientation") or "landscape").lower()
        if orientation not in ORIENTATIONS:
            raise SettingsError("Orientation must be landscape or portrait.")
        try:
            rotation = int(data.get("rotation", 0))
        except (TypeError, ValueError) as exc:
            raise SettingsError("Display rotation must be 0, 90, 180, or 270.") from exc
        if rotation not in ROTATIONS:
            raise SettingsError("Display rotation must be 0, 90, 180, or 270.")
        spotify_enabled = clean_bool(data.get("spotify_enabled", False), "spotify_enabled")
        youtube_enabled = clean_bool(data.get("youtube_enabled", False), "youtube_enabled")
        netflix_enabled = clean_bool(data.get("netflix_enabled", False), "netflix_enabled")
        hide_until_face = clean_bool(data.get("spotify_hide_until_face", False), "spotify_hide_until_face")
        client_id = clean_spotify_client_id(data.get("spotify_client_id", ""))
        if spotify_enabled and not client_id:
            # Allow loading a partially filled file; setup will require the ID before connect.
            pass
        region_default = location.country_code if location and location.country_code else "US"
        return cls(
            location=location,
            temperature_unit=unit,
            clock_format=clock,
            feeds=clean_feed_urls(data.get("feeds")),
            symbols=clean_symbols(data.get("symbols")),
            orientation=orientation,
            rotation=rotation,
            spotify_enabled=spotify_enabled,
            spotify_client_id=client_id,
            spotify_hide_until_face=hide_until_face,
            youtube_enabled=youtube_enabled,
            youtube_channels=clean_youtube_channels(data.get("youtube_channels")),
            netflix_enabled=netflix_enabled,
            netflix_region=clean_region(data.get("netflix_region"), default=region_default or "US"),
        )

    def apply_update(self, data: dict[str, Any]) -> "Settings":
        """Merge a partial update from the setup page. Only keys that are present change.

        When a new place is chosen and the update does not name a unit or clock
        format, the defaults for that place apply.
        """
        merged = self.to_dict()
        new_place = False
        if "location" in data:
            loc = data["location"]
            if loc is None:
                merged["location"] = None
            elif isinstance(loc, dict):
                merged["location"] = asdict(Location.from_dict(loc))
                new_place = True
            else:
                raise SettingsError("Location must be a place chosen from the search results.")
        for key in (
            "temperature_unit",
            "clock_format",
            "feeds",
            "symbols",
            "orientation",
            "rotation",
            "spotify_enabled",
            "spotify_client_id",
            "spotify_hide_until_face",
            "youtube_enabled",
            "youtube_channels",
            "netflix_enabled",
            "netflix_region",
        ):
            if key in data and data[key] is not None:
                merged[key] = data[key]
        if new_place:
            cc = merged["location"].get("country_code")
            if "temperature_unit" not in data or data["temperature_unit"] in (None, "", "auto"):
                merged["temperature_unit"] = default_temperature_unit(cc)
            if "clock_format" not in data or data["clock_format"] in (None, "", "auto"):
                merged["clock_format"] = default_clock_format(cc)
            if "netflix_region" not in data or data["netflix_region"] in (None, "", "auto"):
                merged["netflix_region"] = (cc or "US").upper()
        if merged.get("temperature_unit") not in TEMPERATURE_UNITS:
            raise SettingsError("Units must be fahrenheit or celsius.")
        if merged.get("clock_format") not in CLOCK_FORMATS:
            raise SettingsError("Clock format must be 12h or 24h.")
        return Settings.from_dict(merged)


class SettingsStore:
    """Reads and writes the settings file. Missing or unreadable file means first run."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> Settings:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return Settings()
        except OSError:
            return Settings()
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                return Settings()
            return Settings.from_dict(data)
        except (ValueError, SettingsError):
            # A corrupt file must not brick the kiosk; fall back to first-run setup.
            return Settings()

    def save(self, settings: Settings) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(settings.to_dict(), indent=2, sort_keys=True) + "\n"
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".settings-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def reset(self) -> None:
        """Delete settings so the next boot shows first-run setup."""
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
