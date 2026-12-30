from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ShelfReferenceOut(BaseModel):
    id: UUID
    zone_id: UUID
    reference_type: Literal["full", "empty"]
    image_url: str
    checksum_sha256: str
    captured_at_utc: datetime
    is_active: bool
    blurred_person_count: int = 0
    is_synthetic_frame: bool = False


class AlertActionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["acknowledge", "resolve", "false_alarm"]
    note: str | None = Field(default=None, max_length=500)


class AlertOut(BaseModel):
    id: UUID
    store_id: UUID
    camera_id: UUID
    camera_name: str
    zone_id: UUID | None
    zone_name: str | None
    alert_type: str
    severity: str
    status: str
    opened_at_utc: datetime
    last_confirmed_at_utc: datetime
    acknowledged_at_utc: datetime | None
    resolved_at_utc: datetime | None
    resolution_note: str | None
    blurred_snapshot_url: str | None
    is_demo: bool


class ShelfStatusOut(BaseModel):
    zone_id: UUID
    zone_name: str
    camera_id: UUID
    camera_name: str
    camera_status: str
    state: Literal["full", "low", "empty", "unknown"]
    confidence_score: float | None
    unknown_reason: str | None
    observed_at_utc: datetime | None
    has_full_ref: bool
    has_empty_ref: bool
    full_ref_url: str | None
    empty_ref_url: str | None
    open_alert: AlertOut | None


class ShelfObservationPayloadIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    zone_id: UUID
    observed_at_utc: datetime | None = None
    state: Literal["full", "low", "empty", "unknown"]
    confidence_score: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("1"))
    unknown_reason: Literal[
        "occluded_by_person",
        "camera_offline",
        "camera_moved",
        "poor_image",
        "missing_reference",
    ] | None = None
    method_version: str = Field(default="ref_cmp_v1", min_length=1, max_length=64)
    blurred_snapshot_path: str | None = Field(default=None, max_length=512)

    @field_validator("unknown_reason")
    @classmethod
    def check_reason(cls, v: str | None) -> str | None:
        return v
