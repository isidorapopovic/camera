from __future__ import annotations

from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from backend.db.models import Camera, DwellEvent, ShelfObservation, VisitEvent, Zone
from backend.schemas.alerts import ShelfObservationPayloadIn
from backend.schemas.ingest import (
    CameraHealthPayloadIn,
    DwellPayloadIn,
    EventBatchIn,
    EventEnvelopeIn,
    IngestBatchOut,
    RejectedEventOut,
    VisitPayloadIn,
)
from backend.services.aggregates import (
    apply_dwell_to_hourly,
    apply_shelf_observation_to_hourly,
    apply_visit_to_hourly,
    record_camera_minute,
    sync_camera_health_alert,
)
from backend.services.alerts import process_shelf_observation


def _raw_event_id(raw: dict) -> str | None:
    val = raw.get("event_id")
    return str(val) if val is not None else None


def _short_validation_reason(prefix: str, exc: ValidationError) -> str:
    errs = exc.errors()
    if not errs:
        return prefix
    first = errs[0]
    loc = ".".join(str(p) for p in first.get("loc", ()))
    msg = str(first.get("msg", "invalid"))
    return f"{prefix}: {loc}: {msg}" if loc else f"{prefix}: {msg}"


def ingest_event_batch(db: Session, batch: EventBatchIn) -> IngestBatchOut:
    """Persist a batch of vision EventEnvelopes idempotently with per-event savepoints."""
    out = IngestBatchOut()
    sse_events: list[tuple[UUID, dict]] = []
    if batch.schema_version != 1:
        for raw in batch.events:
            out.rejected.append(
                RejectedEventOut(
                    event_id=_raw_event_id(raw),
                    reason=f"unsupported_batch_schema_version: {batch.schema_version}",
                )
            )
        return out

    for raw in batch.events:
        raw_id = _raw_event_id(raw)
        if not isinstance(raw, dict):
            out.rejected.append(RejectedEventOut(event_id=None, reason="event_not_object"))
            continue

        if raw.get("schema_version") != 1:
            out.rejected.append(
                RejectedEventOut(
                    event_id=raw_id,
                    reason=f"unsupported_schema_version: {raw.get('schema_version')}",
                )
            )
            continue

        try:
            env = EventEnvelopeIn.model_validate(raw)
        except ValidationError as exc:
            out.rejected.append(
                RejectedEventOut(
                    event_id=raw_id,
                    reason=_short_validation_reason("invalid_envelope", exc),
                )
            )
            continue

        cam = db.get(Camera, env.camera_id)
        if cam is None or cam.store_id != env.store_id:
            out.rejected.append(
                RejectedEventOut(event_id=str(env.event_id), reason="camera_store_mismatch")
            )
            continue

        try:
            with db.begin_nested():
                if env.type == "visit_event":
                    payload = VisitPayloadIn.model_validate(env.payload)
                    zone = db.execute(
                        select(Zone).where(
                            Zone.id == payload.zone_id,
                            Zone.store_id == env.store_id,
                            Zone.camera_id == env.camera_id,
                            Zone.zone_type == "entrance_line",
                        )
                    ).scalar_one_or_none()
                    if zone is None:
                        out.rejected.append(
                            RejectedEventOut(event_id=str(env.event_id), reason="zone_camera_store_mismatch")
                        )
                        continue
                    inserted_id = db.execute(
                        pg_insert(VisitEvent)
                        .values(
                            event_id=env.event_id,
                            store_id=env.store_id,
                            camera_id=env.camera_id,
                            zone_id=payload.zone_id,
                            direction=payload.direction,
                            track_session_id=payload.track_session_id,
                            occurred_at_utc=env.occurred_at_utc,
                            source_clock_type=env.source_clock_type,
                            is_demo=cam.is_demo,
                        )
                        .on_conflict_do_nothing(index_elements=["event_id"])
                        .returning(VisitEvent.id)
                    ).scalar_one_or_none()
                    if inserted_id is None:
                        out.duplicates.append(env.event_id)
                    else:
                        apply_visit_to_hourly(
                            db,
                            store_id=env.store_id,
                            occurred_at_utc=env.occurred_at_utc,
                            direction=payload.direction,
                            is_demo=cam.is_demo,
                        )
                        out.accepted.append(env.event_id)

                elif env.type == "dwell_event":
                    payload = DwellPayloadIn.model_validate(env.payload)
                    zone = db.execute(
                        select(Zone).where(
                            Zone.id == payload.zone_id,
                            Zone.store_id == env.store_id,
                            Zone.camera_id == env.camera_id,
                            Zone.zone_type.in_(("aisle", "shelf")),
                        )
                    ).scalar_one_or_none()
                    if zone is None:
                        out.rejected.append(
                            RejectedEventOut(event_id=str(env.event_id), reason="zone_camera_store_mismatch")
                        )
                        continue
                    inserted_id = db.execute(
                        pg_insert(DwellEvent)
                        .values(
                            event_id=env.event_id,
                            store_id=env.store_id,
                            camera_id=env.camera_id,
                            zone_id=payload.zone_id,
                            track_session_id=payload.track_session_id,
                            entered_at_utc=payload.entered_at_utc,
                            exited_at_utc=payload.exited_at_utc,
                            duration_sec=payload.duration_sec,
                            is_stop=payload.is_stop,
                            is_engaged=payload.is_engaged,
                            stitched_segments=payload.stitched_segments,
                            is_demo=cam.is_demo,
                        )
                        .on_conflict_do_nothing(index_elements=["event_id"])
                        .returning(DwellEvent.id)
                    ).scalar_one_or_none()
                    if inserted_id is None:
                        out.duplicates.append(env.event_id)
                    else:
                        apply_dwell_to_hourly(
                            db,
                            store_id=env.store_id,
                            zone_id=payload.zone_id,
                            entered_at_utc=payload.entered_at_utc,
                            duration_sec=payload.duration_sec,
                            is_stop=payload.is_stop,
                            is_engaged=payload.is_engaged,
                            is_demo=cam.is_demo,
                        )
                        out.accepted.append(env.event_id)

                elif env.type == "shelf_observation":
                    payload = ShelfObservationPayloadIn.model_validate(env.payload)
                    zone = db.execute(
                        select(Zone).where(
                            Zone.id == payload.zone_id,
                            Zone.store_id == env.store_id,
                            Zone.camera_id == env.camera_id,
                            Zone.zone_type == "shelf",
                        )
                    ).scalar_one_or_none()
                    if zone is None:
                        out.rejected.append(
                            RejectedEventOut(event_id=str(env.event_id), reason="zone_camera_store_mismatch")
                        )
                        continue
                    observed_at = payload.observed_at_utc or env.occurred_at_utc
                    if observed_at.tzinfo is None:
                        from datetime import timezone as _tz

                        observed_at = observed_at.replace(tzinfo=_tz.utc)
                    unknown_reason = payload.unknown_reason if payload.state == "unknown" else None
                    if payload.state == "unknown" and unknown_reason is None:
                        unknown_reason = "poor_image"
                    conf = None if payload.state == "unknown" else payload.confidence_score
                    inserted_id = db.execute(
                        pg_insert(ShelfObservation)
                        .values(
                            event_id=env.event_id,
                            store_id=env.store_id,
                            camera_id=env.camera_id,
                            zone_id=payload.zone_id,
                            observed_at_utc=observed_at,
                            state=payload.state,
                            confidence_score=conf,
                            unknown_reason=unknown_reason,
                            method_version=payload.method_version,
                            blurred_snapshot_path=payload.blurred_snapshot_path,
                            is_demo=cam.is_demo,
                        )
                        .on_conflict_do_nothing(index_elements=["event_id"])
                        .returning(ShelfObservation.id)
                    ).scalar_one_or_none()
                    if inserted_id is None:
                        out.duplicates.append(env.event_id)
                    else:
                        apply_shelf_observation_to_hourly(
                            db,
                            store_id=env.store_id,
                            zone_id=payload.zone_id,
                            observed_at_utc=observed_at,
                            state=payload.state,
                            is_demo=cam.is_demo,
                        )
                        obs_row = db.get(ShelfObservation, inserted_id)
                        if obs_row is not None:
                            for alert_payload in process_shelf_observation(db, obs_row, cam):
                                sse_events.append((env.store_id, alert_payload))
                        out.accepted.append(env.event_id)

                elif env.type == "camera_health":
                    payload = CameraHealthPayloadIn.model_validate(env.payload)
                    cam.status = payload.status
                    cam.last_heartbeat_utc = env.occurred_at_utc
                    minutes = payload.reported_minutes if payload.reported_minutes is not None else 1
                    record_camera_minute(
                        db,
                        store_id=env.store_id,
                        camera_id=cam.id,
                        bucket_start_utc=env.occurred_at_utc,
                        is_valid=(payload.status == "online"),
                        minutes=minutes,
                        is_demo=cam.is_demo,
                    )
                    sync_camera_health_alert(db, cam=cam, status=payload.status, now_utc=env.occurred_at_utc)
                    out.accepted.append(env.event_id)

                else:
                    out.rejected.append(
                        RejectedEventOut(
                            event_id=str(env.event_id),
                            reason=f"unsupported_event_type: {env.type}",
                        )
                    )
        except ValidationError as exc:
            out.rejected.append(
                RejectedEventOut(
                    event_id=str(env.event_id),
                    reason=_short_validation_reason("invalid_payload", exc),
                )
            )
        except Exception as exc:  # noqa: BLE001
            out.rejected.append(
                RejectedEventOut(
                    event_id=str(env.event_id),
                    reason=f"persist_error: {type(exc).__name__}",
                )
            )

    db.commit()
    if sse_events:
        try:
            from backend.sse.hub import alert_sse_hub

            for store_id, alert_payload in sse_events:
                alert_sse_hub.publish(store_id, "alert_updated", alert_payload)
        except ImportError:
            pass
    return out
