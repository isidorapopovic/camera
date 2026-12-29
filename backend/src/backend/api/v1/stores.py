from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.auth.dependencies import get_current_user, require_role
from backend.db.models import Store, User
from backend.db.session import get_db

router = APIRouter(prefix="/stores", tags=["stores"])


class StoreOut(BaseModel):
    id: UUID
    name: str
    timezone: str
    event_retention_days: int
    dwell_stop_sec: Decimal
    dwell_engaged_sec: Decimal
    save_blurred_alert_snapshots: bool
    is_demo: bool


@router.get("/current", response_model=StoreOut)
def get_current_store(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StoreOut:
    store = db.get(Store, user.store_id)
    if store is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Store not found")
    return StoreOut(
        id=store.id,
        name=store.name,
        timezone=store.timezone,
        event_retention_days=store.event_retention_days,
        dwell_stop_sec=store.dwell_stop_sec,
        dwell_engaged_sec=store.dwell_engaged_sec,
        save_blurred_alert_snapshots=store.save_blurred_alert_snapshots,
        is_demo=store.is_demo,
    )


@router.get("/current/owner-check")
def owner_check(_user: User = Depends(require_role("owner"))) -> dict[str, bool]:
    return {"owner_authorized": True}
