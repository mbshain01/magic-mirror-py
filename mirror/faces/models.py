"""Pinned OpenCV Zoo face models: download URLs, SHA-256, and license notes.

YuNet (detector) is MIT. SFace (recognizer) is Apache-2.0. Both stay on the Pi;
there is no cloud face API.
"""

from __future__ import annotations

import hashlib
import logging
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

# OpenCV Zoo Git LFS object IDs (SHA-256 of the ONNX bytes).
YUNET_SHA256 = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
SFACE_SHA256 = "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"

YUNET_BYTES = 232_589
SFACE_BYTES = 38_696_353


@dataclass(frozen=True)
class ModelSpec:
    filename: str
    url: str
    sha256: str
    expected_bytes: int
    license_name: str
    license_url: str
    notice: str


MODEL_SPECS: tuple[ModelSpec, ...] = (
    ModelSpec(
        filename="face_detection_yunet_2023mar.onnx",
        url=(
            "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/"
            "models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
        ),
        sha256=YUNET_SHA256,
        expected_bytes=YUNET_BYTES,
        license_name="MIT",
        license_url="https://github.com/opencv/opencv_zoo/blob/main/models/face_detection_yunet/LICENSE",
        notice="YuNet face detector by Shiqi Yu et al., OpenCV Zoo. Unmodified ONNX weights.",
    ),
    ModelSpec(
        filename="face_recognition_sface_2021dec.onnx",
        url=(
            "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/"
            "models/face_recognition_sface/face_recognition_sface_2021dec.onnx"
        ),
        sha256=SFACE_SHA256,
        expected_bytes=SFACE_BYTES,
        license_name="Apache-2.0",
        license_url="https://github.com/opencv/opencv_zoo/blob/main/models/face_recognition_sface/LICENSE",
        notice="SFace face recognition model, OpenCV Zoo. Unmodified ONNX weights.",
    ),
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def verify_model(path: Path, spec: ModelSpec) -> bool:
    if not path.is_file():
        return False
    size = path.stat().st_size
    if size != spec.expected_bytes:
        return False
    return sha256_file(path) == spec.sha256


def write_license_sidecars(models_dir: Path) -> None:
    """Keep a short license note next to each model file (not a relicense)."""
    models_dir.mkdir(parents=True, exist_ok=True)
    for spec in MODEL_SPECS:
        note = models_dir / (spec.filename + ".LICENSE.txt")
        text = (
            f"{spec.filename}\n"
            f"License: {spec.license_name}\n"
            f"Source license: {spec.license_url}\n"
            f"SHA-256: {spec.sha256}\n"
            f"Size: {spec.expected_bytes} bytes\n"
            f"{spec.notice}\n"
            "These weights are not relicensed by Magic Mirror. Keep this notice with the file.\n"
        )
        note.write_text(text, encoding="utf-8")


def download_model(spec: ModelSpec, dest: Path, timeout: float = 120.0) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if verify_model(dest, spec):
        return dest
    tmp = dest.with_suffix(dest.suffix + ".partial")
    try:
        req = urllib.request.Request(spec.url, headers={"User-Agent": "magic-mirror-py/0.1"})
        with urllib.request.urlopen(req, timeout=timeout) as resp, tmp.open("wb") as out:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
        if not verify_model(tmp, spec):
            digest = sha256_file(tmp) if tmp.exists() else "missing"
            size = tmp.stat().st_size if tmp.exists() else 0
            raise RuntimeError(
                f"Checksum or size mismatch for {spec.filename}: "
                f"got {size} bytes sha256={digest}, expected {spec.expected_bytes} / {spec.sha256}"
            )
        tmp.replace(dest)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return dest


def ensure_models(models_dir: Path, *, download: bool = True) -> dict[str, Path]:
    """Return paths to YuNet and SFace. Optionally download and verify them."""
    models_dir = Path(models_dir)
    models_dir.mkdir(parents=True, exist_ok=True)
    write_license_sidecars(models_dir)
    out: dict[str, Path] = {}
    for spec in MODEL_SPECS:
        path = models_dir / spec.filename
        if verify_model(path, spec):
            out[spec.filename] = path
            continue
        if not download:
            raise FileNotFoundError(f"Model missing or corrupt: {path}")
        log.info("Downloading %s …", spec.filename)
        try:
            download_model(spec, path)
        except (urllib.error.URLError, TimeoutError, OSError, RuntimeError) as exc:
            raise RuntimeError(f"Failed to fetch {spec.filename}: {exc}") from exc
        out[spec.filename] = path
    return out


def yunet_path(models_dir: Path) -> Path:
    return Path(models_dir) / MODEL_SPECS[0].filename


def sface_path(models_dir: Path) -> Path:
    return Path(models_dir) / MODEL_SPECS[1].filename
