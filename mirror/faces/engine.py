"""YuNet detection + SFace recognition. All inference is on-device.

The real OpenCV backend is used in production. Tests inject FakeFaceEngine.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, Sequence

from .models import ensure_models, sface_path, yunet_path
from .store import FaceUser

log = logging.getLogger(__name__)

# OpenCV Zoo / FaceRecognizerSF recommended cosine threshold is ~0.363.
# A slightly higher default reduces false accepts through glass glare.
DEFAULT_MATCH_THRESHOLD = 0.40


@dataclass
class DetectedFace:
    """One face in a frame, with the 15-value YuNet row and optional score."""

    row: Any  # numpy 1-D of length 15
    score: float


@dataclass
class MatchResult:
    user_id: str | None
    user_name: str | None
    score: float | None
    status: str  # "nobody" | "unknown" | "recognized" | "multi"


class FaceEngine(Protocol):
    def detect(self, frame: Any) -> list[DetectedFace]: ...

    def embed(self, frame: Any, face: DetectedFace) -> list[float] | None: ...

    def match(
        self,
        embedding: Sequence[float],
        users: Sequence[FaceUser],
        threshold: float,
    ) -> MatchResult: ...


class OpenCVFaceEngine:
    """cv2.FaceDetectorYN + cv2.FaceRecognizerSF."""

    def __init__(self, models_dir: Path, input_size: tuple[int, int] = (320, 320)):
        import cv2
        import numpy as np

        self._cv2 = cv2
        self._np = np
        paths = ensure_models(models_dir, download=True)
        yunet = str(paths.get(yunet_path(models_dir).name) or yunet_path(models_dir))
        sface = str(paths.get(sface_path(models_dir).name) or sface_path(models_dir))
        self._detector = cv2.FaceDetectorYN.create(yunet, "", input_size, 0.7, 0.3, 5000)
        self._recognizer = cv2.FaceRecognizerSF.create(sface, "")
        self._input_size = input_size

    def detect(self, frame: Any) -> list[DetectedFace]:
        if frame is None:
            return []
        h, w = frame.shape[:2]
        self._detector.setInputSize((w, h))
        _retval, faces = self._detector.detect(frame)
        if faces is None or len(faces) == 0:
            return []
        out: list[DetectedFace] = []
        for row in faces:
            score = float(row[-1])
            out.append(DetectedFace(row=row, score=score))
        return out

    def embed(self, frame: Any, face: DetectedFace) -> list[float] | None:
        try:
            aligned = self._recognizer.alignCrop(frame, face.row)
            feat = self._recognizer.feature(aligned)
        except Exception as exc:  # noqa: BLE001
            log.debug("embed failed: %s", exc)
            return None
        if feat is None:
            return None
        flat = self._np.asarray(feat).reshape(-1)
        return [float(x) for x in flat.tolist()]

    def match(
        self,
        embedding: Sequence[float],
        users: Sequence[FaceUser],
        threshold: float,
    ) -> MatchResult:
        if not users:
            return MatchResult(None, None, None, "unknown")
        np = self._np
        cv2 = self._cv2
        probe = np.asarray(embedding, dtype=np.float32).reshape(1, -1)
        best_score = -1.0
        best_user: FaceUser | None = None
        for user in users:
            for emb in user.embeddings:
                gallery = np.asarray(emb, dtype=np.float32).reshape(1, -1)
                try:
                    score = float(
                        self._recognizer.match(probe, gallery, cv2.FaceRecognizerSF_FR_COSINE)
                    )
                except Exception:  # noqa: BLE001
                    # Fallback cosine if match() fails on shape quirks in tests.
                    a = probe.reshape(-1)
                    b = gallery.reshape(-1)
                    denom = float(np.linalg.norm(a) * np.linalg.norm(b)) or 1.0
                    score = float(np.dot(a, b) / denom)
                if score > best_score:
                    best_score = score
                    best_user = user
        if best_user is not None and best_score >= threshold:
            return MatchResult(best_user.id, best_user.name, best_score, "recognized")
        return MatchResult(None, None, best_score if best_score >= 0 else None, "unknown")


class FakeFaceEngine:
    """Test double. Maps simple rules onto synthetic frames / embeddings."""

    def __init__(
        self,
        *,
        detections: dict[str, list[DetectedFace]] | None = None,
        embeddings: dict[str, list[float]] | None = None,
        default_status: str = "nobody",
    ):
        self.detections = detections or {}
        self.embeddings = embeddings or {}
        self.default_status = default_status
        self.calls: list[str] = []

    def detect(self, frame: Any) -> list[DetectedFace]:
        self.calls.append("detect")
        key = _frame_key(frame)
        if key in self.detections:
            return self.detections[key]
        # Convention: frames tagged with attribute face_count
        count = getattr(frame, "face_count", None)
        if count is None and isinstance(frame, dict):
            count = frame.get("face_count", 0)
        if not count:
            return []
        import numpy as np

        rows = []
        for i in range(int(count)):
            row = np.zeros(15, dtype=np.float32)
            row[0:4] = [10 + i * 50, 10, 40, 40]
            row[-1] = 0.99
            rows.append(DetectedFace(row=row, score=0.99))
        return rows

    def embed(self, frame: Any, face: DetectedFace) -> list[float] | None:
        self.calls.append("embed")
        key = _frame_key(frame)
        if key in self.embeddings:
            return list(self.embeddings[key])
        tag = getattr(frame, "person", None)
        if tag is None and isinstance(frame, dict):
            tag = frame.get("person")
        if tag:
            # Stable pseudo-embedding from the person tag.
            return _tag_embedding(str(tag))
        return [0.1] * 8

    def match(
        self,
        embedding: Sequence[float],
        users: Sequence[FaceUser],
        threshold: float,
    ) -> MatchResult:
        self.calls.append("match")
        if not users:
            return MatchResult(None, None, None, "unknown")
        best_score = -1.0
        best: FaceUser | None = None
        for user in users:
            for emb in user.embeddings:
                score = _cosine(embedding, emb)
                if score > best_score:
                    best_score = score
                    best = user
        if best is not None and best_score >= threshold:
            return MatchResult(best.id, best.name, best_score, "recognized")
        return MatchResult(None, None, best_score if best_score >= 0 else None, "unknown")


def _frame_key(frame: Any) -> str:
    return str(getattr(frame, "key", None) or (frame.get("key") if isinstance(frame, dict) else id(frame)))


def _tag_embedding(tag: str) -> list[float]:
    # Deterministic 16-d unit vector from a simple string hash (tests only).
    import hashlib

    digest = hashlib.sha256(tag.encode("utf-8")).digest()
    vals = [((b / 255.0) * 2.0) - 1.0 for b in digest[:16]]
    norm = sum(v * v for v in vals) ** 0.5 or 1.0
    return [v / norm for v in vals]


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    n = min(len(a), len(b))
    if n == 0:
        return -1.0
    dot = sum(float(a[i]) * float(b[i]) for i in range(n))
    na = sum(float(a[i]) ** 2 for i in range(n)) ** 0.5
    nb = sum(float(b[i]) ** 2 for i in range(n)) ** 0.5
    if na == 0 or nb == 0:
        return -1.0
    return dot / (na * nb)


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    return _cosine(a, b)
