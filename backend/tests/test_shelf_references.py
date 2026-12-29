from __future__ import annotations

import hashlib
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.auth.security import hash_password
from backend.config import get_settings
from backend.db.models import Camera, ShelfHysteresisState, ShelfReference, Store, User, Zone
from backend.main import create_app
from backend.services.detector_loader import reset_detector_cache


class _StubBox:
    def __init__(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self.x1 = x1
        self.y1 = y1
        self.x2 = x2
        self.y2 = y2


class _StubDet:
    def __init__(self, bbox_norm: _StubBox) -> None:
        self.bbox_norm = bbox_norm


class _StubPersonDetector:
    def detect(self, _frame: object) -> list[_StubDet]:
        return [_StubDet(_StubBox(0.25, 0.25, 0.75, 0.75))]


def _make_checkerboard_png() -> bytes:
    img = np.zeros((200, 200, 3), dtype=np.uint8)
    for y in range(0, 200, 10):
        for x in range(0, 200, 10):
            if ((x // 10) + (y // 10)) % 2 == 0:
                img[y : y + 10, x : x + 10] = (255, 255, 255)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def _seed(db: Session, tmp_path: Path) -> tuple[Store, User, User, Camera, Zone, Zone]:
    os.environ["MEDIA_ROOT"] = str(tmp_path)
    get_settings.cache_clear()
    store = Store(
        id=uuid4(),
        name="Ref Test Market",
        timezone="Europe/Belgrade",
        open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []},
        is_demo=True,
    )
    db.add(store)
    db.flush()
    owner = User(
        id=uuid4(),
        store_id=store.id,
        email="ref-owner@test.local",
        password_hash=hash_password("OwnerPass!2026"),
        role="owner",
        is_active=True,
    )
    staff = User(
        id=uuid4(),
        store_id=store.id,
        email="ref-staff@test.local",
        password_hash=hash_password("StaffPass!2026"),
        role="staff",
        is_active=True,
    )
    cam = Camera(
        id=uuid4(),
        store_id=store.id,
        name="Shelf Cam",
        source_type="file",
        source_ref="missing_demo.mp4",
        is_demo=True,
    )
    db.add_all([owner, staff, cam])
    db.flush()
    entrance = Zone(
        id=uuid4(),
        store_id=store.id,
        camera_id=cam.id,
        name="Entrance",
        zone_type="entrance_line",
        polygon_norm=[[0.1, 0.5], [0.9, 0.5]],
        inward_vector=[0.0, 1.0],
        is_demo=True,
    )
    shelf = Zone(
        id=uuid4(),
        store_id=store.id,
        camera_id=cam.id,
        name="Bay A Shelf",
        zone_type="shelf",
        polygon_norm=[[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]],
        is_demo=True,
    )
    db.add_all([entrance, shelf])
    db.commit()
    return store, owner, staff, cam, entrance, shelf


def test_reference_rejects_non_shelf_zone_type(clean_db: Session, tmp_path: Path) -> None:
    _store, _owner, _staff, _cam, entrance, _shelf = _seed(clean_db, tmp_path)
    client = TestClient(create_app())
    assert client.post("/api/v1/auth/login", json={"email": "ref-owner@test.local", "password": "OwnerPass!2026"}).status_code == 200

    resp = client.post(
        f"/api/v1/zones/{entrance.id}/references",
        data={"reference_type": "full"},
        files={"file": ("ref.png", _make_checkerboard_png(), "image/png")},
    )
    assert resp.status_code == 422


def test_reference_blurs_person_before_disk_write(clean_db: Session, tmp_path: Path, monkeypatch) -> None:
    _store, _owner, _staff, _cam, _entrance, shelf = _seed(clean_db, tmp_path)
    import backend.api.v1.shelf_references as ref_mod

    monkeypatch.setattr(ref_mod, "_get_reference_detector", lambda: _StubPersonDetector())

    raw_bytes = _make_checkerboard_png()
    client = TestClient(create_app())
    assert client.post("/api/v1/auth/login", json={"email": "ref-owner@test.local", "password": "OwnerPass!2026"}).status_code == 200

    resp = client.post(
        f"/api/v1/zones/{shelf.id}/references",
        data={"reference_type": "full"},
        files={"file": ("ref.png", raw_bytes, "image/png")},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["blurred_person_count"] == 1
    assert body["reference_type"] == "full"

    img_resp = client.get(body["image_url"])
    assert img_resp.status_code == 200
    assert img_resp.headers["content-type"].startswith("image/png")
    saved = cv2.imdecode(np.frombuffer(img_resp.content, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert saved is not None
    # Checkerboard center std dev drops drastically after irreversible Gaussian blur.
    raw_img = cv2.imdecode(np.frombuffer(raw_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert saved[60:140, 60:140].std() < raw_img[60:140, 60:140].std() * 0.25


def test_new_reference_deactivates_previous_and_records_sha256(clean_db: Session, tmp_path: Path) -> None:
    _store, _owner, _staff, cam, _entrance, shelf = _seed(clean_db, tmp_path)
    # Seed an active cooldown to verify refreshing reference clears it.
    clean_db.add(
        ShelfHysteresisState(
            zone_id=shelf.id,
            cooldown_until_utc=datetime.now(tz=timezone.utc) + timedelta(hours=2),
            cooldown_alert_type="shelf_low",
        )
    )
    clean_db.commit()

    client = TestClient(create_app())
    assert client.post("/api/v1/auth/login", json={"email": "ref-owner@test.local", "password": "OwnerPass!2026"}).status_code == 200

    r1 = client.post(f"/api/v1/zones/{shelf.id}/references", data={"reference_type": "full"})
    assert r1.status_code == 201
    r2 = client.post(f"/api/v1/zones/{shelf.id}/references", data={"reference_type": "full"})
    assert r2.status_code == 201

    all_refs = clean_db.execute(
        select(ShelfReference).where(ShelfReference.zone_id == shelf.id, ShelfReference.reference_type == "full")
    ).scalars().all()
    assert len(all_refs) == 2
    active = [r for r in all_refs if r.is_active]
    assert len(active) == 1
    assert str(active[0].id) == r2.json()["id"]

    clean_db.expire_all()
    st = clean_db.get(ShelfHysteresisState, shelf.id)
    assert st is not None
    assert st.cooldown_until_utc is None
    assert st.cooldown_alert_type is None

    # Worker config lists active reference metadata & worker download matches SHA-256.
    ingest_hdr = {"Authorization": f"Bearer {get_settings().ingest_api_key}"}
    cfg_resp = client.get(f"/api/v1/cameras/{cam.id}/config", headers=ingest_hdr)
    assert cfg_resp.status_code == 200
    refs_meta = cfg_resp.json()["shelf_references"]
    assert len(refs_meta) == 1
    assert refs_meta[0]["checksum_sha256"] == active[0].checksum_sha256
    dl = client.get(refs_meta[0]["download_url"], headers=ingest_hdr)
    assert dl.status_code == 200
    assert hashlib.sha256(dl.content).hexdigest() == active[0].checksum_sha256


def test_staff_gets_403_uploading_reference(clean_db: Session, tmp_path: Path) -> None:
    _store, _owner, _staff, _cam, _entrance, shelf = _seed(clean_db, tmp_path)
    client = TestClient(create_app())
    assert client.post("/api/v1/auth/login", json={"email": "ref-staff@test.local", "password": "StaffPass!2026"}).status_code == 200

    assert client.get(f"/api/v1/zones/{shelf.id}/references").status_code == 200
    assert (
        client.post(
            f"/api/v1/zones/{shelf.id}/references",
            data={"reference_type": "empty"},
        ).status_code
        == 403
    )


def test_non_demo_reference_fails_closed_503_when_detector_missing(clean_db: Session, tmp_path: Path, monkeypatch) -> None:
    missing_model = tmp_path / "missing_ref_model.onnx"
    monkeypatch.setenv("MEDIA_ROOT", str(tmp_path))
    monkeypatch.setenv("VISION_MODEL_PATH", str(missing_model))
    get_settings.cache_clear()
    reset_detector_cache()
    try:
        store = Store(
            id=uuid4(),
            name="Live Ref Store",
            timezone="Europe/Belgrade",
            open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []},
            is_demo=False,
        )
        clean_db.add(store)
        clean_db.flush()
        owner = User(
            id=uuid4(),
            store_id=store.id,
            email="live-ref-fail@test.local",
            password_hash=hash_password("OwnerPass!2026"),
            role="owner",
            is_active=True,
        )
        cam = Camera(
            id=uuid4(),
            store_id=store.id,
            name="Live Shelf Cam",
            source_type="file",
            source_ref="live.mp4",
            is_demo=False,
        )
        clean_db.add_all([owner, cam])
        clean_db.flush()
        shelf = Zone(
            id=uuid4(),
            store_id=store.id,
            camera_id=cam.id,
            name="Live Bay A",
            zone_type="shelf",
            polygon_norm=[[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]],
            is_demo=False,
        )
        clean_db.add(shelf)
        clean_db.commit()

        client = TestClient(create_app())
        assert client.post("/api/v1/auth/login", json={"email": owner.email, "password": "OwnerPass!2026"}).status_code == 200
        resp = client.post(
            f"/api/v1/zones/{shelf.id}/references",
            data={"reference_type": "full"},
            files={"file": ("ref.png", _make_checkerboard_png(), "image/png")},
        )
        assert resp.status_code == 503
        assert "VISION_MODEL_PATH" in resp.json()["detail"]
        refs = clean_db.execute(select(ShelfReference).where(ShelfReference.zone_id == shelf.id)).scalars().all()
        assert refs == []
        assert list(tmp_path.rglob("*.png")) == []
    finally:
        reset_detector_cache()
        get_settings.cache_clear()


def test_non_demo_reference_loads_real_onnx_detector_and_runs_blur(clean_db: Session, tmp_path: Path, monkeypatch) -> None:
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
        store = Store(
            id=uuid4(),
            name="ONNX Ref Store",
            timezone="Europe/Belgrade",
            open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []},
            is_demo=False,
        )
        clean_db.add(store)
        clean_db.flush()
        owner = User(
            id=uuid4(),
            store_id=store.id,
            email="onnx-ref@test.local",
            password_hash=hash_password("OwnerPass!2026"),
            role="owner",
            is_active=True,
        )
        cam = Camera(
            id=uuid4(),
            store_id=store.id,
            name="ONNX Shelf Cam",
            source_type="file",
            source_ref="live.mp4",
            is_demo=False,
        )
        clean_db.add_all([owner, cam])
        clean_db.flush()
        shelf = Zone(
            id=uuid4(),
            store_id=store.id,
            camera_id=cam.id,
            name="ONNX Bay A",
            zone_type="shelf",
            polygon_norm=[[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]],
            is_demo=False,
        )
        clean_db.add(shelf)
        clean_db.commit()

        client = TestClient(create_app())
        assert client.post("/api/v1/auth/login", json={"email": owner.email, "password": "OwnerPass!2026"}).status_code == 200
        resp = client.post(
            f"/api/v1/zones/{shelf.id}/references",
            data={"reference_type": "full"},
            files={"file": ("ref.png", _make_checkerboard_png(), "image/png")},
        )
        assert resp.status_code == 201
        assert len(blur_calls) == 1
        assert resp.json()["is_synthetic_frame"] is False
    finally:
        reset_detector_cache()
        get_settings.cache_clear()
