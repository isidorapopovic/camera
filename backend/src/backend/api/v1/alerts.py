from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from backend.auth.dependencies import get_current_user
from backend.db.models import User
from backend.db.session import get_db
from backend.schemas.alerts import AlertActionIn, AlertOut, ShelfStatusOut
from backend.services.alerts import apply_alert_action, list_alerts, list_shelves_status

router = APIRouter(prefix="/alerts", tags=["alerts"])


@router.get("", response_model=list[AlertOut])
def get_alerts(
    status: str | None = Query(default=None),
    zone_id: UUID | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    return list_alerts(db, store_id=user.store_id, status_filter=status, zone_id=zone_id, limit=limit)


@router.get("/shelves", response_model=list[ShelfStatusOut])
def get_shelves_status(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    return list_shelves_status(db, store_id=user.store_id)


@router.patch("/{alert_id}", response_model=AlertOut)
def patch_alert(
    alert_id: UUID,
    payload: AlertActionIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    updated = apply_alert_action(
        db,
        store_id=user.store_id,
        alert_id=alert_id,
        user=user,
        action=payload.action,
        note=payload.note,
    )
    try:
        from backend.sse.hub import alert_sse_hub

        alert_sse_hub.publish(user.store_id, "alert_updated", updated)
    except ImportError:
        pass
    return updated
