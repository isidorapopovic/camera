from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.auth.dependencies import get_current_user, require_role
from backend.db.models import PromotionSuggestion, User
from backend.db.session import get_db
from backend.schemas.promotions import (
    PromoDecisionIn,
    PromoGenerateOut,
    PromotionSuggestionOut,
)
from backend.services.audit import record_audit_event
from backend.services.promo_engine import (
    _serialize_suggestion,
    generate_suggestions,
    list_suggestions,
)

router = APIRouter(prefix="/promotions", tags=["promotions"])


@router.get("/suggestions", response_model=list[PromotionSuggestionOut])
def get_promotion_suggestions(
    status_filter: str | None = Query(default=None, alias="status"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    return list_suggestions(db, store_id=user.store_id, status_filter=status_filter)


@router.post("/suggestions/generate", response_model=PromoGenerateOut)
def trigger_generate_suggestions(
    user: User = Depends(require_role("owner")),
    db: Session = Depends(get_db),
) -> PromoGenerateOut:
    res = generate_suggestions(db, store_id=user.store_id)
    return PromoGenerateOut(
        status=res.status,  # type: ignore[arg-type]
        reasons=res.reasons,
        created_count=len(res.created),
        expired_count=res.expired_count,
        suggestions=[PromotionSuggestionOut(**_serialize_suggestion(db, s)) for s in res.created],
    )


@router.patch("/suggestions/{suggestion_id}", response_model=PromotionSuggestionOut)
def decide_promotion_suggestion(
    suggestion_id: UUID,
    payload: PromoDecisionIn,
    user: User = Depends(require_role("owner")),
    db: Session = Depends(get_db),
) -> dict:
    row = db.execute(
        select(PromotionSuggestion)
        .where(
            PromotionSuggestion.id == suggestion_id,
            PromotionSuggestion.store_id == user.store_id,
        )
        .with_for_update()
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Promotion suggestion not found")
    if row.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Suggestion already decided with status '{row.status}'",
        )

    row.status = "approved" if payload.action == "approve" else "rejected"
    row.decided_by_user_id = user.id
    row.decided_at_utc = datetime.now(tz=timezone.utc)
    row.decision_note = payload.decision_note
    record_audit_event(
        db,
        event_type="promotion.decided",
        store_id=user.store_id,
        actor_user_id=user.id,
        target_type="promotion_suggestion",
        target_id=row.id,
        metadata={"action": payload.action, "status": row.status},
        commit=False,
    )
    db.commit()
    db.refresh(row)
    return _serialize_suggestion(db, row)
