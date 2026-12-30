from __future__ import annotations

from datetime import datetime, timezone
from threading import Lock
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from sqlalchemy.orm import Session

from backend.auth.dependencies import require_ingest_key
from backend.auth.security_middleware import read_body_bounded, read_upload_bounded
from backend.db.models import Camera
from backend.db.session import get_db
from backend.schemas.ingest import EventBatchIn, IngestBatchOut
from backend.schemas.setup import HeartbeatIn
from backend.services.aggregates import record_camera_minute, sync_camera_health_alert
from backend.services.ingest import ingest_event_batch
from backend.services.live_preview import MAX_PREVIEW_BYTES, live_preview_store

router = APIRouter(prefix="/ingest", tags=["ingest"])

_telemetry_lock = Lock()
_latest_telemetry: dict[UUID, dict] = {}
_last_heartbeat_minute: dict[UUID, tuple[datetime, str]] = {}


def get_camera_telemetry(camera_id: UUID) -> dict | None:
    with _telemetry_lock:
        data = _latest_telemetry.get(camera_id)
        return dict(data) if data is not None else None


@router.post("/ping")
def ingest_ping(_: None = Depends(require_ingest_key)) -> dict[str, bool]:
    return {"ok": True}


@router.post("/events", response_model=IngestBatchOut)
def ingest_events(
    payload: EventBatchIn,
    _: None = Depends(require_ingest_key),
    db: Session = Depends(get_db),
) -> IngestBatchOut:
    return ingest_event_batch(db, payload)


@router.post("/heartbeat")
def ingest_heartbeat(
    payload: HeartbeatIn,
    _: None = Depends(require_ingest_key),
    db: Session = Depends(get_db),
) -> dict:
    cam = db.get(Camera, payload.camera_id)
    if cam is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Camera not found")

    now = datetime.now(tz=timezone.utc)
    cam.status = payload.status
    cam.last_heartbeat_utc = now

    minute_key = now.replace(second=0, microsecond=0)
    if payload.reported_minutes is not None:
        minutes_to_record = payload.reported_minutes
    else:
        with _telemetry_lock:
            prev = _last_heartbeat_minute.get(cam.id)
            if prev == (minute_key, payload.status):
                minutes_to_record = 0
            else:
                _last_heartbeat_minute[cam.id] = (minute_key, payload.status)
                minutes_to_record = 1

    if minutes_to_record > 0:
        record_camera_minute(
            db,
            store_id=cam.store_id,
            camera_id=cam.id,
            bucket_start_utc=now,
            is_valid=(payload.status == "online"),
            minutes=minutes_to_record,
            is_demo=cam.is_demo,
        )
    sync_camera_health_alert(db, cam=cam, status=payload.status, now_utc=now)
    db.commit()

    with _telemetry_lock:
        _latest_telemetry[cam.id] = {
            "processing_fps": payload.processing_fps,
            "inference_ms_p50": payload.inference_ms_p50,
            "inference_ms_p95": payload.inference_ms_p95,
            "end_to_end_delay_ms": payload.end_to_end_delay_ms,
            "dropped_frames": payload.dropped_frames,
            "cpu_pct": payload.cpu_pct,
            "memory_rss_mb": payload.memory_rss_mb,
            "buffer_pending_count": payload.buffer_pending_count,
            "execution_provider": payload.execution_provider,
            "received_at_utc": now.isoformat(),
        }
    return {"ok": True, "camera_id": str(cam.id), "status": cam.status}


@router.post("/cameras/{camera_id}/preview-frame")
async def ingest_preview_frame(
    camera_id: UUID,
    request: Request,
    frame: UploadFile | None = File(default=None),
    clean_frame: UploadFile | None = File(default=None),
    fps: float = Form(default=0.0),
    active_tracks: int = Form(default=0),
    status_label: str = Form(default="online", alias="status"),
    _: None = Depends(require_ingest_key),
    db: Session = Depends(get_db),
) -> dict:
    """Store latest person-blurred JPEG preview in RAM only (maxsize=1, 15s TTL, zero disk writes)."""
    cam = db.get(Camera, camera_id)
    if cam is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Camera not found")

    if frame is not None:
        hud_bytes = await read_upload_bounded(frame, MAX_PREVIEW_BYTES, label="preview frame")
        clean_bytes = (
            await read_upload_bounded(clean_frame, MAX_PREVIEW_BYTES, label="clean preview frame")
            if clean_frame is not None
            else None
        )
    else:
        hud_bytes = await read_body_bounded(request, MAX_PREVIEW_BYTES, label="preview frame")
        clean_bytes = None

    if len(hud_bytes) > MAX_PREVIEW_BYTES or (clean_bytes is not None and len(clean_bytes) > MAX_PREVIEW_BYTES):
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Preview frame exceeds maximum allowed size (2 MB)",
        )

    try:
        slot = live_preview_store.put(
            camera_id,
            hud_jpeg=hud_bytes,
            clean_jpeg=clean_bytes,
            fps=fps,
            active_tracks=active_tracks,
            status=status_label,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    return {"ok": True, "camera_id": str(camera_id), "seq": slot.seq}
