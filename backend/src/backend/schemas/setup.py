from __future__ import annotations

import math
import re
from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_EMBEDDED_CREDS_RE = re.compile(r"://[^/\s:@]+:[^/\s@]+@")
_ENV_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")


def _validate_source_ref(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("source_ref must not be empty")
    if _EMBEDDED_CREDS_RE.search(cleaned):
        # Never echo the rejected URL back into validation errors/logs.
        raise ValueError("Plaintext credentials are forbidden in source_ref; use credentials_env_key instead.")
    return cleaned


def _validate_env_key(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    cleaned = value.strip()
    if not _ENV_KEY_RE.match(cleaned):
        raise ValueError("credentials_env_key must be an uppercase env var name (e.g., CAM_DOOR_CREDS)")
    return cleaned


def _validate_polygon_norm(points: list[list[float]]) -> list[list[float]]:
    for pt in points:
        if len(pt) != 2:
            raise ValueError("Each polygon_norm vertex must have exactly 2 coordinates [x, y]")
        x, y = pt
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError("All polygon_norm coordinates must be finite numbers")
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
            raise ValueError("All polygon_norm coordinates must be normalized in [0.0, 1.0]")
    return [[float(x), float(y)] for x, y in points]


def _normalize_inward_vector(vec: list[float]) -> list[float]:
    if len(vec) != 2:
        raise ValueError("inward_vector must have exactly 2 components [dx, dy]")
    dx, dy = float(vec[0]), float(vec[1])
    if not (math.isfinite(dx) and math.isfinite(dy)):
        raise ValueError("inward_vector components must be finite numbers")
    norm = math.hypot(dx, dy)
    if not math.isfinite(norm) or norm <= 1e-9:
        raise ValueError("inward_vector must be non-zero and finite")
    return [dx / norm, dy / norm]


class CameraCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    source_type: Literal["file", "rtsp"]
    source_ref: str = Field(min_length=1, max_length=512)
    credentials_env_key: str | None = Field(default=None, max_length=64)
    target_person_fps: Decimal = Field(default=Decimal("6.00"), ge=Decimal("1.00"), le=Decimal("30.00"))
    shelf_check_interval_sec: int = Field(default=45, ge=10, le=300)

    @field_validator("source_ref")
    @classmethod
    def check_source_ref(cls, v: str) -> str:
        return _validate_source_ref(v)

    @field_validator("credentials_env_key")
    @classmethod
    def check_env_key(cls, v: str | None) -> str | None:
        return _validate_env_key(v)

    @model_validator(mode="after")
    def check_source_ref_policy(self) -> CameraCreate:
        from backend.services.media import validate_camera_source_ref

        self.source_ref = validate_camera_source_ref(self.source_type, self.source_ref)
        return self


class CameraUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=120)
    source_ref: str | None = Field(default=None, min_length=1, max_length=512)
    credentials_env_key: str | None = Field(default=None, max_length=64)
    target_person_fps: Decimal | None = Field(default=None, ge=Decimal("1.00"), le=Decimal("30.00"))
    shelf_check_interval_sec: int | None = Field(default=None, ge=10, le=300)

    @field_validator("source_ref")
    @classmethod
    def check_source_ref(cls, v: str | None) -> str | None:
        return _validate_source_ref(v) if v is not None else None

    @field_validator("credentials_env_key")
    @classmethod
    def check_env_key(cls, v: str | None) -> str | None:
        return _validate_env_key(v)


class CameraOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    store_id: UUID
    name: str
    source_type: str
    source_ref: str
    credentials_env_key: str | None
    target_person_fps: Decimal
    shelf_check_interval_sec: int
    status: str
    last_heartbeat_utc: datetime | None
    is_demo: bool
    created_at_utc: datetime


class ZoneCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    camera_id: UUID
    name: str = Field(min_length=1, max_length=120)
    zone_type: Literal["entrance_line", "aisle", "shelf"]
    polygon_norm: list[list[float]]
    inward_vector: list[float] | None = None
    is_active: bool = True

    @field_validator("polygon_norm")
    @classmethod
    def check_polygon(cls, v: list[list[float]]) -> list[list[float]]:
        return _validate_polygon_norm(v)

    @model_validator(mode="after")
    def check_geometry_by_type(self) -> ZoneCreate:
        if self.zone_type == "entrance_line":
            if len(self.polygon_norm) != 2:
                raise ValueError("entrance_line requires exactly 2 vertices")
            if self.inward_vector is None:
                raise ValueError("entrance_line requires inward_vector")
            self.inward_vector = _normalize_inward_vector(self.inward_vector)
        else:
            if len(self.polygon_norm) < 3:
                raise ValueError(f"{self.zone_type} requires at least 3 vertices")
            if self.inward_vector is not None:
                raise ValueError(f"{self.zone_type} must not define inward_vector")
        return self


class ZoneUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=120)
    polygon_norm: list[list[float]] | None = None
    inward_vector: list[float] | None = None
    is_active: bool | None = None

    @field_validator("polygon_norm")
    @classmethod
    def check_polygon(cls, v: list[list[float]] | None) -> list[list[float]] | None:
        return _validate_polygon_norm(v) if v is not None else None

    @field_validator("inward_vector")
    @classmethod
    def check_vector(cls, v: list[float] | None) -> list[float] | None:
        return _normalize_inward_vector(v) if v is not None else None


class LinkedProductOut(BaseModel):
    product_id: UUID
    sku: str
    name: str
    category: str
    is_primary: bool


class ZoneOut(BaseModel):
    id: UUID
    store_id: UUID
    camera_id: UUID
    name: str
    zone_type: str
    polygon_norm: list[list[float]]
    inward_vector: list[float] | None
    is_active: bool
    is_demo: bool
    products: list[LinkedProductOut] = Field(default_factory=list)


class ProductCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sku: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=256)
    category: str = Field(min_length=1, max_length=128)


class ProductUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=256)
    category: str | None = Field(default=None, min_length=1, max_length=128)
    is_active: bool | None = None


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    store_id: UUID
    sku: str
    name: str
    category: str
    is_active: bool
    is_demo: bool


class ZoneProductLinkItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: UUID
    is_primary: bool = True


class SnapshotOut(BaseModel):
    snapshot_url: str
    width: int
    height: int
    blurred_person_count: int
    is_synthetic_frame: bool
    captured_at_utc: datetime


class HeartbeatIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    camera_id: UUID
    status: Literal["online", "degraded", "offline", "unknown"] = "online"
    processing_fps: float = Field(ge=0.0)
    inference_ms_p50: float = Field(ge=0.0)
    inference_ms_p95: float = Field(ge=0.0)
    end_to_end_delay_ms: float = Field(default=0.0, ge=0.0)
    dropped_frames: int = Field(default=0, ge=0)
    cpu_pct: float = Field(default=0.0, ge=0.0)
    memory_rss_mb: float = Field(default=0.0, ge=0.0)
    buffer_pending_count: int = Field(default=0, ge=0)
    execution_provider: str = Field(default="unknown", max_length=64)
    reported_minutes: int | None = Field(default=None, ge=0, le=60)
