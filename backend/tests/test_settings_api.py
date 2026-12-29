from __future__ import annotations

from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.auth.security import hash_password
from backend.db.models import Store, User
from backend.main import create_app


def _seed(db: Session) -> tuple[Store, User, User]:
    store = Store(
        id=uuid4(),
        name="Settings Store",
        timezone="Europe/Belgrade",
        open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []},
    )
    db.add(store)
    db.flush()
    owner = User(
        id=uuid4(),
        store_id=store.id,
        email="set-owner@test.local",
        password_hash=hash_password("OwnerPass!2026"),
        role="owner",
        is_active=True,
    )
    staff = User(
        id=uuid4(),
        store_id=store.id,
        email="set-staff@test.local",
        password_hash=hash_password("StaffPass!2026"),
        role="staff",
        is_active=True,
    )
    db.add_all([owner, staff])
    db.commit()
    return store, owner, staff


def test_owner_reads_and_updates_settings_persisted(clean_db: Session) -> None:
    _seed(clean_db)
    client = TestClient(create_app())
    assert client.post("/api/v1/auth/login", json={"email": "set-owner@test.local", "password": "OwnerPass!2026"}).status_code == 200

    get_r = client.get("/api/v1/settings")
    assert get_r.status_code == 200
    assert get_r.json()["timezone"] == "Europe/Belgrade"

    patch_r = client.patch(
        "/api/v1/settings",
        json={
            "timezone": "UTC",
            "event_retention_days": 45,
            "dwell_stop_sec": 4.0,
            "dwell_engaged_sec": 20.0,
            "save_blurred_alert_snapshots": False,
            "open_hours_json": {"mon": [["09:00", "19:00"]], "closed_dates": ["2026-12-25"]},
        },
    )
    assert patch_r.status_code == 200, patch_r.text
    body = patch_r.json()
    assert body["timezone"] == "UTC"
    assert body["event_retention_days"] == 45
    assert float(body["dwell_stop_sec"]) == 4.0
    assert float(body["dwell_engaged_sec"]) == 20.0
    assert body["save_blurred_alert_snapshots"] is False
    assert body["open_hours_json"]["closed_dates"] == ["2026-12-25"]


def test_invalid_iana_timezone_and_dwell_and_closed_date_return_422(clean_db: Session) -> None:
    _seed(clean_db)
    client = TestClient(create_app())
    assert client.post("/api/v1/auth/login", json={"email": "set-owner@test.local", "password": "OwnerPass!2026"}).status_code == 200

    assert client.patch("/api/v1/settings", json={"timezone": "Mars/Olympus"}).status_code == 422
    assert client.patch("/api/v1/settings", json={"dwell_stop_sec": 20.0, "dwell_engaged_sec": 10.0}).status_code == 422
    assert client.patch("/api/v1/settings", json={"open_hours_json": {"closed_dates": ["25-12-2026"]}}).status_code == 422


def test_staff_can_read_but_gets_403_on_patch(clean_db: Session) -> None:
    _seed(clean_db)
    client = TestClient(create_app())
    assert client.post("/api/v1/auth/login", json={"email": "set-staff@test.local", "password": "StaffPass!2026"}).status_code == 200

    assert client.get("/api/v1/settings").status_code == 200
    assert client.patch("/api/v1/settings", json={"event_retention_days": 10}).status_code == 403
