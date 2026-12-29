from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

import numpy as np
from numpy.typing import NDArray

SourceClockType = Literal["video_pts", "capture_wall"]
SourceType = Literal["file", "rtsp"]
ZoneType = Literal["entrance_line", "aisle", "shelf"]
TrackState = Literal["active", "lost"]


class ShelfState(StrEnum):
    FULL = "full"
    LOW = "low"
    EMPTY = "empty"
    UNKNOWN = "unknown"


class UnknownReason(StrEnum):
    OCCLUDED_BY_PERSON = "occluded_by_person"
    CAMERA_OFFLINE = "camera_offline"
    CAMERA_MOVED = "camera_moved"
    POOR_IMAGE = "poor_image"
    MISSING_REFERENCE = "missing_reference"


@dataclass(frozen=True, slots=True)
class NormalizedPoint:
    x: float
    y: float


@dataclass(frozen=True, slots=True)
class NormalizedBBox:
    x1: float
    y1: float
    x2: float
    y2: float

    def floor_point(self) -> NormalizedPoint:
        """Bottom-center floor projection clamped to [0.0, 1.0]."""
        cx = min(max((self.x1 + self.x2) * 0.5, 0.0), 1.0)
        by = min(max(self.y2, 0.0), 1.0)
        return NormalizedPoint(x=cx, y=by)

    def area(self) -> float:
        return max(0.0, self.x2 - self.x1) * max(0.0, self.y2 - self.y1)


@dataclass(frozen=True, slots=True)
class Frame:
    frame_index: int
    timestamp_utc: datetime
    pts_ms: int
    width: int
    height: int
    image_bgr: NDArray[np.uint8]
    source_clock_type: SourceClockType


@dataclass(frozen=True, slots=True)
class Detection:
    bbox_norm: NormalizedBBox
    confidence: float
    class_id: int
    class_name: str


@dataclass(frozen=True, slots=True)
class Track:
    track_id: int
    track_session_id: UUID
    bbox_norm: NormalizedBBox
    floor_point: NormalizedPoint
    confidence: float
    state: TrackState
    age_frames: int
    hits: int


@dataclass(frozen=True, slots=True)
class ZoneConfig:
    zone_id: UUID
    camera_id: UUID
    name: str
    zone_type: ZoneType
    polygon_norm: tuple[NormalizedPoint, ...]
    inward_vector: tuple[float, float] | None = None


@dataclass(frozen=True, slots=True)
class ShelfReferenceBundle:
    zone_id: UUID
    full_image_bgr: NDArray[np.uint8] | None
    empty_image_bgr: NDArray[np.uint8] | None
    full_checksum_sha256: str | None = None
    empty_checksum_sha256: str | None = None


@dataclass(frozen=True, slots=True)
class ShelfCheckResult:
    zone_id: UUID
    observed_at_utc: datetime
    state: ShelfState
    confidence_score: float | None
    unknown_reason: UnknownReason | None
    method_version: str
    diagnostics: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class VideoSourceStats:
    frames_read: int
    frames_dropped: int
    reconnect_attempts: int
    last_frame_age_sec: float | None
    source_clock_type: SourceClockType


@dataclass(frozen=True, slots=True)
class EventEnvelope:
    event_id: UUID
    schema_version: int
    store_id: UUID
    camera_id: UUID
    occurred_at_utc: datetime
    source_clock_type: SourceClockType
    type: Literal["visit_event", "dwell_event", "shelf_observation", "camera_health"]
    payload: dict[str, Any]


@dataclass(frozen=True, slots=True)
class WorkerMetrics:
    camera_id: UUID
    processing_fps: float
    inference_ms_p50: float
    inference_ms_p95: float
    end_to_end_delay_ms: float
    dropped_frames: int
    cpu_pct: float
    memory_rss_mb: float
    buffer_pending_count: int
    execution_provider: str
