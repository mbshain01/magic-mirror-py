"""Face enrollment and recognition tests with mocked camera and models."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mirror.app import create_app
from mirror.faces.engine import FakeFaceEngine, _tag_embedding, cosine_similarity
from mirror.faces.models import MODEL_SPECS, sha256_file, verify_model, write_license_sidecars
from mirror.faces.service import FRAMES_PER_STEP, ENROLL_STEPS, build_test_service
from mirror.faces.store import FaceStore, FaceStoreError
from mirror.settings import (
    DEFAULT_FACE_THRESHOLD,
    Settings,
    SettingsError,
    clean_camera_device,
    clean_face_threshold,
)
from tests.conftest import PORTLAND


class Frame:
    """Lightweight stand-in for a camera frame."""

    def __init__(self, person: str | None = None, face_count: int = 1, key: str | None = None):
        self.person = person
        self.face_count = face_count
        self.key = key or f"{person}:{face_count}"


@pytest.fixture
def face_clock():
    class Clock:
        def __init__(self):
            self.now = 1_000_000.0

        def __call__(self):
            return self.now

        def advance(self, seconds: float):
            self.now += seconds

    return Clock()


@pytest.fixture
def face_client(tmp_path, upstream, face_clock):
    """HTTP client with a FakeCamera / FakeFaceEngine face service (no OpenCV models)."""

    def factory(frames=None, engine=None, auto_start=False):
        service = build_test_service(
            tmp_path,
            frames=frames or [],
            engine=engine or FakeFaceEngine(),
            clock=face_clock,
            auto_start=auto_start,
        )
        app = create_app(
            data_dir=tmp_path,
            transport=upstream.transport,
            clock=face_clock,
            face_service=service,
        )
        return TestClient(app), service

    return factory


def configure_mirror(client, **overrides):
    payload = {
        "location": PORTLAND,
        "feeds": ["https://feeds.example/rss.xml"],
        "symbols": "AAPL",
        "orientation": "landscape",
    }
    payload.update(overrides)
    r = client.put("/api/settings", json=payload)
    assert r.status_code == 200, r.text
    return r.json()["settings"]


# ------------------------------------------------------------------ settings


def test_face_settings_defaults_and_validation():
    s = Settings()
    assert s.faces_enabled is False
    assert s.face_threshold == DEFAULT_FACE_THRESHOLD
    assert s.camera_device == "0"
    assert s.camera_mirror is True
    assert s.camera_position == "behind_glass"
    s2 = s.apply_update(
        {
            "faces_enabled": True,
            "camera_device": "/dev/video0",
            "camera_mirror": False,
            "camera_position": "beside_glass",
            "face_threshold": 0.45,
            "presence_timeout_seconds": 45,
            "face_process_fps": 1.5,
        }
    )
    assert s2.faces_enabled and s2.camera_device == "/dev/video0"
    assert s2.camera_mirror is False and s2.camera_position == "beside_glass"
    assert s2.face_threshold == 0.45
    with pytest.raises(SettingsError):
        clean_face_threshold(0.05)
    with pytest.raises(SettingsError):
        clean_camera_device("not a device")


# ------------------------------------------------------------------ store


def test_face_store_permissions_and_crud(tmp_path):
    store = FaceStore(tmp_path / "faces" / "users.json")
    emb = [_tag_embedding("alice"), _tag_embedding("alice2")]
    user = store.add_user("Alice", emb)
    assert user.name == "Alice"
    mode = store.path.stat().st_mode & 0o777
    assert mode == 0o600
    public = store.load().public_users()
    assert public[0]["name"] == "Alice"
    assert "embeddings" not in public[0]
    store.rename_user(user.id, "Alicia")
    assert store.load().users[0].name == "Alicia"
    assert store.delete_user(user.id) is True
    assert store.load().users == []
    with pytest.raises(FaceStoreError):
        store.add_user(" ", [[0.1, 0.2]])
    store.add_user("Bob", [emb[0]])
    with pytest.raises(FaceStoreError):
        store.add_user("Bob", [emb[0]])
    store.reset()
    assert not store.path.exists()


def test_unknown_faces_are_never_stored(tmp_path, face_clock):
    frames = [Frame(person="stranger", face_count=1)]
    service = build_test_service(tmp_path, frames=frames, clock=face_clock, auto_start=False)
    service.configure(enabled=True, presence_timeout_seconds=30)
    # Seed a known user so match can return unknown for the stranger.
    service.store.add_user("Alice", [_tag_embedding("alice")])
    service._open_camera()
    service._engine = FakeFaceEngine()
    service._recognize_tick(frames[0], service._engine)
    snap = service.snapshot()
    assert snap["presence"]["status"] == "unknown"
    assert len(service.store.load().users) == 1  # still only Alice


# ------------------------------------------------------------------ enrollment / recognition


def test_guided_enrollment_and_recognition(tmp_path, face_clock):
    # Enough single-face frames for every enrollment step.
    frames = [Frame(person="alice", face_count=1) for _ in range(len(ENROLL_STEPS) * FRAMES_PER_STEP + 2)]
    service = build_test_service(tmp_path, frames=frames, clock=face_clock, auto_start=False)
    service.configure(enabled=True)
    service._open_camera()
    service._engine = FakeFaceEngine()

    en = service.start_enrollment("Alice")
    assert en["active"] and en["prompt"]
    # Drive enrollment ticks until complete.
    for _ in range(len(ENROLL_STEPS) * FRAMES_PER_STEP + 2):
        service._tick()
        if not service.enrollment.active:
            break
    assert service.enrollment.status == "complete"
    assert service.store.load().users[0].name == "Alice"
    # Scratch photos must be gone after encoding.
    assert not (tmp_path / "faces" / "enroll_scratch").exists()

    # Recognition should identify Alice.
    service._recognize_tick(Frame(person="alice", face_count=1), service._engine)
    assert service.presence.status == "recognized"
    assert service.presence.user_name == "Alice"


def test_enrollment_rejects_zero_or_multiple_faces(tmp_path, face_clock):
    service = build_test_service(
        tmp_path,
        frames=[Frame(face_count=0), Frame(face_count=2)],
        clock=face_clock,
        auto_start=False,
    )
    service.configure(enabled=True)
    service._open_camera()
    service._engine = FakeFaceEngine()
    service.start_enrollment("Sam")
    service._tick()
    assert "no face" in service.enrollment.message.lower()
    service._tick()
    assert "only one" in service.enrollment.message.lower()


def test_presence_timeout_clears_recognized(tmp_path, face_clock):
    service = build_test_service(tmp_path, frames=[], clock=face_clock, auto_start=False)
    service.configure(enabled=True, presence_timeout_seconds=10)
    service.store.add_user("Alice", [_tag_embedding("alice")])
    service.presence.status = "recognized"
    service.presence.user_name = "Alice"
    service.presence.user_id = "x"
    service.presence.last_seen_at = face_clock.now
    face_clock.advance(11)
    service._apply_presence_timeout()
    assert service.presence.status == "nobody"
    assert service.presence.user_name is None


def test_reset_faces_and_mirror_reset(face_client, tmp_path):
    client, service = face_client()
    with client:
        configure_mirror(client, faces_enabled=True)
        service.store.add_user("Alice", [_tag_embedding("alice")])
        assert client.get("/api/faces").json()["users"][0]["name"] == "Alice"
        r = client.post("/api/faces/reset", json={"confirm": "FACES"})
        assert r.status_code == 200 and r.json()["users"] == []
        service.store.add_user("Bob", [_tag_embedding("bob")])
        r = client.post("/api/reset", json={"confirm": "RESET"})
        assert r.status_code == 200
        assert not (tmp_path / "settings.json").exists()
        assert client.get("/api/faces").json()["users"] == []


def test_face_api_enroll_rename_delete(face_client, face_clock):
    frames = [Frame(person="cara", face_count=1) for _ in range(len(ENROLL_STEPS) * FRAMES_PER_STEP + 1)]
    client, service = face_client(frames=frames, auto_start=False)
    with client:
        configure_mirror(client, faces_enabled=True)
        service._open_camera()
        service._engine = FakeFaceEngine()
        r = client.post("/api/faces/enroll/start", json={"name": "Cara"})
        assert r.status_code == 200
        for _ in range(len(ENROLL_STEPS) * FRAMES_PER_STEP + 2):
            service._tick()
            if not service.enrollment.active:
                break
        users = client.get("/api/faces").json()["users"]
        assert users[0]["name"] == "Cara"
        uid = users[0]["id"]
        r = client.put(f"/api/faces/users/{uid}", json={"name": "Caroline"})
        assert r.status_code == 200 and r.json()["user"]["name"] == "Caroline"
        assert client.delete(f"/api/faces/users/{uid}").status_code == 200
        assert client.get("/api/faces").json()["users"] == []


def test_state_exposes_presence_and_greeting_markup(face_client):
    client, service = face_client()
    with client:
        configure_mirror(client, faces_enabled=True)
        service.presence.status = "recognized"
        service.presence.user_name = "Alex"
        service.presence.faces_enabled = True
        state = client.get("/api/state").json()
        assert state["presence"]["status"] == "recognized"
        assert state["presence"]["recognized"] is True
        assert state["presence"]["user_name"] == "Alex"
        page = client.get("/").text
        assert 'id="greeting"' in page
        assert 'id="enroll-block"' in page
        assert "mirrorPresenceAllowsPrivate" in client.get("/static/dashboard.js").text


def test_setup_page_has_face_controls(face_client):
    client, _service = face_client()
    with client:
        configure_mirror(client)
        page = client.get("/setup").text
        assert "Face recognition" in page
        assert "faces_enabled" in page
        assert "Start enrollment" in page
        assert "Reset all faces" in page
        assert "convenience gate" in page.lower() or "not authentication" in page.lower()


def test_model_license_sidecars_and_verify(tmp_path):
    write_license_sidecars(tmp_path)
    for spec in MODEL_SPECS:
        note = tmp_path / (spec.filename + ".LICENSE.txt")
        text = note.read_text(encoding="utf-8")
        assert spec.license_name in text
        assert spec.sha256 in text
        # A random file must fail verify.
        bogus = tmp_path / spec.filename
        bogus.write_bytes(b"not a model")
        assert verify_model(bogus, spec) is False


def test_cosine_helper_matches_identical_tags():
    a = _tag_embedding("alice")
    assert cosine_similarity(a, a) > 0.99
    assert cosine_similarity(a, _tag_embedding("stranger")) < 0.5
