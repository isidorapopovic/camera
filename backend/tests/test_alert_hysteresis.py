from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.auth.security import hash_password
from backend.config import get_settings
from backend.db.models import Alert, Camera, HourlyZoneMetric, Store, User, Zone
from backend.main import create_app


def _seed(db: Session) -> tuple[Store, User, User, Camera, Zone]:
    store = Store(
        id=uuid4(),
        name="Hysteresis Market",
        timezone="Europe/Belgrade",
        open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []},
        is_demo=False,
    )
    db.add(store)
    db.flush()
    owner = User(
        id=uuid4(),
        store_id=store.id,
        email="hyst-owner@test.local",
        password_hash=hash_password("OwnerPass!2026"),
        role="owner",
        is_active=True,
    )
    staff = User(
        id=uuid4(),
        store_id=store.id,
        email="hyst-staff@test.local",
        password_hash=hash_password("StaffPass!2026"),
        role="staff",
        is_active=True,
    )
    cam = Camera(
        id=uuid4(),
        store_id=store.id,
        name="Shelf Cam 1",
        source_type="file",
        source_ref="shelf.mp4",
        status="online",
    )
    db.add_all([owner, staff, cam])
    db.flush()
    shelf = Zone(
        id=uuid4(),
        store_id=store.id,
        camera_id=cam.id,
        name="Beverage Bay",
        zone_type="shelf",
        polygon_norm=[[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]],
    )
    db.add(shelf)
    db.commit()
    return store, owner, staff, cam, shelf


def _obs(
    store_id: UUID,
    cam_id: UUID,
    zone_id: UUID,
    state: str,
    ts: datetime,
    *,
    unknown_reason: str | None = None,
    confidence: float | None = 0.9,
) -> dict:
    return {
        "event_id": str(uuid4()),
        "schema_version": 1,
        "store_id": str(store_id),
        "camera_id": str(cam_id),
        "occurred_at_utc": ts.isoformat().replace("+00:00", "Z"),
        "source_clock_type": "video_pts",
        "type": "shelf_observation",
        "payload": {
            "zone_id": str(zone_id),
            "observed_at_utc": ts.isoformat().replace("+00:00", "Z"),
            "state": state,
            "confidence_score": None if state == "unknown" else confidence,
            "unknown_reason": unknown_reason if state == "unknown" else None,
            "method_version": "ref_cmp_v1",
            "blurred_snapshot_path": None,
        },
    }


def _ingest(client: TestClient, events: list[dict]) -> dict:
    resp = client.post(
        "/api/v1/ingest/events",
        headers={"Authorization": f"Bearer {get_settings().ingest_api_key}"},
        json={"schema_version": 1, "events": events},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_2_empty_does_not_open_alert_3rd_opens_one_alert(clean_db: Session) -> None:
    store, _owner, _staff, cam, shelf = _seed(clean_db)
    client = TestClient(create_app())
    t0 = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)

    r = _ingest(
        client,
        [
            _obs(store.id, cam.id, shelf.id, "empty", t0),
            _obs(store.id, cam.id, shelf.id, "empty", t0 + timedelta(seconds=45)),
        ],
    )
    assert len(r["accepted"]) == 2
    assert clean_db.execute(select(Alert)).scalars().all() == []

    _ingest(client, [_obs(store.id, cam.id, shelf.id, "empty", t0 + timedelta(seconds=90))])
    clean_db.expire_all()
    alerts = clean_db.execute(select(Alert).where(Alert.zone_id == shelf.id)).scalars().all()
    assert len(alerts) == 1
    assert alerts[0].alert_type == "shelf_empty"
    assert alerts[0].severity == "empty"
    assert alerts[0].status == "open"

    zm = clean_db.execute(select(HourlyZoneMetric).where(HourlyZoneMetric.zone_id == shelf.id)).scalar_one()
    assert zm.shelf_checks_empty == 3


def test_occlusion_freezes_open_and_close_counters_and_long_occlusion_resets(clean_db: Session) -> None:
    store, _owner, _staff, cam, shelf = _seed(clean_db)
    client = TestClient(create_app())
    t0 = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)

    # 2 EMPTY -> 1 short occlusion -> 1 EMPTY MUST open alert (counter stayed at 2).
    _ingest(
        client,
        [
            _obs(store.id, cam.id, shelf.id, "empty", t0),
            _obs(store.id, cam.id, shelf.id, "empty", t0 + timedelta(seconds=45)),
            _obs(store.id, cam.id, shelf.id, "unknown", t0 + timedelta(seconds=90), unknown_reason="occluded_by_person"),
            _obs(store.id, cam.id, shelf.id, "empty", t0 + timedelta(seconds=135)),
        ],
    )
    clean_db.expire_all()
    shelf_alerts = clean_db.execute(select(Alert).where(Alert.zone_id == shelf.id)).scalars().all()
    assert len(shelf_alerts) == 1
    assert shelf_alerts[0].status == "open"

    # 1 FULL -> 1 short occlusion -> 1 FULL MUST auto-resolve alert.
    _ingest(
        client,
        [
            _obs(store.id, cam.id, shelf.id, "full", t0 + timedelta(seconds=180)),
            _obs(store.id, cam.id, shelf.id, "unknown", t0 + timedelta(seconds=225), unknown_reason="occluded_by_person"),
            _obs(store.id, cam.id, shelf.id, "full", t0 + timedelta(seconds=270)),
        ],
    )
    clean_db.expire_all()
    assert clean_db.get(Alert, shelf_alerts[0].id).status == "auto_resolved"  # type: ignore[union-attr]

    # Long occlusion (>600s) resets open counter & emits camera_degraded alert.
    t1 = t0 + timedelta(minutes=20)
    _ingest(
        client,
        [
            _obs(store.id, cam.id, shelf.id, "empty", t1),
            _obs(store.id, cam.id, shelf.id, "empty", t1 + timedelta(seconds=45)),
            _obs(store.id, cam.id, shelf.id, "unknown", t1 + timedelta(seconds=90), unknown_reason="occluded_by_person"),
            _obs(store.id, cam.id, shelf.id, "unknown", t1 + timedelta(seconds=720), unknown_reason="occluded_by_person"),
            _obs(store.id, cam.id, shelf.id, "empty", t1 + timedelta(seconds=765)),
        ],
    )
    clean_db.expire_all()
    # Counter reset -> still only the 1 previous auto_resolved shelf alert
    all_shelf = clean_db.execute(select(Alert).where(Alert.zone_id == shelf.id)).scalars().all()
    assert len(all_shelf) == 1
    degraded = clean_db.execute(
        select(Alert).where(Alert.camera_id == cam.id, Alert.alert_type == "camera_degraded")
    ).scalar_one()
    assert degraded.status == "open"


def test_low_alert_escalates_to_empty_in_place_and_4th_updates_last_confirmed(clean_db: Session) -> None:
    store, _owner, _staff, cam, shelf = _seed(clean_db)
    client = TestClient(create_app())
    t0 = datetime(2026, 12, 29, 11, 0, tzinfo=timezone.utc)

    _ingest(
        client,
        [
            _obs(store.id, cam.id, shelf.id, "low", t0),
            _obs(store.id, cam.id, shelf.id, "low", t0 + timedelta(seconds=45)),
            _obs(store.id, cam.id, shelf.id, "low", t0 + timedelta(seconds=90)),
        ],
    )
    clean_db.expire_all()
    a1 = clean_db.execute(select(Alert).where(Alert.zone_id == shelf.id)).scalar_one()
    assert a1.alert_type == "shelf_low"
    assert a1.severity == "low"

    # 3 consecutive EMPTY escalate SAME row in place to shelf_empty
    _ingest(
        client,
        [
            _obs(store.id, cam.id, shelf.id, "empty", t0 + timedelta(seconds=135)),
            _obs(store.id, cam.id, shelf.id, "empty", t0 + timedelta(seconds=180)),
            _obs(store.id, cam.id, shelf.id, "empty", t0 + timedelta(seconds=225)),
        ],
    )
    t_confirm = t0 + timedelta(seconds=270)
    _ingest(client, [_obs(store.id, cam.id, shelf.id, "empty", t_confirm)])

    clean_db.expire_all()
    rows = clean_db.execute(select(Alert).where(Alert.zone_id == shelf.id)).scalars().all()
    assert len(rows) == 1
    assert rows[0].id == a1.id
    assert rows[0].alert_type == "shelf_empty"
    assert rows[0].severity == "empty"
    assert rows[0].last_confirmed_at_utc == t_confirm


def test_concurrent_duplicate_empty_events_create_single_alert(clean_db: Session) -> None:
    store, _owner, _staff, cam, shelf = _seed(clean_db)
    t0 = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
    errors: list[BaseException] = []

    def send_batch(offset_sec: int) -> None:
        try:
            c = TestClient(create_app())
            _ingest(
                c,
                [
                    _obs(store.id, cam.id, shelf.id, "empty", t0 + timedelta(seconds=offset_sec)),
                    _obs(store.id, cam.id, shelf.id, "empty", t0 + timedelta(seconds=offset_sec + 1)),
                    _obs(store.id, cam.id, shelf.id, "empty", t0 + timedelta(seconds=offset_sec + 2)),
                ],
            )
        except BaseException as exc:
            errors.append(exc)

    t1 = threading.Thread(target=send_batch, args=(0,))
    t2 = threading.Thread(target=send_batch, args=(10,))
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)
    assert errors == []

    clean_db.expire_all()
    alerts = clean_db.execute(select(Alert).where(Alert.zone_id == shelf.id)).scalars().all()
    assert len(alerts) == 1
    assert alerts[0].alert_type == "shelf_empty"


def test_2_full_auto_resolves_acknowledged_alert(clean_db: Session) -> None:
    store, _owner, _staff, cam, shelf = _seed(clean_db)
    client = TestClient(create_app())
    t0 = datetime(2026, 12, 29, 13, 0, tzinfo=timezone.utc)

    _ingest(
        client,
        [
            _obs(store.id, cam.id, shelf.id, "empty", t0),
            _obs(store.id, cam.id, shelf.id, "empty", t0 + timedelta(seconds=45)),
            _obs(store.id, cam.id, shelf.id, "empty", t0 + timedelta(seconds=90)),
        ],
    )
    assert client.post("/api/v1/auth/login", json={"email": "hyst-staff@test.local", "password": "StaffPass!2026"}).status_code == 200
    alert_id = client.get("/api/v1/alerts").json()[0]["id"]
    ack = client.patch(f"/api/v1/alerts/{alert_id}", json={"action": "acknowledge", "note": "On my way"})
    assert ack.status_code == 200
    assert ack.json()["status"] == "acknowledged"

    _ingest(
        client,
        [
            _obs(store.id, cam.id, shelf.id, "full", t0 + timedelta(seconds=135)),
            _obs(store.id, cam.id, shelf.id, "full", t0 + timedelta(seconds=180)),
        ],
    )
    clean_db.expire_all()
    a = clean_db.get(Alert, UUID(alert_id))
    assert a is not None and a.status == "auto_resolved"


def test_false_alarm_suppresses_same_or_lower_but_allows_empty_escalation(clean_db: Session) -> None:
    store, _owner, _staff, cam, shelf = _seed(clean_db)
    client = TestClient(create_app())
    t0 = datetime(2026, 12, 29, 14, 0, tzinfo=timezone.utc)

    # Open shelf_low
    _ingest(
        client,
        [
            _obs(store.id, cam.id, shelf.id, "low", t0),
            _obs(store.id, cam.id, shelf.id, "low", t0 + timedelta(seconds=45)),
            _obs(store.id, cam.id, shelf.id, "low", t0 + timedelta(seconds=90)),
        ],
    )
    assert client.post("/api/v1/auth/login", json={"email": "hyst-staff@test.local", "password": "StaffPass!2026"}).status_code == 200
    low_id = client.get("/api/v1/alerts").json()[0]["id"]
    fa = client.patch(f"/api/v1/alerts/{low_id}", json={"action": "false_alarm", "note": "Promo lighting"})
    assert fa.status_code == 200
    assert fa.json()["status"] == "false_alarm"

    # 3x LOW within 2h cooldown MUST be suppressed
    t_after = datetime.now(tz=timezone.utc) + timedelta(minutes=10)
    _ingest(
        client,
        [
            _obs(store.id, cam.id, shelf.id, "low", t_after),
            _obs(store.id, cam.id, shelf.id, "low", t_after + timedelta(seconds=45)),
            _obs(store.id, cam.id, shelf.id, "low", t_after + timedelta(seconds=90)),
        ],
    )
    clean_db.expire_all()
    open_now = clean_db.execute(select(Alert).where(Alert.zone_id == shelf.id, Alert.status == "open")).scalars().all()
    assert open_now == []

    # 3x EMPTY (higher severity) MUST still open even during shelf_low cooldown
    t_empty = t_after + timedelta(seconds=135)
    _ingest(
        client,
        [
            _obs(store.id, cam.id, shelf.id, "empty", t_empty),
            _obs(store.id, cam.id, shelf.id, "empty", t_empty + timedelta(seconds=45)),
            _obs(store.id, cam.id, shelf.id, "empty", t_empty + timedelta(seconds=90)),
        ],
    )
    clean_db.expire_all()
    open_after = clean_db.execute(select(Alert).where(Alert.zone_id == shelf.id, Alert.status == "open")).scalars().all()
    assert len(open_after) == 1
    assert open_after[0].alert_type == "shelf_empty"


def test_camera_moved_opens_camera_degraded_not_shelf_empty(clean_db: Session) -> None:
    store, _owner, _staff, cam, shelf = _seed(clean_db)
    client = TestClient(create_app())
    t0 = datetime(2026, 12, 29, 15, 0, tzinfo=timezone.utc)

    _ingest(
        client,
        [_obs(store.id, cam.id, shelf.id, "unknown", t0, unknown_reason="camera_moved")],
    )
    clean_db.expire_all()
    alerts = clean_db.execute(select(Alert)).scalars().all()
    assert len(alerts) == 1
    assert alerts[0].alert_type == "camera_degraded"
    assert alerts[0].zone_id is None


def test_cross_store_alert_triage_returns_404(clean_db: Session) -> None:
    store, _owner, _staff, cam, shelf = _seed(clean_db)
    other_store = Store(
        id=uuid4(),
        name="Other Market",
        timezone="Europe/Belgrade",
        open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []},
    )
    clean_db.add(other_store)
    clean_db.flush()
    other_owner = User(
        id=uuid4(),
        store_id=other_store.id,
        email="other-owner@test.local",
        password_hash=hash_password("OtherPass!2026"),
        role="owner",
        is_active=True,
    )
    clean_db.add(other_owner)
    clean_db.commit()

    client = TestClient(create_app())
    t0 = datetime(2026, 12, 29, 16, 0, tzinfo=timezone.utc)
    _ingest(
        client,
        [
            _obs(store.id, cam.id, shelf.id, "empty", t0),
            _obs(store.id, cam.id, shelf.id, "empty", t0 + timedelta(seconds=45)),
            _obs(store.id, cam.id, shelf.id, "empty", t0 + timedelta(seconds=90)),
        ],
    )
    alert_id = str(clean_db.execute(select(Alert.id).where(Alert.store_id == store.id)).scalar_one())

    assert client.post("/api/v1/auth/login", json={"email": "other-owner@test.local", "password": "OtherPass!2026"}).status_code == 200
    assert client.get("/api/v1/alerts").json() == []
    assert client.patch(f"/api/v1/alerts/{alert_id}", json={"action": "resolve"}).status_code == 404
