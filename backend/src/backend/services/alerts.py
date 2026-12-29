from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import desc, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.db.models import (
    Alert,
    Camera,
    ShelfHysteresisState,
    ShelfObservation,
    ShelfReference,
    User,
    Zone,
)
from backend.services.aggregates import sync_camera_health_alert
from backend.services.shelf_references import reference_public_url

N_OPEN = 3
M_CLOSE = 2
FALSE_ALARM_COOLDOWN_SEC = 7200
MAX_OCCLUSION_FREEZE_SEC = 600

_SEVERITY_RANK: dict[str, int] = {
    "shelf_low": 1,
    "shelf_empty": 2,
}


def _alert_severity(alert_type: str) -> str:
    if alert_type == "shelf_empty":
        return "empty"
    if alert_type == "shelf_low":
        return "low"
    return "warning"


def serialize_alert(db: Session, alert: Alert) -> dict:
    cam = db.get(Camera, alert.camera_id)
    zone = db.get(Zone, alert.zone_id) if alert.zone_id is not None else None
    blurred_url: str | None = None
    if alert.trigger_observation_id is not None:
        obs = db.get(ShelfObservation, alert.trigger_observation_id)
        if obs is not None and obs.blurred_snapshot_path:
            blurred_url = obs.blurred_snapshot_path
    return {
        "id": str(alert.id),
        "store_id": str(alert.store_id),
        "camera_id": str(alert.camera_id),
        "camera_name": cam.name if cam else "Unknown camera",
        "zone_id": str(alert.zone_id) if alert.zone_id else None,
        "zone_name": zone.name if zone else None,
        "alert_type": alert.alert_type,
        "severity": alert.severity,
        "status": alert.status,
        "opened_at_utc": alert.opened_at_utc.isoformat().replace("+00:00", "Z"),
        "last_confirmed_at_utc": alert.last_confirmed_at_utc.isoformat().replace("+00:00", "Z"),
        "acknowledged_at_utc": (
            alert.acknowledged_at_utc.isoformat().replace("+00:00", "Z")
            if alert.acknowledged_at_utc
            else None
        ),
        "resolved_at_utc": (
            alert.resolved_at_utc.isoformat().replace("+00:00", "Z")
            if alert.resolved_at_utc
            else None
        ),
        "resolution_note": alert.resolution_note,
        "blurred_snapshot_url": blurred_url,
        "is_demo": alert.is_demo,
    }


def _lock_hysteresis_state(db: Session, zone_id: UUID) -> ShelfHysteresisState:
    db.execute(
        pg_insert(ShelfHysteresisState)
        .values(zone_id=zone_id)
        .on_conflict_do_nothing(index_elements=["zone_id"])
    )
    return db.execute(
        select(ShelfHysteresisState)
        .where(ShelfHysteresisState.zone_id == zone_id)
        .with_for_update()
    ).scalar_one()


def _is_suppressed_by_cooldown(state: ShelfHysteresisState, candidate: str, ts: datetime) -> bool:
    if state.cooldown_until_utc is None or state.cooldown_alert_type is None:
        return False
    if ts >= state.cooldown_until_utc:
        state.cooldown_until_utc = None
        state.cooldown_alert_type = None
        return False
    return _SEVERITY_RANK.get(candidate, 0) <= _SEVERITY_RANK.get(state.cooldown_alert_type, 0)


def _get_open_shelf_alert(db: Session, zone_id: UUID) -> Alert | None:
    return db.execute(
        select(Alert).where(
            Alert.zone_id == zone_id,
            Alert.alert_type.in_(("shelf_low", "shelf_empty")),
            Alert.status.in_(("open", "acknowledged")),
        )
    ).scalar_one_or_none()


def _open_camera_degraded(db: Session, cam: Camera, ts: datetime) -> list[dict]:
    sync_camera_health_alert(db, cam=cam, status="degraded", now_utc=ts)
    db.flush()
    alert = db.execute(
        select(Alert).where(
            Alert.camera_id == cam.id,
            Alert.alert_type == "camera_degraded",
            Alert.status.in_(("open", "acknowledged")),
        )
    ).scalar_one_or_none()
    return [serialize_alert(db, alert)] if alert is not None else []


def process_shelf_observation(
    db: Session,
    obs: ShelfObservation,
    cam: Camera,
) -> list[dict]:
    """Run atomic DB-locked shelf hysteresis and return serialized alert updates for SSE."""
    state = _lock_hysteresis_state(db, obs.zone_id)
    ts = obs.observed_at_utc
    state.updated_at_utc = ts
    changed: list[dict] = []

    if obs.state == "unknown":
        if obs.unknown_reason == "occluded_by_person":
            if state.occlusion_started_at_utc is None:
                state.occlusion_started_at_utc = ts
            elif (ts - state.occlusion_started_at_utc).total_seconds() > MAX_OCCLUSION_FREEZE_SEC:
                # Locked decision: prolonged occlusion (>600s) resets counters & emits camera_degraded
                state.open_count = 0
                state.close_count = 0
                state.pending_alert_type = None
                changed.extend(_open_camera_degraded(db, cam, ts))
        elif obs.unknown_reason == "camera_moved":
            changed.extend(_open_camera_degraded(db, cam, ts))
        return changed

    # Valid non-unknown reading clears occlusion timer.
    state.occlusion_started_at_utc = None
    open_alert = _get_open_shelf_alert(db, obs.zone_id)

    if obs.state == "full":
        state.open_count = 0
        state.pending_alert_type = None
        if open_alert is not None:
            state.close_count += 1
            if state.close_count >= M_CLOSE:
                open_alert.status = "auto_resolved"
                open_alert.resolved_at_utc = ts
                open_alert.last_confirmed_at_utc = ts
                state.close_count = 0
                db.flush()
                changed.append(serialize_alert(db, open_alert))
        return changed

    # LOW or EMPTY
    state.close_count = 0
    candidate = "shelf_empty" if obs.state == "empty" else "shelf_low"

    if open_alert is not None:
        if _SEVERITY_RANK[candidate] > _SEVERITY_RANK[open_alert.alert_type]:
            if state.pending_alert_type == candidate:
                state.open_count += 1
            else:
                state.pending_alert_type = candidate
                state.open_count = 1
            if state.open_count >= N_OPEN:
                open_alert.alert_type = candidate
                open_alert.severity = _alert_severity(candidate)
                open_alert.last_confirmed_at_utc = ts
                if obs.blurred_snapshot_path:
                    open_alert.trigger_observation_id = obs.id
                state.open_count = 0
                state.pending_alert_type = None
                db.flush()
                changed.append(serialize_alert(db, open_alert))
                return changed
        else:
            state.open_count = 0
            state.pending_alert_type = None
        open_alert.last_confirmed_at_utc = ts
        if obs.blurred_snapshot_path and open_alert.trigger_observation_id is None:
            open_alert.trigger_observation_id = obs.id
        db.flush()
        changed.append(serialize_alert(db, open_alert))
        return changed

    if _is_suppressed_by_cooldown(state, candidate, ts):
        state.open_count = 0
        state.pending_alert_type = None
        return changed

    if state.pending_alert_type == candidate:
        state.open_count += 1
    else:
        state.pending_alert_type = candidate
        state.open_count = 1

    if state.open_count >= N_OPEN:
        state.open_count = 0
        state.pending_alert_type = None
        new_alert = Alert(
            store_id=obs.store_id,
            camera_id=obs.camera_id,
            zone_id=obs.zone_id,
            alert_type=candidate,
            severity=_alert_severity(candidate),
            status="open",
            opened_at_utc=ts,
            last_confirmed_at_utc=ts,
            trigger_observation_id=obs.id,
            is_demo=cam.is_demo,
        )
        try:
            with db.begin_nested():
                db.add(new_alert)
                db.flush()
            changed.append(serialize_alert(db, new_alert))
        except IntegrityError:
            existing = _get_open_shelf_alert(db, obs.zone_id)
            if existing is not None:
                existing.last_confirmed_at_utc = ts
                db.flush()
                changed.append(serialize_alert(db, existing))

    return changed


def list_alerts(
    db: Session,
    *,
    store_id: UUID,
    status_filter: str | None = None,
    zone_id: UUID | None = None,
    limit: int = 100,
) -> list[dict]:
    stmt = select(Alert).where(Alert.store_id == store_id)
    if status_filter == "open":
        stmt = stmt.where(Alert.status.in_(("open", "acknowledged")))
    elif status_filter == "resolved":
        stmt = stmt.where(Alert.status.in_(("resolved", "auto_resolved", "false_alarm")))
    elif status_filter:
        stmt = stmt.where(Alert.status == status_filter)
    if zone_id is not None:
        stmt = stmt.where(Alert.zone_id == zone_id)
    stmt = stmt.order_by(desc(Alert.opened_at_utc)).limit(max(1, min(limit, 500)))
    rows = db.execute(stmt).scalars().all()
    return [serialize_alert(db, a) for a in rows]


def apply_alert_action(
    db: Session,
    *,
    store_id: UUID,
    alert_id: UUID,
    user: User,
    action: str,
    note: str | None = None,
) -> dict:
    alert = db.execute(
        select(Alert)
        .where(Alert.id == alert_id, Alert.store_id == store_id)
        .with_for_update()
    ).scalar_one_or_none()
    if alert is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found")
    if alert.status not in ("open", "acknowledged"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Alert is already closed with status '{alert.status}'",
        )

    now = datetime.now(tz=timezone.utc)
    if action == "acknowledge":
        alert.status = "acknowledged"
        alert.acknowledged_by_user_id = user.id
        alert.acknowledged_at_utc = now
        if note is not None:
            alert.resolution_note = note
    elif action == "resolve":
        alert.status = "resolved"
        alert.resolved_by_user_id = user.id
        alert.resolved_at_utc = now
        alert.resolution_note = note
        if alert.zone_id is not None:
            st = _lock_hysteresis_state(db, alert.zone_id)
            st.open_count = 0
            st.close_count = 0
            st.pending_alert_type = None
    elif action == "false_alarm":
        alert.status = "false_alarm"
        alert.resolved_by_user_id = user.id
        alert.resolved_at_utc = now
        alert.resolution_note = note
        if alert.zone_id is not None and alert.alert_type in ("shelf_low", "shelf_empty"):
            st = _lock_hysteresis_state(db, alert.zone_id)
            st.open_count = 0
            st.close_count = 0
            st.pending_alert_type = None
            st.cooldown_alert_type = alert.alert_type
            st.cooldown_until_utc = now + timedelta(seconds=FALSE_ALARM_COOLDOWN_SEC)
    else:
        raise HTTPException(status_code=422, detail="Unsupported alert action")

    db.commit()
    db.refresh(alert)
    return serialize_alert(db, alert)


def list_shelves_status(db: Session, *, store_id: UUID) -> list[dict]:
    zones = db.execute(
        select(Zone).where(
            Zone.store_id == store_id,
            Zone.zone_type == "shelf",
            Zone.is_active.is_(True),
        ).order_by(Zone.name)
    ).scalars().all()

    items: list[dict] = []
    for z in zones:
        cam = db.get(Camera, z.camera_id)
        cam_status = cam.status if cam else "unknown"
        cam_name = cam.name if cam else "Unknown camera"

        refs = db.execute(
            select(ShelfReference).where(
                ShelfReference.zone_id == z.id,
                ShelfReference.is_active.is_(True),
            )
        ).scalars().all()
        full_ref = next((r for r in refs if r.reference_type == "full"), None)
        empty_ref = next((r for r in refs if r.reference_type == "empty"), None)

        latest_obs = db.execute(
            select(ShelfObservation)
            .where(ShelfObservation.zone_id == z.id)
            .order_by(desc(ShelfObservation.observed_at_utc))
            .limit(1)
        ).scalar_one_or_none()

        open_alert = _get_open_shelf_alert(db, z.id)

        if cam_status in ("offline", "degraded"):
            state = "unknown"
            conf = None
            reason = "camera_offline" if cam_status == "offline" else "camera_moved"
        elif latest_obs is None:
            state = "unknown"
            conf = None
            reason = "missing_reference" if not (full_ref and empty_ref) else None
        else:
            state = latest_obs.state
            conf = float(latest_obs.confidence_score) if latest_obs.confidence_score is not None else None
            reason = latest_obs.unknown_reason

        items.append(
            {
                "zone_id": str(z.id),
                "zone_name": z.name,
                "camera_id": str(z.camera_id),
                "camera_name": cam_name,
                "camera_status": cam_status,
                "state": state,
                "confidence_score": conf,
                "unknown_reason": reason,
                "observed_at_utc": (
                    latest_obs.observed_at_utc.isoformat().replace("+00:00", "Z")
                    if latest_obs
                    else None
                ),
                "has_full_ref": full_ref is not None,
                "has_empty_ref": empty_ref is not None,
                "full_ref_url": reference_public_url(full_ref) if full_ref else None,
                "empty_ref_url": reference_public_url(empty_ref) if empty_ref else None,
                "open_alert": serialize_alert(db, open_alert) if open_alert else None,
            }
        )
    return items
