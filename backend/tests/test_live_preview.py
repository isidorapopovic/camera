from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np
from fastapi.testclient import TestClient

from backend.auth.security import hash_password
from backend.config import get_settings
from backend.db.models import Camera, Store, User, Zone
from backend.main import create_app
from backend.services.live_preview import MAX_PREVIEW_BYTES, LivePreviewStore


def _jpeg_bytes(color_bgr: tuple[int, int, int]) -> bytes:
    img = np.full((60, 80, 3), color_bgr, dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
    assert ok
    return buf.tobytes()


def _seed_two_stores(db_session):
    s1 = Store(name="Store Alpha", timezone="Europe/Belgrade", is_demo=False)
    s2 = Store(name="Store Beta", timezone="Europe/Belgrade", is_demo=False)
    db_session.add_all([s1, s2])
    db_session.flush()
    owner1 = User(store_id=s1.id, email=f"o1-{uuid4().hex[:6]}@t.local", password_hash=hash_password("Pass!123"), role="owner")
    staff1 = User(store_id=s1.id, email=f"s1-{uuid4().hex[:6]}@t.local", password_hash=hash_password("Pass!123"), role="staff")
    owner2 = User(store_id=s2.id, email=f"o2-{uuid4().hex[:6]}@t.local", password_hash=hash_password("Pass!123"), role="owner")
    cam1 = Camera(store_id=s1.id, name="Cam Alpha", source_type="file", source_ref="local_clips/a.mp4", is_demo=False)
    cam2 = Camera(store_id=s2.id, name="Cam Beta", source_type="file", source_ref="local_clips/b.mp4", is_demo=False)
    db_session.add_all([owner1, staff1, owner2, cam1, cam2])
    db_session.flush()
    z1 = Zone(
        store_id=s1.id,
        camera_id=cam1.id,
        name="Shelf A",
        zone_type="shelf",
        polygon_norm=[[0.6, 0.1], [0.9, 0.1], [0.9, 0.4], [0.6, 0.4]],
        is_demo=False,
    )
    db_session.add(z1)
    db_session.commit()
    return s1, s2, owner1, staff1, owner2, cam1, cam2


def test_live_preview_store_maxsize_one_and_ttl_expiry() -> None:
    now = [100.0]
    store = LivePreviewStore(ttl_sec=15.0, clock=lambda: now[0])
    cam_id = uuid4()
    j1 = _jpeg_bytes((10, 20, 200))
    j2 = _jpeg_bytes((200, 30, 10))
    j_clean = _jpeg_bytes((40, 180, 40))

    store.put(cam_id, hud_jpeg=j1, clean_jpeg=j_clean, fps=2.0, active_tracks=1, status="online")
    slot1 = store.get(cam_id)
    assert slot1 is not None and slot1.hud_jpeg == j1 and slot1.seq == 1

    # Overwrite keeps only latest frame (maxsize=1)
    store.put(cam_id, hud_jpeg=j2, clean_jpeg=j_clean, fps=2.5, active_tracks=3, status="online")
    slot2 = store.get(cam_id)
    assert slot2 is not None and slot2.hud_jpeg == j2 and slot2.seq == 2
    assert store.get_jpeg(cam_id, hud=False) == j_clean

    # Advance past 15s TTL -> evicted
    now[0] += 15.1
    assert store.get(cam_id) is None
    assert store.get_jpeg(cam_id, hud=True) is None


def test_preview_endpoints_auth_isolation_zero_disk_and_ttl(db_session, tmp_path: Path, monkeypatch) -> None:
    from backend.services.live_preview import live_preview_store

    media_dir = tmp_path / "media"
    media_dir.mkdir()
    monkeypatch.setenv("MEDIA_ROOT", str(media_dir))
    get_settings.cache_clear()
    live_preview_store.clear()

    s1, _s2, owner1, staff1, owner2, cam1, _cam2 = _seed_two_stores(db_session)
    app = create_app()
    ingest_key = get_settings().ingest_api_key
    hud_jpg = _jpeg_bytes((20, 140, 220))
    clean_jpg = _jpeg_bytes((90, 90, 90))

    with TestClient(app) as c:
        # 1. Worker push requires INGEST_API_KEY
        r_noauth = c.post(
            f"/api/v1/ingest/cameras/{cam1.id}/preview-frame",
            files={"frame": ("hud.jpg", hud_jpg, "image/jpeg")},
        )
        assert r_noauth.status_code == 401

        # Reject non-JPEG payload
        r_bad = c.post(
            f"/api/v1/ingest/cameras/{cam1.id}/preview-frame",
            headers={"Authorization": f"Bearer {ingest_key}"},
            files={"frame": ("hud.jpg", b"not-a-jpeg-at-all", "image/jpeg")},
        )
        assert r_bad.status_code == 422

        # Reject oversized payload
        r_big = c.post(
            f"/api/v1/ingest/cameras/{cam1.id}/preview-frame",
            headers={"Authorization": f"Bearer {ingest_key}"},
            files={"frame": ("hud.jpg", b"\xff\xd8" + (b"0" * (MAX_PREVIEW_BYTES + 10)), "image/jpeg")},
        )
        assert r_big.status_code == 413

        # Valid multipart push with HUD + clean JPEG
        r_ok = c.post(
            f"/api/v1/ingest/cameras/{cam1.id}/preview-frame",
            headers={"Authorization": f"Bearer {ingest_key}"},
            files={
                "frame": ("hud.jpg", hud_jpg, "image/jpeg"),
                "clean_frame": ("clean.jpg", clean_jpg, "image/jpeg"),
            },
            data={"fps": "2.4", "active_tracks": "2", "status": "online"},
        )
        assert r_ok.status_code == 200
        # ZERO files written to disk
        assert list(media_dir.rglob("*")) == []

        # 2. Unauthenticated viewers rejected
        assert c.get("/api/v1/cameras/live-status").status_code == 401
        assert c.get(f"/api/v1/cameras/{cam1.id}/preview.jpg").status_code == 401
        assert c.get(f"/api/v1/cameras/{cam1.id}/live.mjpeg").status_code == 401

    # 3. Cross-store owner2 blocked (404) & never sees store 1 camera
    with TestClient(app) as c2:
        c2.post("/api/v1/auth/login", json={"email": owner2.email, "password": "Pass!123"}).raise_for_status()
        assert c2.get(f"/api/v1/cameras/{cam1.id}/preview.jpg").status_code == 404
        assert c2.get(f"/api/v1/cameras/{cam1.id}/live.mjpeg").status_code == 404
        ls2 = c2.get("/api/v1/cameras/live-status").json()
        assert all(item["camera_id"] != str(cam1.id) for item in ls2)

    # 4. Same-store owner1 & staff1 can view HUD and clean frames with Cache-Control: no-store
    for acct in (owner1.email, staff1.email):
        with TestClient(app) as cu:
            cu.post("/api/v1/auth/login", json={"email": acct, "password": "Pass!123"}).raise_for_status()
            r_hud = cu.get(f"/api/v1/cameras/{cam1.id}/preview.jpg?hud=true")
            assert r_hud.status_code == 200
            assert r_hud.headers["content-type"].startswith("image/jpeg")
            assert "no-store" in r_hud.headers.get("cache-control", "")
            assert r_hud.content == hud_jpg

            r_clean = cu.get(f"/api/v1/cameras/{cam1.id}/preview.jpg?hud=false")
            assert r_clean.status_code == 200
            assert r_clean.content == clean_jpg

            ls = cu.get("/api/v1/cameras/live-status").json()
            entry = next(i for i in ls if i["camera_id"] == str(cam1.id))
            assert entry["is_live"] is True
            assert entry["active_tracks"] == 2
            assert entry["preview_fps"] == 2.4

    # 5. Confirm zero disk writes persisted after viewer reads
    assert list(media_dir.rglob("*")) == []
    live_preview_store.clear()
    get_settings.cache_clear()
