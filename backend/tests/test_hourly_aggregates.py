from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.db.models import Alert, Camera, HourlyStoreMetric, HourlyZoneMetric, Store, Zone
from backend.main import create_app


def _seed(db: Session) -> tuple[Store, Camera, Zone, Zone]:
    store = Store(
        id=uuid4(),
        name="Agg Test Store",
        timezone="Europe/Belgrade",
        open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []},
        is_demo=False,
    )
    db.add(store)
    db.flush()
    cam = Camera(
        id=uuid4(),
        store_id=store.id,
        name="Aisle Cam",
        source_type="file",
        source_ref="aisle.mp4",
        status="online",
    )
    db.add(cam)
    db.flush()
    entrance = Zone(
        id=uuid4(),
        store_id=store.id,
        camera_id=cam.id,
        name="Door Line",
        zone_type="entrance_line",
        polygon_norm=[[0.1, 0.5], [0.9, 0.5]],
        inward_vector=[0.0, 1.0],
    )
    shelf = Zone(
        id=uuid4(),
        store_id=store.id,
        camera_id=cam.id,
        name="Tea Shelf",
        zone_type="shelf",
        polygon_norm=[[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]],
    )
    db.add_all([entrance, shelf])
    db.commit()
    return store, cam, entrance, shelf


def test_duplicate_event_does_not_double_count_hourly_metrics(clean_db: Session) -> None:
    store, cam, entrance, shelf = _seed(clean_db)
    headers = {"Authorization": f"Bearer {get_settings().ingest_api_key}"}

    events = [
        {
            "event_id": str(uuid4()),
            "schema_version": 1,
            "store_id": str(store.id),
            "camera_id": str(cam.id),
            "occurred_at_utc": "2026-12-29T09:10:00Z",
            "source_clock_type": "video_pts",
            "type": "visit_event",
            "payload": {"zone_id": str(entrance.id), "direction": "inward", "track_session_id": str(uuid4())},
        },
        {
            "event_id": str(uuid4()),
            "schema_version": 1,
            "store_id": str(store.id),
            "camera_id": str(cam.id),
            "occurred_at_utc": "2026-12-29T09:12:00Z",
            "source_clock_type": "video_pts",
            "type": "visit_event",
            "payload": {"zone_id": str(entrance.id), "direction": "inward", "track_session_id": str(uuid4())},
        },
        {
            "event_id": str(uuid4()),
            "schema_version": 1,
            "store_id": str(store.id),
            "camera_id": str(cam.id),
            "occurred_at_utc": "2026-12-29T09:20:00Z",
            "source_clock_type": "video_pts",
            "type": "visit_event",
            "payload": {"zone_id": str(entrance.id), "direction": "outward", "track_session_id": str(uuid4())},
        },
        {
            "event_id": str(uuid4()),
            "schema_version": 1,
            "store_id": str(store.id),
            "camera_id": str(cam.id),
            "occurred_at_utc": "2026-12-29T09:25:00Z",
            "source_clock_type": "video_pts",
            "type": "dwell_event",
            "payload": {
                "zone_id": str(shelf.id),
                "track_session_id": str(uuid4()),
                "entered_at_utc": "2026-12-29T09:24:40Z",
                "exited_at_utc": "2026-12-29T09:25:00Z",
                "duration_sec": 20.0,
                "is_stop": True,
                "is_engaged": True,
                "stitched_segments": 1,
            },
        },
    ]
    batch = {"schema_version": 1, "events": events}
    client = TestClient(create_app())

    r1 = client.post("/api/v1/ingest/events", headers=headers, json=batch)
    assert r1.status_code == 200
    assert len(r1.json()["accepted"]) == 4

    # Replay exact same batch
    r2 = client.post("/api/v1/ingest/events", headers=headers, json=batch)
    assert r2.status_code == 200
    assert len(r2.json()["duplicates"]) == 4
    assert r2.json()["accepted"] == []

    clean_db.expire_all()
    sm = clean_db.execute(
        select(HourlyStoreMetric).where(HourlyStoreMetric.store_id == store.id)
    ).scalar_one()
    assert sm.bucket_start_utc == datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)
    assert sm.visits_inward == 2
    assert sm.visits_outward == 1

    zm = clean_db.execute(
        select(HourlyZoneMetric).where(HourlyZoneMetric.zone_id == shelf.id)
    ).scalar_one()
    assert zm.bucket_start_utc == datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)
    assert zm.stops_count == 1
    assert zm.engaged_count == 1
    assert zm.total_dwell_sec == Decimal("20.00")


def test_non_stop_dwell_under_3s_does_not_increment_stops_count(clean_db: Session) -> None:
    store, cam, _entrance, shelf = _seed(clean_db)
    headers = {"Authorization": f"Bearer {get_settings().ingest_api_key}"}
    client = TestClient(create_app())
    batch = {
        "schema_version": 1,
        "events": [
            {
                "event_id": str(uuid4()),
                "schema_version": 1,
                "store_id": str(store.id),
                "camera_id": str(cam.id),
                "occurred_at_utc": "2026-12-29T10:05:00Z",
                "source_clock_type": "video_pts",
                "type": "dwell_event",
                "payload": {
                    "zone_id": str(shelf.id),
                    "track_session_id": str(uuid4()),
                    "entered_at_utc": "2026-12-29T10:04:58.500Z",
                    "exited_at_utc": "2026-12-29T10:05:00Z",
                    "duration_sec": 1.5,
                    "is_stop": False,
                    "is_engaged": False,
                    "stitched_segments": 1,
                },
            }
        ],
    }
    resp = client.post("/api/v1/ingest/events", headers=headers, json=batch)
    assert resp.status_code == 200
    assert len(resp.json()["accepted"]) == 1

    clean_db.expire_all()
    zm = clean_db.execute(
        select(HourlyZoneMetric).where(HourlyZoneMetric.zone_id == shelf.id)
    ).scalar_one()
    assert zm.stops_count == 0
    assert zm.engaged_count == 0
    assert zm.total_dwell_sec == Decimal("1.50")


def test_offline_heartbeat_increments_unknown_minutes_never_visits(clean_db: Session) -> None:
    store, cam, _entrance, shelf = _seed(clean_db)
    headers = {"Authorization": f"Bearer {get_settings().ingest_api_key}"}
    client = TestClient(create_app())

    r_off = client.post(
        "/api/v1/ingest/heartbeat",
        headers=headers,
        json={
            "camera_id": str(cam.id),
            "status": "offline",
            "processing_fps": 0.0,
            "inference_ms_p50": 0.0,
            "inference_ms_p95": 0.0,
            "reported_minutes": 1,
        },
    )
    assert r_off.status_code == 200

    clean_db.expire_all()
    sm = clean_db.execute(
        select(HourlyStoreMetric).where(HourlyStoreMetric.store_id == store.id)
    ).scalar_one()
    assert sm.unknown_minutes == 1
    assert sm.valid_camera_minutes == 0
    assert sm.visits_inward == 0

    zm = clean_db.execute(
        select(HourlyZoneMetric).where(HourlyZoneMetric.zone_id == shelf.id)
    ).scalar_one()
    assert zm.unknown_minutes == 1
    assert zm.valid_camera_minutes == 0

    alert = clean_db.execute(
        select(Alert).where(Alert.camera_id == cam.id, Alert.alert_type == "camera_offline")
    ).scalar_one()
    assert alert.status == "open"

    r_on = client.post(
        "/api/v1/ingest/heartbeat",
        headers=headers,
        json={
            "camera_id": str(cam.id),
            "status": "online",
            "processing_fps": 6.0,
            "inference_ms_p50": 32.0,
            "inference_ms_p95": 40.0,
            "reported_minutes": 1,
        },
    )
    assert r_on.status_code == 200
    clean_db.expire_all()
    sm2 = clean_db.execute(
        select(HourlyStoreMetric).where(HourlyStoreMetric.store_id == store.id)
    ).scalar_one()
    assert sm2.valid_camera_minutes == 1
    assert sm2.unknown_minutes == 1
    alert2 = clean_db.execute(select(Alert).where(Alert.id == alert.id)).scalar_one()
    assert alert2.status == "auto_resolved"
    assert alert2.resolved_at_utc is not None


def test_stale_camera_sweep_marks_offline_and_records_unknown(clean_db: Session) -> None:
    from backend.services.aggregates import mark_stale_cameras_offline

    store, cam, _entrance, _shelf = _seed(clean_db)
    now = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
    cam.last_heartbeat_utc = now - timedelta(seconds=120)
    clean_db.commit()

    marked = mark_stale_cameras_offline(clean_db, now_utc=now, stale_after_sec=60)
    assert marked == [cam.id]

    clean_db.expire_all()
    cam_refreshed = clean_db.get(Camera, cam.id)
    assert cam_refreshed is not None and cam_refreshed.status == "offline"
    alerts = clean_db.execute(select(Alert).where(Alert.camera_id == cam.id)).scalars().all()
    assert len(alerts) == 1
    assert alerts[0].alert_type == "camera_offline"
    assert alerts[0].status == "open"

    # Second sweep must be idempotent (camera already offline)
    assert mark_stale_cameras_offline(clean_db, now_utc=now + timedelta(seconds=10), stale_after_sec=60) == []


def test_utc_hour_truncation_keeps_dst_hours_distinct(clean_db: Session) -> None:
    store, cam, entrance, _shelf = _seed(clean_db)
    headers = {"Authorization": f"Bearer {get_settings().ingest_api_key}"}
    client = TestClient(create_app())

    batch = {
        "schema_version": 1,
        "events": [
            {
                "event_id": str(uuid4()),
                "schema_version": 1,
                "store_id": str(store.id),
                "camera_id": str(cam.id),
                "occurred_at_utc": "2026-10-25T00:30:00Z",
                "source_clock_type": "video_pts",
                "type": "visit_event",
                "payload": {"zone_id": str(entrance.id), "direction": "inward", "track_session_id": str(uuid4())},
            },
            {
                "event_id": str(uuid4()),
                "schema_version": 1,
                "store_id": str(store.id),
                "camera_id": str(cam.id),
                "occurred_at_utc": "2026-10-25T01:30:00Z",
                "source_clock_type": "video_pts",
                "type": "visit_event",
                "payload": {"zone_id": str(entrance.id), "direction": "inward", "track_session_id": str(uuid4())},
            },
        ],
    }
    resp = client.post("/api/v1/ingest/events", headers=headers, json=batch)
    assert resp.status_code == 200
    assert len(resp.json()["accepted"]) == 2

    rows = clean_db.execute(
        select(HourlyStoreMetric)
        .where(HourlyStoreMetric.store_id == store.id)
        .order_by(HourlyStoreMetric.bucket_start_utc)
    ).scalars().all()
    assert len(rows) == 2
    assert rows[0].bucket_start_utc == datetime(2026, 10, 25, 0, 0, tzinfo=timezone.utc)
    assert rows[1].bucket_start_utc == datetime(2026, 10, 25, 1, 0, tzinfo=timezone.utc)
