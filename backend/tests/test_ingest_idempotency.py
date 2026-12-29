from __future__ import annotations

import logging
from datetime import datetime, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from uvicorn.logging import AccessFormatter

from backend.auth.security import hash_password
from backend.config import get_settings
from backend.db.models import Camera, DwellEvent, Store, User, VisitEvent, Zone
from backend.logging import SecretRedactingFilter
from backend.main import create_app


def _seed_store_and_zones(db: Session) -> tuple[Store, Camera, Zone, Zone]:
    store = Store(
        id=uuid4(),
        name="Ingest Test Market",
        timezone="Europe/Belgrade",
        open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []},
        is_demo=False,
    )
    db.add(store)
    db.flush()
    owner = User(
        id=uuid4(),
        store_id=store.id,
        email=f"owner-{uuid4().hex[:6]}@ingest.local",
        password_hash=hash_password("OwnerPass!2026"),
        role="owner",
        is_active=True,
    )
    cam = Camera(
        id=uuid4(),
        store_id=store.id,
        name="Door Cam",
        source_type="file",
        source_ref="door.mp4",
        status="online",
    )
    db.add_all([owner, cam])
    db.flush()
    entrance = Zone(
        id=uuid4(),
        store_id=store.id,
        camera_id=cam.id,
        name="Entrance Line",
        zone_type="entrance_line",
        polygon_norm=[[0.1, 0.5], [0.9, 0.5]],
        inward_vector=[0.0, 1.0],
    )
    shelf = Zone(
        id=uuid4(),
        store_id=store.id,
        camera_id=cam.id,
        name="Coffee Shelf",
        zone_type="shelf",
        polygon_norm=[[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]],
    )
    db.add_all([entrance, shelf])
    db.commit()
    return store, cam, entrance, shelf


def _visit_envelope(store_id, camera_id, zone_id, *, event_id=None, schema_version=1, direction="inward") -> dict:
    return {
        "event_id": str(event_id or uuid4()),
        "schema_version": schema_version,
        "store_id": str(store_id),
        "camera_id": str(camera_id),
        "occurred_at_utc": "2026-12-29T09:15:30.250Z",
        "source_clock_type": "video_pts",
        "type": "visit_event",
        "payload": {
            "zone_id": str(zone_id),
            "direction": direction,
            "track_session_id": str(uuid4()),
        },
    }


def _dwell_envelope(store_id, camera_id, zone_id, *, event_id=None, duration_sec=8.5, is_stop=True, is_engaged=False) -> dict:
    return {
        "event_id": str(event_id or uuid4()),
        "schema_version": 1,
        "store_id": str(store_id),
        "camera_id": str(camera_id),
        "occurred_at_utc": "2026-12-29T09:16:00.000Z",
        "source_clock_type": "video_pts",
        "type": "dwell_event",
        "payload": {
            "zone_id": str(zone_id),
            "track_session_id": str(uuid4()),
            "entered_at_utc": "2026-12-29T09:15:51.500Z",
            "exited_at_utc": "2026-12-29T09:16:00.000Z",
            "duration_sec": duration_sec,
            "is_stop": is_stop,
            "is_engaged": is_engaged,
            "stitched_segments": 2,
            "is_anomaly": False,
        },
    }


def test_first_ingest_accepts_and_second_replay_marks_duplicate(clean_db: Session) -> None:
    store, cam, entrance, shelf = _seed_store_and_zones(clean_db)
    v_ev = _visit_envelope(store.id, cam.id, entrance.id)
    d_ev = _dwell_envelope(store.id, cam.id, shelf.id)
    batch = {"schema_version": 1, "events": [v_ev, d_ev]}
    headers = {"Authorization": f"Bearer {get_settings().ingest_api_key}"}

    client = TestClient(create_app())
    r1 = client.post("/api/v1/ingest/events", headers=headers, json=batch)
    assert r1.status_code == 200
    body1 = r1.json()
    assert set(body1["accepted"]) == {v_ev["event_id"], d_ev["event_id"]}
    assert body1["duplicates"] == []
    assert body1["rejected"] == []

    r2 = client.post("/api/v1/ingest/events", headers=headers, json=batch)
    assert r2.status_code == 200
    body2 = r2.json()
    assert body2["accepted"] == []
    assert set(body2["duplicates"]) == {v_ev["event_id"], d_ev["event_id"]}
    assert body2["rejected"] == []

    assert clean_db.scalar(select(func.count()).select_from(VisitEvent)) == 1
    assert clean_db.scalar(select(func.count()).select_from(DwellEvent)) == 1


def test_unknown_schema_version_rejected_without_aborting_valid_events(clean_db: Session) -> None:
    store, cam, entrance, _shelf = _seed_store_and_zones(clean_db)
    bad = _visit_envelope(store.id, cam.id, entrance.id, schema_version=99)
    good = _visit_envelope(store.id, cam.id, entrance.id, schema_version=1)
    headers = {"Authorization": f"Bearer {get_settings().ingest_api_key}"}

    client = TestClient(create_app())
    resp = client.post("/api/v1/ingest/events", headers=headers, json={"schema_version": 1, "events": [bad, good]})
    assert resp.status_code == 200
    body = resp.json()
    assert body["accepted"] == [good["event_id"]]
    assert body["duplicates"] == []
    assert len(body["rejected"]) == 1
    assert body["rejected"][0]["event_id"] == bad["event_id"]
    assert "schema_version" in body["rejected"][0]["reason"]


def test_missing_or_wrong_ingest_key_returns_401(clean_db: Session) -> None:
    store, cam, entrance, _shelf = _seed_store_and_zones(clean_db)
    payload = {"schema_version": 1, "events": [_visit_envelope(store.id, cam.id, entrance.id)]}
    client = TestClient(create_app())

    assert client.post("/api/v1/ingest/events", json=payload).status_code == 401
    assert (
        client.post(
            "/api/v1/ingest/events",
            headers={"Authorization": "Bearer wrong-key"},
            json=payload,
        ).status_code
        == 401
    )


def test_event_camera_store_mismatch_rejected(clean_db: Session) -> None:
    store, cam, entrance, _shelf = _seed_store_and_zones(clean_db)
    other_store = Store(
        id=uuid4(),
        name="Other Store",
        timezone="Europe/Belgrade",
        open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []},
    )
    clean_db.add(other_store)
    clean_db.commit()

    bad = _visit_envelope(other_store.id, cam.id, entrance.id)
    headers = {"Authorization": f"Bearer {get_settings().ingest_api_key}"}
    client = TestClient(create_app())
    resp = client.post("/api/v1/ingest/events", headers=headers, json={"schema_version": 1, "events": [bad]})
    assert resp.status_code == 200
    body = resp.json()
    assert body["accepted"] == []
    assert len(body["rejected"]) == 1
    assert body["rejected"][0]["event_id"] == bad["event_id"]
    assert clean_db.scalar(select(func.count()).select_from(VisitEvent)) == 0


def test_uvicorn_access_log_redacts_secrets_without_unpack_error() -> None:
    flt = SecretRedactingFilter(secrets=["SuperSecretToken99"])
    fmt = AccessFormatter('%(client_addr)s - "%(request_line)s" %(status_code)s')
    record = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s HTTP/%s" %d',
        args=("127.0.0.1:50000", "GET", "/api/v1/health?token=SuperSecretToken99", "1.1", 200),
        exc_info=None,
    )
    assert flt.filter(record) is True
    formatted = fmt.format(record)
    assert "SuperSecretToken99" not in formatted
    assert "[REDACTED]" in formatted
    assert "200" in formatted
