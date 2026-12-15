"""Household face embeddings on disk.

Only embeddings and names are kept. Mode 0600 under the data directory.
Unknown faces are never written here.
"""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


class FaceStoreError(ValueError):
    """Raised for invalid face-store operations shown to the owner."""


@dataclass
class FaceUser:
    id: str
    name: str
    embeddings: list[list[float]] = field(default_factory=list)

    def public_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "embedding_count": len(self.embeddings)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FaceUser":
        uid = str(data.get("id") or "").strip()
        name = str(data.get("name") or "").strip()
        if not uid or not name:
            raise FaceStoreError("Each enrolled user needs an id and a name.")
        embeddings: list[list[float]] = []
        for emb in data.get("embeddings") or []:
            if not isinstance(emb, (list, tuple)) or not emb:
                continue
            embeddings.append([float(x) for x in emb])
        if not embeddings:
            raise FaceStoreError(f"User {name!r} has no embeddings.")
        return cls(id=uid[:64], name=name[:80], embeddings=embeddings)


@dataclass
class FaceBook:
    users: list[FaceUser] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"users": [asdict(u) for u in self.users]}

    def public_users(self) -> list[dict[str, Any]]:
        return [u.public_dict() for u in self.users]

    def get(self, user_id: str) -> FaceUser | None:
        for u in self.users:
            if u.id == user_id:
                return u
        return None

    def get_by_name(self, name: str) -> FaceUser | None:
        needle = name.strip().lower()
        for u in self.users:
            if u.name.lower() == needle:
                return u
        return None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FaceBook":
        users_raw = data.get("users") if isinstance(data, dict) else None
        users: list[FaceUser] = []
        if isinstance(users_raw, list):
            for item in users_raw:
                if isinstance(item, dict):
                    try:
                        users.append(FaceUser.from_dict(item))
                    except (FaceStoreError, TypeError, ValueError):
                        continue
        return cls(users=users)


class FaceStore:
    """Atomic JSON store for enrolled faces. File mode 0600."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> FaceBook:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return FaceBook()
        except OSError:
            return FaceBook()
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                return FaceBook()
            return FaceBook.from_dict(data)
        except (ValueError, FaceStoreError):
            return FaceBook()

    def save(self, book: FaceBook) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(book.to_dict(), indent=2, sort_keys=True) + "\n"
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".faces-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
            os.chmod(self.path, 0o600)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def add_user(self, name: str, embeddings: list[list[float]]) -> FaceUser:
        cleaned = name.strip()
        if not cleaned:
            raise FaceStoreError("Enter a name for this person.")
        if len(cleaned) > 80:
            raise FaceStoreError("Names can be at most 80 characters.")
        if not embeddings:
            raise FaceStoreError("No usable face embeddings were captured.")
        book = self.load()
        if book.get_by_name(cleaned):
            raise FaceStoreError(f"A person named {cleaned!r} is already enrolled.")
        user = FaceUser(id=uuid.uuid4().hex, name=cleaned, embeddings=embeddings)
        book.users.append(user)
        self.save(book)
        return user

    def rename_user(self, user_id: str, name: str) -> FaceUser:
        cleaned = name.strip()
        if not cleaned:
            raise FaceStoreError("Enter a new name.")
        if len(cleaned) > 80:
            raise FaceStoreError("Names can be at most 80 characters.")
        book = self.load()
        user = book.get(user_id)
        if user is None:
            raise FaceStoreError("That person is not enrolled.")
        other = book.get_by_name(cleaned)
        if other is not None and other.id != user_id:
            raise FaceStoreError(f"A person named {cleaned!r} is already enrolled.")
        user.name = cleaned
        self.save(book)
        return user

    def delete_user(self, user_id: str) -> bool:
        book = self.load()
        before = len(book.users)
        book.users = [u for u in book.users if u.id != user_id]
        if len(book.users) == before:
            return False
        self.save(book)
        return True

    def reset(self) -> None:
        """Delete every enrollment. Leaves weather and other settings alone."""
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
        # Also remove any leftover enrollment scratch photos if present.
        scratch = self.path.parent / "enroll_scratch"
        if scratch.is_dir():
            for p in scratch.iterdir():
                try:
                    p.unlink()
                except OSError:
                    pass
            try:
                scratch.rmdir()
            except OSError:
                pass
