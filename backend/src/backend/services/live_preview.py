from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from uuid import UUID

DEFAULT_PREVIEW_TTL_SEC = 15.0
MAX_PREVIEW_BYTES = 2 * 1024 * 1024


def is_valid_jpeg(data: bytes) -> bool:
    return len(data) >= 4 and data[:2] == b"\xff\xd8" and data[-2:] == b"\xff\xd9"


@dataclass(frozen=True, slots=True)
class PreviewFrameSlot:
    """Ephemeral RAM-only slot holding the single latest person-blurred JPEG pair."""

    seq: int
    hud_jpeg: bytes
    clean_jpeg: bytes
    fps: float
    active_tracks: int
    status: str
    received_monotonic: float
    received_at_utc: datetime


class LivePreviewStore:
    """Thread-safe RAM-only ring buffer (maxsize=1 per camera, TTL-evicted).

    Privacy guarantee: zero bytes are ever written to disk or PostgreSQL.
    """

    def __init__(
        self,
        ttl_sec: float = DEFAULT_PREVIEW_TTL_SEC,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._ttl_sec = ttl_sec
        self._clock = clock or time.monotonic
        self._lock = Lock()
        self._slots: dict[UUID, PreviewFrameSlot] = {}
        self._seq_by_cam: dict[UUID, int] = {}

    @property
    def ttl_sec(self) -> float:
        return self._ttl_sec

    def put(
        self,
        camera_id: UUID,
        *,
        hud_jpeg: bytes,
        clean_jpeg: bytes | None = None,
        fps: float = 0.0,
        active_tracks: int = 0,
        status: str = "online",
    ) -> PreviewFrameSlot:
        if len(hud_jpeg) > MAX_PREVIEW_BYTES or (clean_jpeg is not None and len(clean_jpeg) > MAX_PREVIEW_BYTES):
            raise ValueError("Preview frame exceeds maximum allowed size")
        if not is_valid_jpeg(hud_jpeg):
            raise ValueError("Preview frame must be a valid JPEG image")
        from backend.services.media import validate_image_bytes

        validate_image_bytes(hud_jpeg, allowed_formats=frozenset({"jpeg"}))
        clean = clean_jpeg if clean_jpeg is not None else hud_jpeg
        if not is_valid_jpeg(clean):
            raise ValueError("Clean preview frame must be a valid JPEG image")
        if clean is not hud_jpeg:
            validate_image_bytes(clean, allowed_formats=frozenset({"jpeg"}))

        now_mono = self._clock()
        now_utc = datetime.now(tz=timezone.utc)
        with self._lock:
            seq = self._seq_by_cam.get(camera_id, 0) + 1
            self._seq_by_cam[camera_id] = seq
            slot = PreviewFrameSlot(
                seq=seq,
                hud_jpeg=hud_jpeg,
                clean_jpeg=clean,
                fps=max(0.0, float(fps)),
                active_tracks=max(0, int(active_tracks)),
                status=status,
                received_monotonic=now_mono,
                received_at_utc=now_utc,
            )
            self._slots[camera_id] = slot
            return slot

    def get(self, camera_id: UUID) -> PreviewFrameSlot | None:
        now_mono = self._clock()
        with self._lock:
            slot = self._slots.get(camera_id)
            if slot is None:
                return None
            if (now_mono - slot.received_monotonic) > self._ttl_sec:
                del self._slots[camera_id]
                return None
            return slot

    def get_age_sec(self, camera_id: UUID) -> float | None:
        now_mono = self._clock()
        with self._lock:
            slot = self._slots.get(camera_id)
            if slot is None:
                return None
            age = now_mono - slot.received_monotonic
            if age > self._ttl_sec:
                del self._slots[camera_id]
                return None
            return max(0.0, age)

    def get_jpeg(self, camera_id: UUID, *, hud: bool = True) -> bytes | None:
        slot = self.get(camera_id)
        if slot is None:
            return None
        return slot.hud_jpeg if hud else slot.clean_jpeg

    def clear(self) -> None:
        with self._lock:
            self._slots.clear()
            self._seq_by_cam.clear()


live_preview_store = LivePreviewStore()
