from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from backend.db.models import Alert, Camera, HourlyStoreMetric, HourlyZoneMetric, Zone


def truncate_to_utc_hour(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    utc = ts.astimezone(timezone.utc)
    return utc.replace(minute=0, second=0, microsecond=0)


def apply_visit_to_hourly(
    db: Session,
    *,
    store_id: UUID,
    occurred_at_utc: datetime,
    direction: str,
    is_demo: bool = False,
) -> None:
    bucket = truncate_to_utc_hour(occurred_at_utc)
    inward_inc = 1 if direction == "inward" else 0
    outward_inc = 1 if direction == "outward" else 0
    now = datetime.now(tz=timezone.utc)

    stmt = pg_insert(HourlyStoreMetric).values(
        store_id=store_id,
        bucket_start_utc=bucket,
        visits_inward=inward_inc,
        visits_outward=outward_inc,
        is_demo=is_demo,
        updated_at_utc=now,
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_hourly_store_bucket",
        set_={
            "visits_inward": HourlyStoreMetric.visits_inward + inward_inc,
            "visits_outward": HourlyStoreMetric.visits_outward + outward_inc,
            "updated_at_utc": now,
        },
    )
    db.execute(stmt)


def apply_sales_to_hourly(
    db: Session,
    *,
    store_id: UUID,
    occurred_at_utc: datetime,
    units_delta: Decimal,
    net_amount_delta: Decimal,
    tx_count_delta: int,
    is_demo: bool = False,
) -> None:
    bucket = truncate_to_utc_hour(occurred_at_utc)
    now = datetime.now(tz=timezone.utc)
    stmt = pg_insert(HourlyStoreMetric).values(
        store_id=store_id,
        bucket_start_utc=bucket,
        sales_units=units_delta,
        sales_net_amount=net_amount_delta,
        transaction_count=tx_count_delta,
        is_demo=is_demo,
        updated_at_utc=now,
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_hourly_store_bucket",
        set_={
            "sales_units": HourlyStoreMetric.sales_units + units_delta,
            "sales_net_amount": HourlyStoreMetric.sales_net_amount + net_amount_delta,
            "transaction_count": HourlyStoreMetric.transaction_count + tx_count_delta,
            "updated_at_utc": now,
        },
    )
    db.execute(stmt)


def apply_dwell_to_hourly(
    db: Session,
    *,
    store_id: UUID,
    zone_id: UUID,
    entered_at_utc: datetime,
    duration_sec: Decimal,
    is_stop: bool,
    is_engaged: bool,
    is_demo: bool = False,
) -> None:
    bucket = truncate_to_utc_hour(entered_at_utc)
    stop_inc = 1 if is_stop else 0
    engaged_inc = 1 if is_engaged else 0
    now = datetime.now(tz=timezone.utc)

    stmt = pg_insert(HourlyZoneMetric).values(
        store_id=store_id,
        zone_id=zone_id,
        bucket_start_utc=bucket,
        stops_count=stop_inc,
        engaged_count=engaged_inc,
        total_dwell_sec=duration_sec,
        is_demo=is_demo,
        updated_at_utc=now,
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_hourly_zone_bucket",
        set_={
            "stops_count": HourlyZoneMetric.stops_count + stop_inc,
            "engaged_count": HourlyZoneMetric.engaged_count + engaged_inc,
            "total_dwell_sec": HourlyZoneMetric.total_dwell_sec + duration_sec,
            "updated_at_utc": now,
        },
    )
    db.execute(stmt)


def apply_shelf_observation_to_hourly(
    db: Session,
    *,
    store_id: UUID,
    zone_id: UUID,
    observed_at_utc: datetime,
    state: str,
    is_demo: bool = False,
) -> None:
    bucket = truncate_to_utc_hour(observed_at_utc)
    full_inc = 1 if state == "full" else 0
    low_inc = 1 if state == "low" else 0
    empty_inc = 1 if state == "empty" else 0
    unknown_inc = 1 if state == "unknown" else 0
    now = datetime.now(tz=timezone.utc)

    stmt = pg_insert(HourlyZoneMetric).values(
        store_id=store_id,
        zone_id=zone_id,
        bucket_start_utc=bucket,
        shelf_checks_full=full_inc,
        shelf_checks_low=low_inc,
        shelf_checks_empty=empty_inc,
        shelf_checks_unknown=unknown_inc,
        is_demo=is_demo,
        updated_at_utc=now,
    )
    stmt = stmt.on_conflict_do_update(
        constraint="uq_hourly_zone_bucket",
        set_={
            "shelf_checks_full": HourlyZoneMetric.shelf_checks_full + full_inc,
            "shelf_checks_low": HourlyZoneMetric.shelf_checks_low + low_inc,
            "shelf_checks_empty": HourlyZoneMetric.shelf_checks_empty + empty_inc,
            "shelf_checks_unknown": HourlyZoneMetric.shelf_checks_unknown + unknown_inc,
            "updated_at_utc": now,
        },
    )
    db.execute(stmt)


def record_camera_minute(
    db: Session,
    *,
    store_id: UUID,
    camera_id: UUID,
    bucket_start_utc: datetime,
    is_valid: bool,
    minutes: int = 1,
    is_demo: bool = False,
) -> None:
    if minutes <= 0:
        return
    bucket = truncate_to_utc_hour(bucket_start_utc)
    valid_inc = minutes if is_valid else 0
    unknown_inc = 0 if is_valid else minutes
    now = datetime.now(tz=timezone.utc)

    store_stmt = pg_insert(HourlyStoreMetric).values(
        store_id=store_id,
        bucket_start_utc=bucket,
        valid_camera_minutes=valid_inc,
        unknown_minutes=unknown_inc,
        is_demo=is_demo,
        updated_at_utc=now,
    )
    store_stmt = store_stmt.on_conflict_do_update(
        constraint="uq_hourly_store_bucket",
        set_={
            "valid_camera_minutes": HourlyStoreMetric.valid_camera_minutes + valid_inc,
            "unknown_minutes": HourlyStoreMetric.unknown_minutes + unknown_inc,
            "updated_at_utc": now,
        },
    )
    db.execute(store_stmt)

    zone_ids = db.execute(
        select(Zone.id).where(
            Zone.store_id == store_id,
            Zone.camera_id == camera_id,
            Zone.is_active.is_(True),
            Zone.zone_type.in_(("aisle", "shelf")),
        )
    ).scalars().all()
    for zone_id in zone_ids:
        zone_stmt = pg_insert(HourlyZoneMetric).values(
            store_id=store_id,
            zone_id=zone_id,
            bucket_start_utc=bucket,
            valid_camera_minutes=valid_inc,
            unknown_minutes=unknown_inc,
            is_demo=is_demo,
            updated_at_utc=now,
        )
        zone_stmt = zone_stmt.on_conflict_do_update(
            constraint="uq_hourly_zone_bucket",
            set_={
                "valid_camera_minutes": HourlyZoneMetric.valid_camera_minutes + valid_inc,
                "unknown_minutes": HourlyZoneMetric.unknown_minutes + unknown_inc,
                "updated_at_utc": now,
            },
        )
        db.execute(zone_stmt)


def sync_camera_health_alert(
    db: Session,
    *,
    cam: Camera,
    status: str,
    now_utc: datetime,
) -> None:
    if status in ("offline", "degraded"):
        alert_type = "camera_offline" if status == "offline" else "camera_degraded"
        existing = db.execute(
            select(Alert).where(
                Alert.camera_id == cam.id,
                Alert.alert_type == alert_type,
                Alert.status.in_(("open", "acknowledged")),
            )
        ).scalar_one_or_none()
        if existing is not None:
            existing.last_confirmed_at_utc = now_utc
        else:
            db.add(
                Alert(
                    store_id=cam.store_id,
                    camera_id=cam.id,
                    zone_id=None,
                    alert_type=alert_type,
                    severity="warning",
                    status="open",
                    opened_at_utc=now_utc,
                    last_confirmed_at_utc=now_utc,
                    is_demo=cam.is_demo,
                )
            )
    elif status == "online":
        open_alerts = db.execute(
            select(Alert).where(
                Alert.camera_id == cam.id,
                Alert.alert_type.in_(("camera_offline", "camera_degraded")),
                Alert.status.in_(("open", "acknowledged")),
            )
        ).scalars().all()
        for alert in open_alerts:
            alert.status = "auto_resolved"
            alert.resolved_at_utc = now_utc
            alert.last_confirmed_at_utc = now_utc


def mark_stale_cameras_offline(
    db: Session,
    *,
    now_utc: datetime,
    stale_after_sec: int = 60,
) -> list[UUID]:
    cutoff = now_utc - timedelta(seconds=stale_after_sec)
    stale = db.execute(
        select(Camera).where(
            Camera.status == "online",
            Camera.last_heartbeat_utc.is_not(None),
            Camera.last_heartbeat_utc < cutoff,
        )
    ).scalars().all()
    marked_ids: list[UUID] = []
    for cam in stale:
        cam.status = "offline"
        record_camera_minute(
            db,
            store_id=cam.store_id,
            camera_id=cam.id,
            bucket_start_utc=now_utc,
            is_valid=False,
            minutes=1,
            is_demo=cam.is_demo,
        )
        sync_camera_health_alert(db, cam=cam, status="offline", now_utc=now_utc)
        marked_ids.append(cam.id)
    if marked_ids:
        db.commit()
    return marked_ids
