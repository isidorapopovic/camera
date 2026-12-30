from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class PromotionSuggestionOut(BaseModel):
    id: UUID
    store_id: UUID
    zone_id: UUID | None
    zone_name: str | None
    product_id: UUID | None
    product_name: str | None
    product_sku: str | None
    rule_code: str
    status: str
    title: str
    recommendation_text: str
    window_start_utc: datetime
    window_end_utc: datetime
    sample_size_json: dict[str, Any]
    evidence_json: dict[str, Any]
    comparison_disclaimer: str
    decided_at_utc: datetime | None
    decision_note: str | None
    created_at_utc: datetime
    is_demo: bool


class PromoGenerateOut(BaseModel):
    status: Literal["ok", "insufficient_data"]
    reasons: list[str] = Field(default_factory=list)
    created_count: int
    expired_count: int
    suggestions: list[PromotionSuggestionOut] = Field(default_factory=list)


class PromoDecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "reject"]
    decision_note: str | None = Field(default=None, max_length=500)
