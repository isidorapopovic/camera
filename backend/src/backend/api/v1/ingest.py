from __future__ import annotations

from datetime import datetime, timezone
from threading import Lock
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from backend.auth.dependencies import require_ingest_key
from backend.db.models import Camera
from backend.db.session import get_db
from backend.schemas.ingest import EventBatchIn, IngestBatchOut
from backend.schemas.setup import HeartbeatIn
from backend.services.ingest import ingest_event_batch

router = APIRouter(prefix="/ingest", tags=["ingest"])

_telemetry_lock = Lock()
_latest_telemetry: dict[UUID, dict] = {}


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
