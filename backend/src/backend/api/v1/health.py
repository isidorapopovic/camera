from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from backend.api.v1.ingest import get_camera_telemetry
from backend.auth.dependencies import get_current_user
from backend.config import get_settings
from backend.db.models import Camera, User, VisitEvent
from backend.db.session import get_db

router = APIRouter(tags=["health"])


@router.get("/health")
def health(db: Session = Depends(get_db)) -> dict:
    """Public liveness probe only — returns zero store or camera data."""
    settings = get_settings()
    db_ok = False
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    return {
        "status": "ok" if db_ok else "degraded",
        "db_ok": db_ok,
        "version": settings.app_version,
    }


@router.get("/health/details")
def health_details(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Authenticated, store-scoped operational health details."""
    settings = get_settings()
    cam_rows = db.execute(
        select(Camera.id, Camera.name, Camera.status, Camera.last_heartbeat_utc).where(
            Camera.store_id == user.store_id
        )
    ).all()
    cameras = [
        {
            "id": str(r.id),
            "name": r.name,
            "status": r.status,
            "last_heartbeat_utc": r.last_heartbeat_utc.isoformat() if r.last_heartbeat_utc else None,
            "telemetry": get_camera_telemetry(r.id),
        }
        for r in cam_rows
    ]
    latest = db.execute(
        select(func.max(VisitEvent.received_at_utc)).where(VisitEvent.store_id == user.store_id)
    ).scalar_one_or_none()
    last_event_age_sec: float | None = None
    if latest is not None:
        last_event_age_sec = round((datetime.now(tz=timezone.utc) - latest).total_seconds(), 1)

    return {
        "status": "ok",
        "db_ok": True,
        "store_id": str(user.store_id),
        "last_event_age_sec": last_event_age_sec,
        "cameras": cameras,
        "version": settings.app_version,
    }
