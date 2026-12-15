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
CAMERA_POSITIONS = ("behind_glass", "beside_glass")

MAX_FEEDS = 10
MAX_SYMBOLS = 20
SYMBOL_RE = re.compile(r"^[A-Z0-9^][A-Z0-9.\-^=]{0,14}$")

# Cosine similarity for SFace. OpenCV's published default is ~0.363; we default
# slightly higher so through-glass glare is less likely to false-accept.
DEFAULT_FACE_THRESHOLD = 0.40
DEFAULT_PRESENCE_TIMEOUT = 30.0
DEFAULT_FACE_FPS = 2.0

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


def clean_camera_device(value: Any) -> str:
    if value is None:
        return "0"
    text = str(value).strip()
    if not text:
        return "0"
    if len(text) > 120:
        raise SettingsError("Camera device path is too long.")
    # Numeric index or a device path such as /dev/video0.
    if text.isdigit():
        return text
    if text.startswith("/dev/") or text.startswith("/"):
        return text
    raise SettingsError("Camera device must be an index (0) or a path like /dev/video0.")


def clean_camera_position(value: Any) -> str:
    text = str(value or "behind_glass").strip().lower()
    if text not in CAMERA_POSITIONS:
        raise SettingsError("Camera position must be behind_glass or beside_glass.")
    return text


def clean_face_threshold(value: Any) -> float:
    if value is None or value == "":
        return DEFAULT_FACE_THRESHOLD
    try:
        threshold = float(value)
    except (TypeError, ValueError) as exc:
        raise SettingsError("Recognition threshold must be a number between 0.2 and 0.8.") from exc
    if not (0.2 <= threshold <= 0.8):
        raise SettingsError("Recognition threshold must be between 0.2 and 0.8.")
    return threshold


def clean_presence_timeout(value: Any) -> float:
    if value is None or value == "":
        return DEFAULT_PRESENCE_TIMEOUT
    try:
        seconds = float(value)
    except (TypeError, ValueError) as exc:
        raise SettingsError("Presence timeout must be a number of seconds.") from exc
    if not (5.0 <= seconds <= 600.0):
        raise SettingsError("Presence timeout must be between 5 and 600 seconds.")
    return seconds


def clean_face_fps(value: Any) -> float:
    if value is None or value == "":
        return DEFAULT_FACE_FPS
    try:
        fps = float(value)
    except (TypeError, ValueError) as exc:
        raise SettingsError("Face processing rate must be a number.") from exc
    if not (0.2 <= fps <= 10.0):
        raise SettingsError("Face processing rate must be between 0.2 and 10 frames per second.")
    return fps


@dataclass
class Settings:
    location: Location | None = None
    temperature_unit: str = "celsius"
    clock_format: str = "24h"
    feeds: list[str] = field(default_factory=list)
    symbols: list[str] = field(default_factory=list)
    orientation: str = "landscape"
    rotation: int = 0
    # Phase 3 face recognition (off by default).
    faces_enabled: bool = False
    camera_device: str = "0"
    camera_mirror: bool = True
    camera_position: str = "behind_glass"
    face_threshold: float = DEFAULT_FACE_THRESHOLD
    presence_timeout_seconds: float = DEFAULT_PRESENCE_TIMEOUT
    face_process_fps: float = DEFAULT_FACE_FPS

    @property
    def configured(self) -> bool:
        """First run is done once a weather location has been chosen."""
        return self.location is not None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["configured"] = self.configured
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
        return cls(
            location=location,
            temperature_unit=unit,
            clock_format=clock,
            feeds=clean_feed_urls(data.get("feeds")),
            symbols=clean_symbols(data.get("symbols")),
            orientation=orientation,
            rotation=rotation,
            faces_enabled=clean_bool(data.get("faces_enabled", False), "faces_enabled"),
            camera_device=clean_camera_device(data.get("camera_device", "0")),
            camera_mirror=clean_bool(data.get("camera_mirror", True), "camera_mirror"),
            camera_position=clean_camera_position(data.get("camera_position", "behind_glass")),
            face_threshold=clean_face_threshold(data.get("face_threshold", DEFAULT_FACE_THRESHOLD)),
            presence_timeout_seconds=clean_presence_timeout(
                data.get("presence_timeout_seconds", DEFAULT_PRESENCE_TIMEOUT)
            ),
            face_process_fps=clean_face_fps(data.get("face_process_fps", DEFAULT_FACE_FPS)),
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
            "faces_enabled",
            "camera_device",
            "camera_mirror",
            "camera_position",
            "face_threshold",
            "presence_timeout_seconds",
            "face_process_fps",
        ):
            if key in data and data[key] is not None:
                merged[key] = data[key]
        if new_place:
            cc = merged["location"].get("country_code")
            if "temperature_unit" not in data or data["temperature_unit"] in (None, "", "auto"):
                merged["temperature_unit"] = default_temperature_unit(cc)
            if "clock_format" not in data or data["clock_format"] in (None, "", "auto"):
                merged["clock_format"] = default_clock_format(cc)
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
