from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable
from uuid import UUID

import numpy as np
from numpy.typing import NDArray

from vision.models import (
    Detection,
    EventEnvelope,
    Frame,
    NormalizedBBox,
    ShelfCheckResult,
    ShelfReferenceBundle,
    SourceType,
    Track,
    VideoSourceStats,
    ZoneConfig,
)


@runtime_checkable
class VideoSource(Protocol):
    @property
    def source_type(self) -> SourceType: ...

    @property
    def native_fps(self) -> float: ...

    @property
    def is_connected(self) -> bool: ...

    def open(self) -> None: ...

    def read(self) -> Frame | None: ...

    def stats(self) -> VideoSourceStats: ...

    def close(self) -> None: ...


@runtime_checkable
class Detector(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def license_id(self) -> str: ...

    @property
    def execution_provider(self) -> str: ...

    def warmup(self) -> None: ...

    def detect(self, frame: Frame) -> list[Detection]: ...

    def close(self) -> None: ...


@runtime_checkable
class Tracker(Protocol):
    def update(
        self,
        detections: Sequence[Detection],
        frame_ts_ms: int,
        frame_index: int,
    ) -> list[Track]: ...

    def reset(self) -> None: ...


@runtime_checkable
class ShelfChecker(Protocol):
    @property
    def method_name(self) -> str: ...

    @property
    def method_version(self) -> str: ...

    def evaluate(
        self,
        frame: Frame,
        zone: ZoneConfig,
        reference: ShelfReferenceBundle,
        person_boxes: Sequence[NormalizedBBox],
    ) -> ShelfCheckResult: ...


@runtime_checkable
class PrivacyFilter(Protocol):
    def blur_persons(
        self,
        frame: Frame,
        person_boxes: Sequence[NormalizedBBox],
    ) -> NDArray[np.uint8]: ...


@runtime_checkable
class EventBuffer(Protocol):
    def enqueue(self, event: EventEnvelope) -> None: ...

    def dequeue_batch(self, limit: int = 100) -> list[EventEnvelope]: ...

    def mark_acked(self, event_ids: Sequence[UUID]) -> None: ...

    def mark_failed(self, event_ids: Sequence[UUID], error: str) -> None: ...

    def pending_count(self) -> int: ...

    def close(self) -> None: ...
