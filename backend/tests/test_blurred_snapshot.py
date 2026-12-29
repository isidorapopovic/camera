from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.api.v1 import cameras as cameras_api
from backend.auth.security import hash_password
from backend.config import get_settings
from backend.db.models import Camera, Store, User
from backend.main import create_app
from backend.services.detector_loader import PersonDetectorUnavailableError, reset_detector_cache
from backend.services.media import capture_and_save_blurred_snapshot, save_blurred_media


@dataclass
class _StubBox:
    x1: float
    y1: float
    x2: float
    y2: float


@dataclass
class _StubDet:
    bbox_norm: _StubBox


class _StubPersonDetector:
    def detect(self, frame) -> list[_StubDet]:
        return [_StubDet(bbox_norm=_StubBox(0.25, 0.25, 0.75, 0.75))]


def test_snapshot_blurs_detected_persons_before_writing_disk(tmp_path: Path) -> None:
    rng = np.random.default_rng(19)
    raw = rng.integers(0, 255, size=(200, 200, 3), dtype=np.uint8)
    saved = capture_and_save_blurred_snapshot(
        media_root=tmp_path,
        store_id=uuid4(),
        camera_id=uuid4(),
        image_bgr=raw,
        detector=_StubPersonDetector(),
        is_synthetic_frame=False,
    )
    assert saved["blurred_person_count"] == 1
    written = cv2.imread(saved["file_path"])
    assert written is not None
    # Inside detected person box must be blurred heavily (lower variance than raw noise)
    assert written[60:140, 60:140].astype(np.float32).std() < raw[60:140, 60:140].astype(np.float32).std() * 0.5
    # Far outside margin remains exact
    assert np.array_equal(written[0:20, 0:20], raw[0:20, 0:20])


def test_media_route_blocks_path_traversal_unauth_and_cross_store_access(clean_db: Session, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MEDIA_ROOT", str(tmp_path))
    get_settings.cache_clear()
    try:
        s1 = Store(id=uuid4(), name="S1", timezone="Europe/Belgrade", open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []}, is_demo=True)
        s2 = Store(id=uuid4(), name="S2", timezone="Europe/Belgrade", open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []}, is_demo=True)
        clean_db.add_all([s1, s2])
        clean_db.flush()
        u1 = User(id=uuid4(), store_id=s1.id, email="snap1@test.local", password_hash=hash_password("Pass1!123"), role="owner", is_active=True)
        u2 = User(id=uuid4(), store_id=s2.id, email="snap2@test.local", password_hash=hash_password("Pass2!123"), role="owner", is_active=True)
        cam1 = Camera(id=uuid4(), store_id=s1.id, name="Demo Cam 1", source_type="file", source_ref="missing_demo.mp4", is_demo=True)
        clean_db.add_all([u1, u2, cam1])
        clean_db.commit()

        c1, c2 = TestClient(create_app()), TestClient(create_app())
        assert c1.post("/api/v1/auth/login", json={"email": u1.email, "password": "Pass1!123"}).status_code == 200
        assert c2.post("/api/v1/auth/login", json={"email": u2.email, "password": "Pass2!123"}).status_code == 200

        # Demo camera creates watermarked synthetic snapshot cleanly
        snap = c1.post(f"/api/v1/cameras/{cam1.id}/snapshot")
        assert snap.status_code == 200
        assert snap.json()["is_synthetic_frame"] is True
        url = snap.json()["snapshot_url"]

        # Store 1 owner can fetch it
        assert c1.get(url).status_code == 200
        # Unauthenticated blocked
        assert TestClient(create_app()).get(url).status_code == 401
        # Store 2 owner cannot access Store 1 snapshot
        assert c2.get(url).status_code == 404
        # Traversal blocked
        assert c1.get("/api/v1/media/snapshots/..%2F..%2Fetc%2Fpasswd").status_code == 404
    finally:
        get_settings.cache_clear()


def test_uploaded_snapshot_uses_detector_and_blurs_person(clean_db: Session, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MEDIA_ROOT", str(tmp_path))
    monkeypatch.setattr(cameras_api, "_get_snapshot_detector", lambda: _StubPersonDetector())
    get_settings.cache_clear()
    try:
        s1 = Store(id=uuid4(), name="S1", timezone="Europe/Belgrade", open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []}, is_demo=False)
        clean_db.add(s1)
        clean_db.flush()
        u1 = User(id=uuid4(), store_id=s1.id, email="up1@test.local", password_hash=hash_password("Pass1!123"), role="owner", is_active=True)
        cam1 = Camera(id=uuid4(), store_id=s1.id, name="Cam Real", source_type="file", source_ref="local.mp4", is_demo=False)
        clean_db.add_all([u1, cam1])
        clean_db.commit()

        c1 = TestClient(create_app())
        assert c1.post("/api/v1/auth/login", json={"email": u1.email, "password": "Pass1!123"}).status_code == 200

        rng = np.random.default_rng(33)
        raw = rng.integers(0, 255, size=(200, 200, 3), dtype=np.uint8)
        ok, buf = cv2.imencode(".png", raw)
        assert ok
        resp = c1.post(
            f"/api/v1/cameras/{cam1.id}/snapshot",
            files={"file": ("frame.png", buf.tobytes(), "image/png")},
        )
        assert resp.status_code == 200
        assert resp.json()["blurred_person_count"] == 1
        assert resp.json()["is_synthetic_frame"] is False
    finally:
        get_settings.cache_clear()


def test_non_demo_snapshot_fails_closed_503_when_detector_missing(clean_db: Session, tmp_path: Path, monkeypatch) -> None:
    missing_model = tmp_path / "does_not_exist.onnx"
    monkeypatch.setenv("MEDIA_ROOT", str(tmp_path))
    monkeypatch.setenv("VISION_MODEL_PATH", str(missing_model))
    get_settings.cache_clear()
    reset_detector_cache()
    try:
        s1 = Store(id=uuid4(), name="Live Store", timezone="Europe/Belgrade", open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []}, is_demo=False)
        clean_db.add(s1)
        clean_db.flush()
        u1 = User(id=uuid4(), store_id=s1.id, email="failclosed-snap@test.local", password_hash=hash_password("Pass1!123"), role="owner", is_active=True)
        cam1 = Camera(id=uuid4(), store_id=s1.id, name="Cam Live", source_type="file", source_ref="local.mp4", is_demo=False)
        clean_db.add_all([u1, cam1])
        clean_db.commit()

        c1 = TestClient(create_app())
        assert c1.post("/api/v1/auth/login", json={"email": u1.email, "password": "Pass1!123"}).status_code == 200

        raw = np.full((120, 120, 3), 120, dtype=np.uint8)
        ok, buf = cv2.imencode(".png", raw)
        assert ok
        resp = c1.post(
            f"/api/v1/cameras/{cam1.id}/snapshot",
            files={"file": ("frame.png", buf.tobytes(), "image/png")},
        )
        assert resp.status_code == 503
        assert "VISION_MODEL_PATH" in resp.json()["detail"]
        # Zero unblurred image files may be written to disk
        assert list(tmp_path.rglob("*.png")) == []
    finally:
        reset_detector_cache()
        get_settings.cache_clear()


def test_non_demo_snapshot_loads_real_onnx_detector_and_runs_blur(clean_db: Session, tmp_path: Path, monkeypatch) -> None:
    model_path = Path(__file__).resolve().parents[2] / "models" / "yolox_tiny.onnx"
    assert model_path.is_file(), f"Expected local test model at {model_path}"
    monkeypatch.setenv("MEDIA_ROOT", str(tmp_path))
    monkeypatch.setenv("VISION_MODEL_PATH", str(model_path))
    monkeypatch.setenv("VISION_INTRA_OP_THREADS", "4")
    get_settings.cache_clear()
    reset_detector_cache()

    blur_calls: list[int] = []
    import backend.services.media as media_mod

    orig_blur = media_mod.default_blur_persons

    def _spy_blur(img, boxes, *args, **kwargs):
        blur_calls.append(len(boxes))
        return orig_blur(img, boxes, *args, **kwargs)

    monkeypatch.setattr(media_mod, "default_blur_persons", _spy_blur)
    try:
        s1 = Store(id=uuid4(), name="ONNX Store", timezone="Europe/Belgrade", open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []}, is_demo=False)
        clean_db.add(s1)
        clean_db.flush()
        u1 = User(id=uuid4(), store_id=s1.id, email="onnx-snap@test.local", password_hash=hash_password("Pass1!123"), role="owner", is_active=True)
        cam1 = Camera(id=uuid4(), store_id=s1.id, name="Cam ONNX", source_type="file", source_ref="local.mp4", is_demo=False)
        clean_db.add_all([u1, cam1])
        clean_db.commit()

        det = cameras_api._get_snapshot_detector()
        assert det is not None
        assert getattr(det, "intra_op_num_threads", None) == 4

        c1 = TestClient(create_app())
        assert c1.post("/api/v1/auth/login", json={"email": u1.email, "password": "Pass1!123"}).status_code == 200

        raw = np.full((160, 160, 3), 180, dtype=np.uint8)
        ok, buf = cv2.imencode(".png", raw)
        assert ok
        resp = c1.post(
            f"/api/v1/cameras/{cam1.id}/snapshot",
            files={"file": ("frame.png", buf.tobytes(), "image/png")},
        )
        assert resp.status_code == 200
        assert len(blur_calls) == 1
        assert resp.json()["is_synthetic_frame"] is False
    finally:
        reset_detector_cache()
        get_settings.cache_clear()


def test_save_blurred_media_fails_closed_when_detector_raises(tmp_path: Path) -> None:
    class _BrokenDetector:
        def detect(self, _frame) -> list[object]:
            raise RuntimeError("ONNX runtime error")

    raw = np.full((100, 100, 3), 90, dtype=np.uint8)
    try:
        save_blurred_media(
            media_root=tmp_path,
            bucket="snapshots",
            store_id=uuid4(),
            filename="should_not_exist.png",
            image_bgr=raw,
            detector=_BrokenDetector(),
            require_detector=True,
        )
        raise AssertionError("Expected PersonDetectorUnavailableError")
    except PersonDetectorUnavailableError:
        pass
    assert list(tmp_path.rglob("*.png")) == []
