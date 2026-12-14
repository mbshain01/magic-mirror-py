"""Last-good-value cache with refresh intervals and a stale flag.

The kiosk polls the API every few seconds. The cache decides when to call the
outside world again. When a refresh fails, the last good value is returned
with ``stale`` set, so the screen keeps showing something and says it is old.
The last good value is also written to disk so a reboot with no network still
shows the previous weather, headlines, and quotes, marked stale.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

Fetcher = Callable[[], Awaitable[Any]]


@dataclass
class Entry:
    key: str
    value: Any = None
    fetched_at: float | None = None
    last_attempt: float | None = None
    last_error: str | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class RefreshCache:
    def __init__(self, ttl_seconds: float, retry_seconds: float = 60.0, disk_dir: Path | None = None,
                 clock: Callable[[], float] = time.time):
        self.ttl = float(ttl_seconds)
        self.retry = float(retry_seconds)
        self.disk_dir = Path(disk_dir) if disk_dir else None
        self.clock = clock
        self._entries: dict[str, Entry] = {}

    # ------------------------------------------------------------- disk

    def _disk_path(self, key: str) -> Path | None:
        if self.disk_dir is None:
            return None
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in key)[:150]
        return self.disk_dir / f"{safe}.json"

    def _load_disk(self, entry: Entry) -> None:
        path = self._disk_path(entry.key)
        if path is None or entry.value is not None:
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            entry.value = data["value"]
            entry.fetched_at = float(data["fetched_at"])
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def _save_disk(self, entry: Entry) -> None:
        path = self._disk_path(entry.key)
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".cache-", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"value": entry.value, "fetched_at": entry.fetched_at}, fh)
            os.replace(tmp, path)
        except OSError:
            pass

    # ------------------------------------------------------------- api

    def forget_all(self) -> None:
        self._entries.clear()
        if self.disk_dir and self.disk_dir.exists():
            for p in self.disk_dir.glob("*.json"):
                try:
                    p.unlink()
                except OSError:
                    pass

    def _entry(self, key: str) -> Entry:
        entry = self._entries.get(key)
        if entry is None:
            entry = Entry(key=key)
            self._load_disk(entry)
            self._entries[key] = entry
        return entry

    def _needs_refresh(self, entry: Entry, now: float) -> bool:
        if entry.value is None or entry.fetched_at is None:
            # No good value yet: retry at the retry interval, not on every poll.
            return entry.last_attempt is None or (now - entry.last_attempt) >= self.retry
        if (now - entry.fetched_at) < self.ttl:
            return False
        # Value is old. If the last attempt failed, wait for the retry interval.
        if entry.last_error and entry.last_attempt is not None and (now - entry.last_attempt) < self.retry:
            return False
        return True

    def _view(self, entry: Entry, now: float) -> dict[str, Any]:
        age = (now - entry.fetched_at) if entry.fetched_at is not None else None
        stale = entry.value is not None and (entry.last_error is not None or (age is not None and age >= self.ttl * 2))
        return {
            "data": entry.value,
            "stale": bool(stale),
            "age_seconds": int(age) if age is not None else None,
            "fetched_at": entry.fetched_at,
            "error": entry.last_error,
            "ok": entry.value is not None,
        }

    async def get(self, key: str, fetcher: Fetcher, force: bool = False) -> dict[str, Any]:
        entry = self._entry(key)
        async with entry.lock:
            now = self.clock()
            if force or self._needs_refresh(entry, now):
                entry.last_attempt = now
                try:
                    value = await fetcher()
                except Exception as exc:  # noqa: BLE001 - any failure keeps the last good value
                    entry.last_error = f"{type(exc).__name__}: {exc}"[:300]
                else:
                    entry.value = value
                    entry.fetched_at = self.clock()
                    entry.last_error = None
                    self._save_disk(entry)
            return self._view(entry, self.clock())

    def peek(self, key: str) -> dict[str, Any]:
        return self._view(self._entry(key), self.clock())
