from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from backend.auth.dependencies import get_current_user
from backend.auth.rate_limit import session_revocation_registry
from backend.auth.security import hash_session_token
from backend.config import get_settings
from backend.db.models import User
from backend.db.session import get_db
from backend.schemas.alerts import AlertActionIn, AlertOut, ShelfStatusOut
from backend.services.alerts import apply_alert_action, list_alerts, list_shelves_status
from backend.sse.hub import alert_sse_hub

router = APIRouter(prefix="/alerts", tags=["alerts"])


@router.get("/stream")
async def stream_store_alerts(
    request: Request,
    user: User = Depends(get_current_user),
) -> StreamingResponse:
    """Server-Sent Events stream scoped strictly to the authenticated user's store_id."""
    store_id = user.store_id
    raw_token = request.cookies.get(get_settings().session_cookie_name)
    token_hash = hash_session_token(raw_token) if raw_token else None

    async def event_generator() -> AsyncIterator[str]:
        queue = alert_sse_hub.subscribe(store_id)
        try:
            yield ": connected\n\n"
            while True:
                if await request.is_disconnected():
                    break
                if token_hash and session_revocation_registry.is_revoked(token_hash):
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                    payload = json.dumps(msg["data"], ensure_ascii=False)
                    yield f"event: {msg['event']}\ndata: {payload}\n\n"
                except TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            alert_sse_hub.unsubscribe(store_id, queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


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
