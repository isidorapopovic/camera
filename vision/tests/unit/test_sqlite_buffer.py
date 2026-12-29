from __future__ import annotations

import threading
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import httpx

from vision.buffer.shipper import EventShipper
from vision.buffer.sqlite_buffer import SqliteEventBuffer
from vision.interfaces import EventBuffer
from vision.models import EventEnvelope


def _make_event(
    *,
    event_id: UUID | None = None,
    event_type: str = "visit_event",
    occurred_at_utc: datetime | None = None,
    payload: dict | None = None,
) -> EventEnvelope:
    return EventEnvelope(
        event_id=event_id or uuid4(),
        schema_version=1,
        store_id=uuid4(),
        camera_id=uuid4(),
        occurred_at_utc=occurred_at_utc or datetime(2026, 12, 29, 9, 15, 30, 250000, tzinfo=timezone.utc),
        source_clock_type="video_pts",
        type=event_type,  # type: ignore[arg-type]
        payload=payload
        or {
            "zone_id": str(uuid4()),
            "direction": "inward",
            "track_session_id": str(uuid4()),
        },
    )


def test_events_survive_reopen(tmp_path: Path) -> None:
    db_path = tmp_path / "events.db"
    buf = SqliteEventBuffer(db_path)
    assert isinstance(buf, EventBuffer)
    assert buf.journal_mode() == "wal"

    e1 = _make_event(event_type="visit_event")
    e2 = _make_event(
        event_type="dwell_event",
        payload={
            "zone_id": str(uuid4()),
            "track_session_id": str(uuid4()),
            "entered_at_utc": "2026-12-29T09:15:12.100Z",
            "exited_at_utc": "2026-12-29T09:15:20.100Z",
            "duration_sec": 8.0,
            "is_stop": True,
            "is_engaged": False,
            "stitched_segments": 2,
            "is_anomaly": False,
        },
    )
    e3 = _make_event(event_type="visit_event")
    for ev in (e1, e2, e3):
        buf.enqueue(ev)
    assert buf.pending_count() == 3
    buf.close()

    reopened = SqliteEventBuffer(db_path)
    try:
        assert reopened.journal_mode() == "wal"
        assert reopened.pending_count() == 3
        batch = reopened.dequeue_batch(limit=10)
        assert [ev.event_id for ev in batch] == [e1.event_id, e2.event_id, e3.event_id]
        assert batch[0].occurred_at_utc == e1.occurred_at_utc
        assert batch[0].type == "visit_event"
        assert batch[1].type == "dwell_event"
        assert batch[1].payload["stitched_segments"] == 2
        assert batch[2].store_id == e3.store_id
        assert batch[2].camera_id == e3.camera_id
    finally:
        reopened.close()


def test_duplicate_event_id_enqueue_is_idempotent(tmp_path: Path) -> None:
    buf = SqliteEventBuffer(tmp_path / "events.db")
    try:
        ev = _make_event()
        buf.enqueue(ev)
        buf.enqueue(ev)
        assert buf.pending_count() == 1
    finally:
        buf.close()


def test_concurrent_enqueue_and_dequeue_no_lock_errors(tmp_path: Path) -> None:
    buf = SqliteEventBuffer(tmp_path / "events.db")
    errors: list[BaseException] = []
    done = threading.Event()
    total = 100

    def producer() -> None:
        try:
            for _ in range(total):
                buf.enqueue(_make_event())
        except BaseException as exc:
            errors.append(exc)
        finally:
            done.set()

    def consumer() -> None:
        acked = 0
        try:
            while acked < total:
                batch = buf.dequeue_batch(limit=10)
                if batch:
                    buf.mark_acked([ev.event_id for ev in batch])
                    acked += len(batch)
                elif done.is_set() and buf.pending_count() == 0:
                    break
        except BaseException as exc:
            errors.append(exc)

    try:
        t_prod = threading.Thread(target=producer)
        t_cons = threading.Thread(target=consumer)
        t_prod.start()
        t_cons.start()
        t_prod.join(timeout=15)
        t_cons.join(timeout=15)
        assert not t_prod.is_alive()
        assert not t_cons.is_alive()
        assert errors == []
        assert buf.pending_count() == 0
    finally:
        buf.close()


def test_shipper_backs_off_on_500_and_acks_accepted_plus_duplicates(tmp_path: Path) -> None:
    buf = SqliteEventBuffer(tmp_path / "events.db")
    e1 = _make_event()
    e2 = _make_event()
    buf.enqueue(e1)
    buf.enqueue(e2)

    calls = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.headers.get("Authorization") == "Bearer test-ingest-key"
        assert request.url.path == "/api/v1/ingest/events"
        if calls in (1, 2):
            return httpx.Response(503, json={"detail": "api unavailable"})
        return httpx.Response(
            200,
            json={
                "accepted": [str(e1.event_id)],
                "duplicates": [str(e2.event_id)],
                "rejected": [],
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    shipper = EventShipper(
        buffer=buf,
        api_url="http://backend.local",
        ingest_api_key="test-ingest-key",
        batch_size=10,
        min_backoff_sec=1.0,
        max_backoff_sec=8.0,
        client=client,
        sleep_fn=sleeps.append,
    )
    try:
        res1 = shipper.ship_once()
        assert res1.failed_count == 2
        assert res1.acked_count == 0
        assert res1.backoff_sec == 1.0
        assert buf.pending_count() == 2

        res1b = shipper.ship_once()
        assert res1b.failed_count == 2
        assert res1b.backoff_sec == 2.0
        assert buf.pending_count() == 2

        res2 = shipper.ship_once()
        assert res2.acked_count == 2
        assert res2.duplicate_count == 1
        assert res2.failed_count == 0
        assert res2.backoff_sec == 1.0
        assert buf.pending_count() == 0
    finally:
        shipper.close()
        client.close()
        buf.close()


def test_shipper_preserves_rejected_events_without_blocking_new_events(tmp_path: Path) -> None:
    buf = SqliteEventBuffer(tmp_path / "events.db")
    e1 = _make_event()
    e2 = _make_event()
    buf.enqueue(e1)
    buf.enqueue(e2)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "accepted": [str(e2.event_id)],
                "duplicates": [],
                "rejected": [{"event_id": str(e1.event_id), "reason": "camera_store_mismatch"}],
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    shipper = EventShipper(
        buffer=buf,
        api_url="http://backend.local",
        ingest_api_key="test-ingest-key",
        client=client,
    )
    try:
        res = shipper.ship_once()
        assert res.acked_count == 1
        assert res.rejected_count == 1
        assert buf.pending_count() == 1

        # Newly enqueued event must come BEFORE the previously rejected event (retry_count=0 < 1).
        e3 = _make_event()
        buf.enqueue(e3)
        ordered = buf.dequeue_batch(limit=10)
        assert [ev.event_id for ev in ordered] == [e3.event_id, e1.event_id]
    finally:
        shipper.close()
        client.close()
        buf.close()
