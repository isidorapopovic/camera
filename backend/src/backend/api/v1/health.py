from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from backend.config import get_settings
from backend.db.models import Camera, VisitEvent
from backend.db.session import get_db

router = APIRouter(tags=["health"])


@router.get("/health")
def health(db: Session = Depends(get_db)) -> dict:
    settings = get_settings()
    db_ok = False
    cameras: list[dict] = []
    last_event_age_sec: float | None = None
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
        cam_rows = db.execute(select(Camera.id, Camera.name, Camera.status, Camera.last_heartbeat_utc)).all()
        cameras = [
            {
                "id": str(r.id),
                "name": r.name,
                "status": r.status,
                "last_heartbeat_utc": r.last_heartbeat_utc.isoformat() if r.last_heartbeat_utc else None,
            }
            for r in cam_rows
        ]
        latest = db.execute(select(func.max(VisitEvent.received_at_utc))).scalar_one_or_none()
        if latest is not None:
            last_event_age_sec = round((datetime.now(tz=timezone.utc) - latest).total_seconds(), 1)
    except Exception:
        db_ok = False

    return {
        "status": "ok" if db_ok else "degraded",
        "db_ok": db_ok,
        "last_event_age_sec": last_event_age_sec,
        "cameras": cameras,
        "version": settings.app_version,
    }
