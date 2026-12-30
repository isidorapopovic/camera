from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class EventBatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: int = 1
    events: list[dict[str, Any]] = Field(min_length=1, max_length=1000)


class EventEnvelopeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: UUID
    schema_version: int
    store_id: UUID
    camera_id: UUID
    occurred_at_utc: datetime
    source_clock_type: Literal["video_pts", "capture_wall"]
    type: Literal["visit_event", "dwell_event", "shelf_observation", "camera_health"]
    payload: dict[str, Any]

    @field_validator("occurred_at_utc")
    @classmethod
    def check_utc(cls, v: datetime) -> datetime:
        return _ensure_utc(v)


class VisitPayloadIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    zone_id: UUID
    direction: Literal["inward", "outward"]
    track_session_id: UUID


class DwellPayloadIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    zone_id: UUID
    track_session_id: UUID
    entered_at_utc: datetime
    exited_at_utc: datetime
    duration_sec: Decimal = Field(ge=Decimal("0"))
    is_stop: bool
    is_engaged: bool
    stitched_segments: int = Field(default=1, ge=1)
    is_anomaly: bool = False

    @field_validator("entered_at_utc", "exited_at_utc")
    @classmethod
    def check_utc(cls, v: datetime) -> datetime:
        return _ensure_utc(v)

    @model_validator(mode="after")
    def check_order(self) -> DwellPayloadIn:
        if self.exited_at_utc < self.entered_at_utc:
            raise ValueError("exited_at_utc must be >= entered_at_utc")
        return self


class CameraHealthPayloadIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["online", "degraded", "offline", "unknown"]
    reported_minutes: int | None = Field(default=None, ge=0, le=60)


class RejectedEventOut(BaseModel):
    event_id: str | None = None
    reason: str


class IngestBatchOut(BaseModel):
    accepted: list[UUID] = Field(default_factory=list)
    duplicates: list[UUID] = Field(default_factory=list)
    rejected: list[RejectedEventOut] = Field(default_factory=list)
