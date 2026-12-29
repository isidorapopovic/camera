from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from sqlalchemy import func, select

from backend.db.models import (
    Alert,
    Camera,
    DwellEvent,
    HourlyStoreMetric,
    HourlyZoneMetric,
    Product,
    PromotionSuggestion,
    SalesImportBatch,
    SalesLine,
    SalesTransaction,
    ShelfObservation,
    ShelfReference,
    Store,
    VisitEvent,
    Zone,
)
from backend.services.retention import run_retention_purge


def _seed_store_history(
    db,
    media_root: Path,
    *,
    name: str,
    retention_days: int,
    is_demo: bool,
    now_utc: datetime,
    old_days: int = 45,
    recent_days: int = 5,
) -> dict:
    store = Store(
        name=name,
        timezone="Europe/Belgrade",
        event_retention_days=retention_days,
        is_demo=is_demo,
    )
    db.add(store)
    db.flush()

    cam = Camera(
        store_id=store.id,
        name="Cam 1",
        source_type="file",
        source_ref="/clips/test.mp4",
        is_demo=is_demo,
    )
    db.add(cam)
    db.flush()

    entrance = Zone(
        store_id=store.id,
        camera_id=cam.id,
        name="Entrance",
        zone_type="entrance_line",
        polygon_norm=[[0.1, 0.5], [0.9, 0.5]],
        inward_vector=[0.0, -1.0],
        is_demo=is_demo,
    )
    shelf = Zone(
        store_id=store.id,
        camera_id=cam.id,
        name="Shelf A",
        zone_type="shelf",
        polygon_norm=[[0.1, 0.1], [0.5, 0.1], [0.5, 0.4], [0.1, 0.4]],
        is_demo=is_demo,
    )
    db.add_all([entrance, shelf])
    db.flush()

    old_ts = now_utc - timedelta(days=old_days)
    recent_ts = now_utc - timedelta(days=recent_days)

    # Raw events: old & recent
    old_visit = VisitEvent(
        event_id=uuid4(),
        store_id=store.id,
        camera_id=cam.id,
        zone_id=entrance.id,
        direction="inward",
        track_session_id=uuid4(),
        occurred_at_utc=old_ts,
        source_clock_type="video_pts",
        is_demo=is_demo,
    )
    recent_visit = VisitEvent(
        event_id=uuid4(),
        store_id=store.id,
        camera_id=cam.id,
        zone_id=entrance.id,
        direction="inward",
        track_session_id=uuid4(),
        occurred_at_utc=recent_ts,
        source_clock_type="video_pts",
        is_demo=is_demo,
    )
    old_dwell = DwellEvent(
        event_id=uuid4(),
        store_id=store.id,
        camera_id=cam.id,
        zone_id=shelf.id,
        track_session_id=uuid4(),
        entered_at_utc=old_ts,
        exited_at_utc=old_ts + timedelta(seconds=20),
        duration_sec=Decimal("20.00"),
        is_stop=True,
        is_engaged=True,
        is_demo=is_demo,
    )
    recent_dwell = DwellEvent(
        event_id=uuid4(),
        store_id=store.id,
        camera_id=cam.id,
        zone_id=shelf.id,
        track_session_id=uuid4(),
        entered_at_utc=recent_ts,
        exited_at_utc=recent_ts + timedelta(seconds=10),
        duration_sec=Decimal("10.00"),
        is_stop=True,
        is_engaged=False,
        is_demo=is_demo,
    )

    snap_dir = media_root / "snapshots" / str(store.id)
    alert_dir = media_root / "alerts" / str(store.id)
    ref_dir = media_root / "references" / str(store.id)
    snap_dir.mkdir(parents=True, exist_ok=True)
    alert_dir.mkdir(parents=True, exist_ok=True)
    ref_dir.mkdir(parents=True, exist_ok=True)

    old_snap = snap_dir / "old_snap.png"
    recent_snap = snap_dir / "recent_snap.png"
    old_alert_crop = alert_dir / "old_alert.png"
    recent_alert_crop = alert_dir / "recent_alert.png"
    old_ref_file = ref_dir / "full_ref.png"
    for p in (old_snap, recent_snap, old_alert_crop, recent_alert_crop, old_ref_file):
        p.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    old_epoch = old_ts.timestamp()
    recent_epoch = recent_ts.timestamp()
    os.utime(old_snap, (old_epoch, old_epoch))
    os.utime(old_alert_crop, (old_epoch, old_epoch))
    os.utime(old_ref_file, (old_epoch, old_epoch))
    os.utime(recent_snap, (recent_epoch, recent_epoch))
    os.utime(recent_alert_crop, (recent_epoch, recent_epoch))

    old_obs = ShelfObservation(
        event_id=uuid4(),
        store_id=store.id,
        camera_id=cam.id,
        zone_id=shelf.id,
        observed_at_utc=old_ts,
        state="empty",
        confidence_score=Decimal("0.9000"),
        unknown_reason=None,
        method_version="ref_v1",
        blurred_snapshot_path="/api/v1/media/alerts/old_alert.png",
        is_demo=is_demo,
    )
    recent_obs = ShelfObservation(
        event_id=uuid4(),
        store_id=store.id,
        camera_id=cam.id,
        zone_id=shelf.id,
        observed_at_utc=recent_ts,
        state="full",
        confidence_score=Decimal("0.9500"),
        unknown_reason=None,
        method_version="ref_v1",
        blurred_snapshot_path="/api/v1/media/alerts/recent_alert.png",
        is_demo=is_demo,
    )
    db.add_all([old_visit, recent_visit, old_dwell, recent_dwell, old_obs, recent_obs])
    db.flush()

    # Protected records that MUST survive retention purge
    ref_row = ShelfReference(
        zone_id=shelf.id,
        reference_type="full",
        image_path=str(old_ref_file),
        checksum_sha256="abc123",
        captured_at_utc=old_ts,
        is_active=True,
    )
    h_store = HourlyStoreMetric(
        store_id=store.id,
        bucket_start_utc=old_ts.replace(minute=0, second=0, microsecond=0),
        visits_inward=12,
        is_demo=is_demo,
    )
    h_zone = HourlyZoneMetric(
        store_id=store.id,
        zone_id=shelf.id,
        bucket_start_utc=old_ts.replace(minute=0, second=0, microsecond=0),
        stops_count=5,
        is_demo=is_demo,
    )
    prod = Product(
        store_id=store.id,
        sku=f"SKU-{uuid4().hex[:6]}",
        name="Coffee",
        category="Drinks",
        is_demo=is_demo,
    )
    db.add(prod)
    db.flush()
    batch = SalesImportBatch(
        store_id=store.id,
        filename="old.csv",
        file_sha256=uuid4().hex * 2,
        row_count=1,
        imported_count=1,
        error_count=0,
        status="completed",
        is_demo=is_demo,
    )
    db.add(batch)
    db.flush()
    tx = SalesTransaction(
        store_id=store.id,
        external_transaction_id=f"TX-{uuid4().hex[:6]}",
        occurred_at_utc=old_ts,
        import_batch_id=batch.id,
        is_demo=is_demo,
    )
    db.add(tx)
    db.flush()
    line = SalesLine(
        store_id=store.id,
        transaction_id=tx.id,
        product_id=prod.id,
        sku=prod.sku,
        product_name=prod.name,
        category=prod.category,
        quantity=Decimal("1.000"),
        unit_price=Decimal("4.50"),
        discount=Decimal("0.00"),
        net_amount=Decimal("4.50"),
        line_dedup_hash=uuid4().hex * 2,
        occurred_at_utc=old_ts,
        is_demo=is_demo,
    )
    alert = Alert(
        store_id=store.id,
        camera_id=cam.id,
        zone_id=shelf.id,
        alert_type="shelf_empty",
        severity="empty",
        status="resolved",
        opened_at_utc=old_ts,
        last_confirmed_at_utc=old_ts,
        trigger_observation_id=old_obs.id,
        is_demo=is_demo,
    )
    promo = PromotionSuggestion(
        store_id=store.id,
        zone_id=shelf.id,
        product_id=prod.id,
        rule_code="HIGH_DWELL_LOW_SALES",
        status="pending",
        title="Test promo",
        recommendation_text="Test",
        window_start_utc=old_ts,
        window_end_utc=recent_ts,
        sample_size_json={"stops_count": 50},
        evidence_json={"explanation": "test"},
        comparison_disclaimer="Directional zone-level evidence only.",
        is_demo=is_demo,
    )
    db.add_all([ref_row, h_store, h_zone, line, alert, promo])
    db.commit()

    return {
        "store": store,
        "shelf_id": shelf.id,
        "old_snap": old_snap,
        "recent_snap": recent_snap,
        "old_alert_crop": old_alert_crop,
        "recent_alert_crop": recent_alert_crop,
        "old_ref_file": old_ref_file,
    }


def test_deletes_only_raw_events_and_snapshots_older_than_store_retention_days(db_session, tmp_path: Path) -> None:
    now = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
    data = _seed_store_history(db_session, tmp_path, name="Live Store", retention_days=30, is_demo=False, now_utc=now)
    sid = data["store"].id

    report = run_retention_purge(db_session, tmp_path, now_utc=now, dry_run=False)
    stats = next(s for s in report.stores if s.store_id == sid)
    assert stats.visit_events_deleted == 1
    assert stats.dwell_events_deleted == 1
    assert stats.shelf_observations_deleted == 1
    assert stats.media_files_deleted == 2

    assert db_session.scalar(select(func.count(VisitEvent.id)).where(VisitEvent.store_id == sid)) == 1
    assert db_session.scalar(select(func.count(DwellEvent.id)).where(DwellEvent.store_id == sid)) == 1
    assert db_session.scalar(select(func.count(ShelfObservation.id)).where(ShelfObservation.store_id == sid)) == 1
    assert not data["old_snap"].exists()
    assert not data["old_alert_crop"].exists()
    assert data["recent_snap"].exists()
    assert data["recent_alert_crop"].exists()


def test_preserves_hourly_aggregates_shelf_references_sales_and_promos(db_session, tmp_path: Path) -> None:
    now = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
    data = _seed_store_history(db_session, tmp_path, name="Keep Store", retention_days=30, is_demo=False, now_utc=now)
    sid = data["store"].id

    run_retention_purge(db_session, tmp_path, now_utc=now, dry_run=False)

    assert db_session.scalar(select(func.count(HourlyStoreMetric.id)).where(HourlyStoreMetric.store_id == sid)) == 1
    assert db_session.scalar(select(func.count(HourlyZoneMetric.id)).where(HourlyZoneMetric.store_id == sid)) == 1
    assert db_session.scalar(select(func.count(ShelfReference.id)).where(ShelfReference.zone_id == data["shelf_id"])) == 1
    assert data["old_ref_file"].exists()
    assert db_session.scalar(select(func.count(SalesLine.id)).where(SalesLine.store_id == sid)) == 1
    assert db_session.scalar(select(func.count(SalesTransaction.id)).where(SalesTransaction.store_id == sid)) == 1
    assert db_session.scalar(select(func.count(PromotionSuggestion.id)).where(PromotionSuggestion.store_id == sid)) == 1
    # Alert row preserved; trigger_observation_id cleanly set NULL by FK ON DELETE SET NULL.
    alert = db_session.execute(select(Alert).where(Alert.store_id == sid)).scalar_one()
    assert alert.trigger_observation_id is None


def test_dry_run_reports_counts_without_deleting(db_session, tmp_path: Path) -> None:
    now = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
    data = _seed_store_history(db_session, tmp_path, name="Dry Run Store", retention_days=30, is_demo=False, now_utc=now)
    sid = data["store"].id

    report = run_retention_purge(db_session, tmp_path, now_utc=now, dry_run=True)
    assert report.dry_run is True
    stats = next(s for s in report.stores if s.store_id == sid)
    assert stats.visit_events_deleted == 1
    assert stats.dwell_events_deleted == 1
    assert stats.shelf_observations_deleted == 1
    assert stats.media_files_deleted == 2

    assert db_session.scalar(select(func.count(VisitEvent.id)).where(VisitEvent.store_id == sid)) == 2
    assert db_session.scalar(select(func.count(DwellEvent.id)).where(DwellEvent.store_id == sid)) == 2
    assert db_session.scalar(select(func.count(ShelfObservation.id)).where(ShelfObservation.store_id == sid)) == 2
    assert data["old_snap"].exists()
    assert data["old_alert_crop"].exists()


def test_respects_custom_retention_days_per_store(db_session, tmp_path: Path) -> None:
    now = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
    short_s = _seed_store_history(
        db_session, tmp_path, name="Short 7d", retention_days=7, is_demo=False, now_utc=now, old_days=20
    )
    long_s = _seed_store_history(
        db_session, tmp_path, name="Long 45d", retention_days=45, is_demo=False, now_utc=now, old_days=20
    )

    report = run_retention_purge(db_session, tmp_path, now_utc=now, dry_run=False)
    by_id = {s.store_id: s for s in report.stores}
    assert by_id[short_s["store"].id].visit_events_deleted == 1
    assert by_id[long_s["store"].id].visit_events_deleted == 0


def test_skips_demo_store_by_default_unless_include_demo_true(db_session, tmp_path: Path) -> None:
    now = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
    demo = _seed_store_history(db_session, tmp_path, name="Demo Store", retention_days=30, is_demo=True, now_utc=now)
    sid = demo["store"].id

    rep_default = run_retention_purge(db_session, tmp_path, now_utc=now, dry_run=False, include_demo=False)
    assert all(s.store_id != sid for s in rep_default.stores)
    assert db_session.scalar(select(func.count(VisitEvent.id)).where(VisitEvent.store_id == sid)) == 2

    rep_inc = run_retention_purge(db_session, tmp_path, now_utc=now, dry_run=False, include_demo=True)
    stats = next(s for s in rep_inc.stores if s.store_id == sid)
    assert stats.visit_events_deleted == 1


def test_retention_cli_dry_run_exits_zero(capsys) -> None:
    import json
    from backend.services.retention import main as retention_main

    rc = retention_main(["--dry-run"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["dry_run"] is True
    assert payload["include_demo"] is False
