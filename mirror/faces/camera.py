"""Camera capture for recognition and enrollment.

Supports a numeric V4L2/libcamera index or a device path. Frames can be
mirror-flipped for behind-glass or beside mounts. Tests inject a FakeCamera.
"""

from __future__ import annotations

import logging
from typing import Any, Protocol

log = logging.getLogger(__name__)


class Camera(Protocol):
    def read(self) -> Any | None:
        """Return a BGR numpy array, or None if no frame is available."""

    def release(self) -> None: ...


class OpenCVCamera:
    """Thin wrapper around cv2.VideoCapture."""

    def __init__(self, device: str | int = 0, mirror: bool = True):
        import cv2  # local import keeps tests light when OpenCV is mocked

        self._cv2 = cv2
        self.device = device
        self.mirror = mirror
        index_or_path: Any
        if isinstance(device, int):
            index_or_path = device
        else:
            text = str(device).strip()
            index_or_path = int(text) if text.isdigit() else text
        self._cap = cv2.VideoCapture(index_or_path)
        # Prefer a small capture size to keep CPU and heat low on a Pi 5.
        self._cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        self._cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        self._cap.set(cv2.CAP_PROP_FPS, 5)
        if not self._cap.isOpened():
            log.warning("Camera device %r did not open", device)

    def read(self) -> Any | None:
        if self._cap is None or not self._cap.isOpened():
            return None
        ok, frame = self._cap.read()
        if not ok or frame is None:
            return None
        if self.mirror:
            frame = self._cv2.flip(frame, 1)
        return frame

    def release(self) -> None:
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:  # noqa: BLE001 — never crash the kiosk on close
                pass
            self._cap = None


class FakeCamera:
    """Deterministic camera for tests. Yields frames from a list, looping."""

    def __init__(self, frames: list[Any] | None = None):
        self.frames = list(frames or [])
        self.index = 0
        self.released = False

    def read(self) -> Any | None:
        if self.released or not self.frames:
            return None
        frame = self.frames[self.index % len(self.frames)]
        self.index += 1
        return frame

    def release(self) -> None:
        self.released = True


def parse_device(value: str | int | None) -> str | int:
    if value is None or value == "":
        return 0
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if not text:
        return 0
    if text.isdigit():
        return int(text)
    return text
