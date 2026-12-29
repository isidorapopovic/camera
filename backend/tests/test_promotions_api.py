from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.auth.security import hash_password
from backend.db.models import Alert, Camera, HourlyStoreMetric, HourlyZoneMetric, Store, User, Zone
from backend.main import create_app


def _seed(db: Session, *, with_data: bool) -> tuple[Store, User, User]:
    store = Store(
        id=uuid4(),
        name="Promo API Market",
        timezone="Europe/Belgrade",
        open_hours_json={
            "mon": [["08:00", "20:00"]],
            "tue": [["08:00", "20:00"]],
            "wed": [["08:00", "20:00"]],
            "thu": [["08:00", "20:00"]],
            "fri": [["08:00", "20:00"]],
            "sat": [["08:00", "20:00"]],
            "sun": [["08:00", "20:00"]],
            "closed_dates": [],
        },
        is_demo=False,
    )
    db.add(store)
    db.flush()
    owner = User(
        id=uuid4(),
        store_id=store.id,
        email="promo-owner@test.local",
        password_hash=hash_password("OwnerPass!2026"),
        role="owner",
        is_active=True,
    )
    staff = User(
        id=uuid4(),
        store_id=store.id,
        email="promo-staff@test.local",
        password_hash=hash_password("StaffPass!2026"),
        role="staff",
        is_active=True,
    )
    cam = Camera(id=uuid4(), store_id=store.id, name="Cam 1", source_type="file", source_ref="a.mp4", status="online")
    db.add_all([owner, staff, cam])
    db.flush()
    shelf = Zone(
        id=uuid4(),
        store_id=store.id,
        camera_id=cam.id,
        name="Snacks Bay",
        zone_type="shelf",
        polygon_norm=[[0.1, 0.2], [0.4, 0.2], [0.4, 0.6], [0.1, 0.6]],
    )
    db.add(shelf)
    db.flush()
    if with_data:
        now = datetime.now(tz=timezone.utc).replace(minute=0, second=0, microsecond=0)
        for d in range(16, 0, -1):
            for hr in range(8, 20):
                ts = (now - timedelta(days=d)).replace(hour=hr)
                db.add(HourlyStoreMetric(store_id=store.id, bucket_start_utc=ts, visits_inward=30, visits_outward=28, valid_camera_minutes=60))
                db.add(HourlyZoneMetric(store_id=store.id, zone_id=shelf.id, bucket_start_utc=ts, stops_count=10, engaged_count=3, total_dwell_sec=Decimal("100"), shelf_checks_full=10, valid_camera_minutes=60))
        for da in (9, 5, 2):
            db.add(Alert(store_id=store.id, camera_id=cam.id, zone_id=shelf.id, alert_type="shelf_empty", severity="empty", status="auto_resolved", opened_at_utc=now - timedelta(days=da), last_confirmed_at_utc=now - timedelta(days=da)))
    db.commit()
    return store, owner, staff


def test_staff_can_read_but_gets_403_on_generate_and_decide(clean_db: Session) -> None:
    _seed(clean_db, with_data=True)
    client = TestClient(create_app())
    assert client.post("/api/v1/auth/login", json={"email": "promo-staff@test.local", "password": "StaffPass!2026"}).status_code == 200

    assert client.get("/api/v1/promotions/suggestions").status_code == 200
    assert client.post("/api/v1/promotions/suggestions/generate").status_code == 403
    assert client.patch(f"/api/v1/promotions/suggestions/{uuid4()}", json={"action": "approve"}).status_code == 403


def test_owner_approve_and_reject_record_timestamp_and_note_and_409_on_redecide(clean_db: Session) -> None:
    _seed(clean_db, with_data=True)
    client = TestClient(create_app())
    assert client.post("/api/v1/auth/login", json={"email": "promo-owner@test.local", "password": "OwnerPass!2026"}).status_code == 200

    gen = client.post("/api/v1/promotions/suggestions/generate")
    assert gen.status_code == 200, gen.text
    assert gen.json()["status"] == "ok"
    assert gen.json()["created_count"] >= 1
    sid = gen.json()["suggestions"][0]["id"]

    app_r = client.patch(f"/api/v1/promotions/suggestions/{sid}", json={"action": "approve", "decision_note": "Confirmed"})
    assert app_r.status_code == 200
    assert app_r.json()["status"] == "approved"
    assert app_r.json()["decided_at_utc"] is not None
    assert app_r.json()["decision_note"] == "Confirmed"

    re_r = client.patch(f"/api/v1/promotions/suggestions/{sid}", json={"action": "reject"})
    assert re_r.status_code == 409


def test_insufficient_data_returns_200_with_reasons_and_zero_created(clean_db: Session) -> None:
    _seed(clean_db, with_data=False)
    client = TestClient(create_app())
    assert client.post("/api/v1/auth/login", json={"email": "promo-owner@test.local", "password": "OwnerPass!2026"}).status_code == 200

    gen = client.post("/api/v1/promotions/suggestions/generate")
    assert gen.status_code == 200
    assert gen.json()["status"] == "insufficient_data"
    assert gen.json()["created_count"] == 0
    assert len(gen.json()["reasons"]) >= 1
