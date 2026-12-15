"""Background face loop: presence tracking and guided enrollment.

Runs on a daemon thread at a low frame rate so the Pi stays cool. The dashboard
reads presence via ``snapshot()``. Enrollment photos live briefly under
``enroll_scratch/`` and are deleted as soon as embeddings are saved.
"""

from __future__ import annotations

import logging
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .camera import Camera, FakeCamera, OpenCVCamera, parse_device
from .engine import DEFAULT_MATCH_THRESHOLD, FaceEngine, FakeFaceEngine, MatchResult, OpenCVFaceEngine
from .store import FaceStore, FaceStoreError

log = logging.getLogger(__name__)

ENROLL_STEPS: tuple[tuple[str, str], ...] = (
    ("straight", "Look straight at the mirror"),
    ("left", "Turn your head slightly left"),
    ("right", "Turn your head slightly right"),
    ("up", "Tilt your chin up slightly"),
    ("natural", "Look naturally at the mirror"),
)

FRAMES_PER_STEP = 2


@dataclass
class PresenceState:
    status: str = "nobody"  # nobody | unknown | recognized | disabled | error
    user_id: str | None = None
    user_name: str | None = None
    score: float | None = None
    updated_at: float | None = None
    last_seen_at: float | None = None
    error: str | None = None
    faces_enabled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "user_id": self.user_id,
            "user_name": self.user_name,
            "score": self.score,
            "updated_at": self.updated_at,
            "last_seen_at": self.last_seen_at,
            "error": self.error,
            "faces_enabled": self.faces_enabled,
            # Convenience for media widgets (PR #1 spotify_hide_until_face hook).
            "recognized": self.status == "recognized",
        }


@dataclass
class EnrollmentState:
    active: bool = False
    user_name: str = ""
    step_index: int = 0
    step_id: str = ""
    prompt: str = ""
    frames_needed: int = FRAMES_PER_STEP
    frames_captured: int = 0
    total_steps: int = len(ENROLL_STEPS)
    status: str = "idle"  # idle | waiting | capturing | complete | cancelled | error
    message: str = ""
    user_id: str | None = None
    collected: list[list[float]] = field(default_factory=list, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "active": self.active,
            "user_name": self.user_name,
            "step_index": self.step_index,
            "step_id": self.step_id,
            "prompt": self.prompt,
            "frames_needed": self.frames_needed,
            "frames_captured": self.frames_captured,
            "total_steps": self.total_steps,
            "status": self.status,
            "message": self.message,
            "user_id": self.user_id,
        }


CameraFactory = Callable[[str | int, bool], Camera]
EngineFactory = Callable[[Path], FaceEngine]


class FaceService:
    def __init__(
        self,
        data_dir: Path,
        *,
        store: FaceStore | None = None,
        models_dir: Path | None = None,
        clock: Callable[[], float] | None = None,
        camera_factory: CameraFactory | None = None,
        engine_factory: EngineFactory | None = None,
        auto_start: bool = True,
    ):
        self.data_dir = Path(data_dir)
        self.store = store or FaceStore(self.data_dir / "faces" / "users.json")
        self.models_dir = Path(models_dir) if models_dir else self.data_dir / "models"
        self.scratch_dir = self.data_dir / "faces" / "enroll_scratch"
        self._clock = clock or time.time
        self._camera_factory = camera_factory or (lambda device, mirror: OpenCVCamera(device, mirror))
        self._engine_factory = engine_factory or (lambda d: OpenCVFaceEngine(d))
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._camera: Camera | None = None
        self._engine: FaceEngine | None = None
        self._engine_error: str | None = None

        self._enabled = False
        self._device: str | int = 0
        self._mirror = True
        self._threshold = DEFAULT_MATCH_THRESHOLD
        self._presence_timeout = 30.0
        self._process_interval = 0.5  # 2 FPS

        self.presence = PresenceState()
        self.enrollment = EnrollmentState()

        if auto_start:
            self.start()

    # ------------------------------------------------------------------ config

    def configure(
        self,
        *,
        enabled: bool,
        camera_device: str | int = 0,
        camera_mirror: bool = True,
        match_threshold: float = DEFAULT_MATCH_THRESHOLD,
        presence_timeout_seconds: float = 30.0,
        process_fps: float = 2.0,
    ) -> None:
        with self._lock:
            device = parse_device(camera_device)
            fps = max(0.2, min(float(process_fps), 10.0))
            reopen = (
                enabled
                and (
                    not self._enabled
                    or device != self._device
                    or camera_mirror != self._mirror
                    or self._camera is None
                )
            )
            self._enabled = bool(enabled)
            self._device = device
            self._mirror = bool(camera_mirror)
            self._threshold = float(match_threshold)
            self._presence_timeout = max(5.0, float(presence_timeout_seconds))
            self._process_interval = 1.0 / fps
            self.presence.faces_enabled = self._enabled
            if not self._enabled:
                self.presence.status = "disabled"
                self.presence.user_id = None
                self.presence.user_name = None
                self.presence.score = None
                self.presence.error = None
                self._close_camera()
            elif reopen:
                self._open_camera()
        self._wake.set()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="face-service", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        self._close_camera()

    # ------------------------------------------------------------------ queries

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            self._apply_presence_timeout()
            return {
                "presence": self.presence.to_dict(),
                "enrollment": self.enrollment.to_dict(),
                "users": self.store.load().public_users(),
            }

    def list_users(self) -> list[dict[str, Any]]:
        return self.store.load().public_users()

    # ------------------------------------------------------------------ enrollment

    def start_enrollment(self, name: str) -> dict[str, Any]:
        cleaned = (name or "").strip()
        if not cleaned:
            raise FaceStoreError("Enter a name for this person.")
        with self._lock:
            if self.enrollment.active:
                raise FaceStoreError("Enrollment is already in progress.")
            if self.store.load().get_by_name(cleaned):
                raise FaceStoreError(f"A person named {cleaned!r} is already enrolled.")
            self._clear_scratch()
            self.scratch_dir.mkdir(parents=True, exist_ok=True)
            step_id, prompt = ENROLL_STEPS[0]
            self.enrollment = EnrollmentState(
                active=True,
                user_name=cleaned,
                step_index=0,
                step_id=step_id,
                prompt=prompt,
                frames_needed=FRAMES_PER_STEP,
                frames_captured=0,
                total_steps=len(ENROLL_STEPS),
                status="waiting",
                message=prompt,
                collected=[],
            )
            if not self._enabled:
                # Temporarily open the camera for enrollment even if recognition is off.
                self._open_camera()
        self._wake.set()
        return self.enrollment.to_dict()

    def cancel_enrollment(self) -> dict[str, Any]:
        with self._lock:
            self.enrollment.active = False
            self.enrollment.status = "cancelled"
            self.enrollment.message = "Enrollment cancelled."
            self.enrollment.collected = []
            self._clear_scratch()
            if not self._enabled:
                self._close_camera()
        return self.enrollment.to_dict()

    def reset_faces(self) -> None:
        with self._lock:
            if self.enrollment.active:
                self.cancel_enrollment()
            self.store.reset()
            self.presence = PresenceState(
                status="disabled" if not self._enabled else "nobody",
                faces_enabled=self._enabled,
                updated_at=self._clock(),
            )

    # ------------------------------------------------------------------ internals

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as exc:  # noqa: BLE001 — keep the loop alive
                log.exception("face service tick failed: %s", exc)
                with self._lock:
                    self.presence.error = str(exc)
                    self.presence.status = "error"
                    self.presence.updated_at = self._clock()
            self._wake.wait(self._process_interval)
            self._wake.clear()

    def _tick(self) -> None:
        with self._lock:
            enroll = self.enrollment.active
            enabled = self._enabled
            if not enroll and not enabled:
                self._apply_presence_timeout()
                return
            frame = self._read_frame()
            engine = self._ensure_engine()
            if engine is None:
                return
            if enroll:
                self._enroll_tick(frame, engine)
            elif enabled:
                self._recognize_tick(frame, engine)
            self._apply_presence_timeout()

    def _read_frame(self) -> Any | None:
        if self._camera is None:
            self._open_camera()
        if self._camera is None:
            return None
        try:
            return self._camera.read()
        except Exception as exc:  # noqa: BLE001
            self.presence.error = f"Camera read failed: {exc}"
            return None

    def _ensure_engine(self) -> FaceEngine | None:
        if self._engine is not None:
            return self._engine
        try:
            self._engine = self._engine_factory(self.models_dir)
            self._engine_error = None
            return self._engine
        except Exception as exc:  # noqa: BLE001
            self._engine_error = str(exc)
            self.presence.error = f"Face models unavailable: {exc}"
            self.presence.status = "error"
            self.presence.updated_at = self._clock()
            log.warning("Could not load face engine: %s", exc)
            return None

    def _open_camera(self) -> None:
        self._close_camera()
        try:
            self._camera = self._camera_factory(self._device, self._mirror)
            self.presence.error = None
        except Exception as exc:  # noqa: BLE001
            self._camera = None
            self.presence.error = f"Camera open failed: {exc}"
            self.presence.status = "error"
            log.warning("Camera open failed: %s", exc)

    def _close_camera(self) -> None:
        if self._camera is not None:
            try:
                self._camera.release()
            except Exception:  # noqa: BLE001
                pass
            self._camera = None

    def _recognize_tick(self, frame: Any | None, engine: FaceEngine) -> None:
        now = self._clock()
        if frame is None:
            # No frame: do not immediately clear presence; timeout handles it.
            self.presence.updated_at = now
            return
        faces = engine.detect(frame)
        if len(faces) == 0:
            # Stay on last known person until presence timeout.
            self.presence.updated_at = now
            if self.presence.status not in ("recognized", "unknown"):
                self.presence.status = "nobody"
            return
        if len(faces) > 1:
            self.presence.status = "unknown"
            self.presence.user_id = None
            self.presence.user_name = None
            self.presence.score = None
            self.presence.last_seen_at = now
            self.presence.updated_at = now
            return
        emb = engine.embed(frame, faces[0])
        if emb is None:
            return
        book = self.store.load()
        result = engine.match(emb, book.users, self._threshold)
        self._apply_match(result, now)

    def _apply_match(self, result: MatchResult, now: float) -> None:
        self.presence.status = result.status if result.status != "multi" else "unknown"
        self.presence.user_id = result.user_id
        self.presence.user_name = result.user_name
        self.presence.score = result.score
        self.presence.last_seen_at = now
        self.presence.updated_at = now
        self.presence.error = None

    def _apply_presence_timeout(self) -> None:
        if not self._enabled and not self.enrollment.active:
            return
        if self.presence.status in ("nobody", "disabled", "error"):
            return
        last = self.presence.last_seen_at
        if last is None:
            return
        if self._clock() - last >= self._presence_timeout:
            self.presence.status = "nobody"
            self.presence.user_id = None
            self.presence.user_name = None
            self.presence.score = None
            self.presence.updated_at = self._clock()

    def _enroll_tick(self, frame: Any | None, engine: FaceEngine) -> None:
        if not self.enrollment.active:
            return
        if frame is None:
            self.enrollment.message = "Waiting for the camera…"
            self.enrollment.status = "waiting"
            return
        faces = engine.detect(frame)
        if len(faces) == 0:
            self.enrollment.status = "waiting"
            self.enrollment.message = self.enrollment.prompt + " — no face seen"
            return
        if len(faces) > 1:
            self.enrollment.status = "waiting"
            self.enrollment.message = "Only one person should be in view"
            return
        emb = engine.embed(frame, faces[0])
        if emb is None:
            self.enrollment.status = "waiting"
            self.enrollment.message = "Could not read that frame; hold still"
            return

        # Persist a scratch JPEG briefly (deleted when enrollment finishes).
        self._write_scratch_frame(frame)
        self.enrollment.collected.append(emb)
        self.enrollment.frames_captured += 1
        self.enrollment.status = "capturing"
        self.enrollment.message = (
            f"{self.enrollment.prompt} "
            f"({self.enrollment.frames_captured}/{self.enrollment.frames_needed})"
        )

        if self.enrollment.frames_captured >= self.enrollment.frames_needed:
            next_index = self.enrollment.step_index + 1
            if next_index >= len(ENROLL_STEPS):
                self._finish_enrollment()
            else:
                step_id, prompt = ENROLL_STEPS[next_index]
                self.enrollment.step_index = next_index
                self.enrollment.step_id = step_id
                self.enrollment.prompt = prompt
                self.enrollment.frames_captured = 0
                self.enrollment.status = "waiting"
                self.enrollment.message = prompt

    def _finish_enrollment(self) -> None:
        name = self.enrollment.user_name
        embeddings = list(self.enrollment.collected)
        try:
            user = self.store.add_user(name, embeddings)
        except FaceStoreError as exc:
            self.enrollment.status = "error"
            self.enrollment.message = str(exc)
            self.enrollment.active = False
            self._clear_scratch()
            return
        self.enrollment.active = False
        self.enrollment.status = "complete"
        self.enrollment.user_id = user.id
        self.enrollment.message = f"Enrolled {user.name}."
        self.enrollment.collected = []
        self._clear_scratch()
        if not self._enabled:
            self._close_camera()

    def _write_scratch_frame(self, frame: Any) -> None:
        """Best-effort scratch write; failures are ignored. Always deleted later."""
        try:
            import cv2

            self.scratch_dir.mkdir(parents=True, exist_ok=True)
            path = self.scratch_dir / f"frame-{int(self._clock() * 1000)}.jpg"
            # Fake frames in tests may be dicts / objects without image data.
            if hasattr(frame, "shape"):
                cv2.imwrite(str(path), frame)
        except Exception:  # noqa: BLE001
            pass

    def _clear_scratch(self) -> None:
        if self.scratch_dir.exists():
            shutil.rmtree(self.scratch_dir, ignore_errors=True)


def build_test_service(
    data_dir: Path,
    *,
    frames: list[Any] | None = None,
    engine: FaceEngine | None = None,
    clock: Callable[[], float] | None = None,
    auto_start: bool = False,
) -> FaceService:
    """Helper for unit tests: FakeCamera + FakeFaceEngine, no background thread by default."""
    cam_frames = frames or []

    def camera_factory(device: str | int, mirror: bool) -> Camera:
        return FakeCamera(cam_frames)

    def engine_factory(models_dir: Path) -> FaceEngine:
        return engine or FakeFaceEngine()

    return FaceService(
        data_dir,
        clock=clock,
        camera_factory=camera_factory,
        engine_factory=engine_factory,
        auto_start=auto_start,
    )
