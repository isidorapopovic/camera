from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID, uuid4

import numpy as np
from numpy.typing import NDArray

from vision.models import (
    Detection,
    EventEnvelope,
    Frame,
    NormalizedBBox,
    ShelfCheckResult,
    ShelfReferenceBundle,
    ShelfState,
    SourceType,
    Track,
    VideoSourceStats,
    ZoneConfig,
)


class FakeVideoSource:
    def __init__(self, frames: Sequence[Frame], native_fps: float = 30.0) -> None:
        self._frames = list(frames)
        self._idx = 0
        self._native_fps = native_fps
        self._opened = False

    @property
    def source_type(self) -> SourceType:
        return "file"

    @property
    def native_fps(self) -> float:
        return self._native_fps

    @property
    def is_connected(self) -> bool:
        return self._opened

    def open(self) -> None:
        self._opened = True

    def read(self) -> Frame | None:
        if not self._opened or self._idx >= len(self._frames):
            return None
        frame = self._frames[self._idx]
        self._idx += 1
        return frame

    def stats(self) -> VideoSourceStats:
        return VideoSourceStats(
            frames_read=self._idx,
            frames_dropped=0,
            reconnect_attempts=0,
            last_frame_age_sec=0.0 if self._idx > 0 else None,
            source_clock_type="video_pts",
        )

    def close(self) -> None:
        self._opened = False


class FakeDetector:
    def __init__(self, scripted: Sequence[list[Detection]] | None = None) -> None:
        self._scripted = list(scripted) if scripted is not None else []
        self._idx = 0

    @property
    def name(self) -> str:
        return "fake_detector"

    @property
    def license_id(self) -> str:
        return "MIT-test-fake"

    @property
    def execution_provider(self) -> str:
        return "CPUExecutionProvider"

    def warmup(self) -> None:
        return None

    def detect(self, frame: Frame) -> list[Detection]:
        if self._idx < len(self._scripted):
            dets = self._scripted[self._idx]
            self._idx += 1
            return list(dets)
        return []

    def close(self) -> None:
        return None


class FakeTracker:
    def __init__(self) -> None:
        self._session_ids: dict[int, UUID] = {}

    def update(
        self,
        detections: Sequence[Detection],
        frame_ts_ms: int,
        frame_index: int,
    ) -> list[Track]:
        tracks: list[Track] = []
        for idx, det in enumerate(detections, start=1):
            sid = self._session_ids.setdefault(idx, uuid4())
            tracks.append(
                Track(
                    track_id=idx,
                    track_session_id=sid,
                    bbox_norm=det.bbox_norm,
                    floor_point=det.bbox_norm.floor_point(),
                    confidence=det.confidence,
                    state="active",
                    age_frames=frame_index + 1,
                    hits=frame_index + 1,
                )
            )
        return tracks

    def reset(self) -> None:
        self._session_ids.clear()


class FakeShelfChecker:
    def __init__(self, default_state: ShelfState = ShelfState.FULL) -> None:
        self._default_state = default_state

    @property
    def method_name(self) -> str:
        return "fake_shelf"

    @property
    def method_version(self) -> str:
        return "fake_v0"

    def evaluate(
        self,
        frame: Frame,
        zone: ZoneConfig,
        reference: ShelfReferenceBundle,
        person_boxes: Sequence[NormalizedBBox],
    ) -> ShelfCheckResult:
        return ShelfCheckResult(
            zone_id=zone.zone_id,
            observed_at_utc=frame.timestamp_utc,
            state=self._default_state,
            confidence_score=None if self._default_state == ShelfState.UNKNOWN else 1.0,
            unknown_reason=None,
            method_version=self.method_version,
        )


class FakePrivacyFilter:
    def blur_persons(
        self,
        frame: Frame,
        person_boxes: Sequence[NormalizedBBox],
    ) -> NDArray[np.uint8]:
        return frame.image_bgr.copy()


class InMemoryEventBuffer:
    def __init__(self) -> None:
        self._events: dict[UUID, EventEnvelope] = {}
        self.failed_errors: list[tuple[list[UUID], str]] = []

    def enqueue(self, event: EventEnvelope) -> None:
        self._events.setdefault(event.event_id, event)

    def dequeue_batch(self, limit: int = 100) -> list[EventEnvelope]:
        return list(self._events.values())[:limit]

    def mark_acked(self, event_ids: Sequence[UUID]) -> None:
        for eid in event_ids:
            self._events.pop(eid, None)

    def mark_failed(self, event_ids: Sequence[UUID], error: str) -> None:
        self.failed_errors.append((list(event_ids), error))

    def pending_count(self) -> int:
        return len(self._events)

    def close(self) -> None:
        return None
