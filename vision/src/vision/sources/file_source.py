from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import cv2

from vision.models import Frame, SourceType, VideoSourceStats


class FileVideoSource:
    """Deterministic recorded-video source (zero frame drops, video_pts timestamps)."""

    def __init__(
        self,
        path: str | Path,
        clip_start_utc: datetime,
        target_person_fps: float = 6.0,
    ) -> None:
        self._path = Path(path)
        self._clip_start_utc = clip_start_utc
        self._sample_interval_ms = 1000.0 / max(target_person_fps, 0.1)
        self._cap: cv2.VideoCapture | None = None
        self._native_fps: float = 0.0
        self._raw_index: int = 0
        self._emitted_count: int = 0
        self._next_sample_pts_ms: float = 0.0

    @property
    def source_type(self) -> SourceType:
        return "file"

    @property
    def native_fps(self) -> float:
        return self._native_fps

    @property
    def is_connected(self) -> bool:
        return self._cap is not None and self._cap.isOpened()

    def open(self) -> None:
        if not self._path.exists():
            raise FileNotFoundError(f"Video file not found: {self._path}")
        cap = cv2.VideoCapture(str(self._path))
        if not cap.isOpened():
            raise RuntimeError(f"Failed to open video file: {self._path}")
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        self._native_fps = fps if fps > 0.0 else 30.0
        self._cap = cap
        self._raw_index = 0
        self._emitted_count = 0
        self._next_sample_pts_ms = 0.0

    def read(self) -> Frame | None:
        if self._cap is None:
            return None

        while True:
            ok, image_bgr = self._cap.read()
            if not ok or image_bgr is None:
                return None

            raw_idx = self._raw_index
            self._raw_index += 1
            pts_ms_exact = (raw_idx / self._native_fps) * 1000.0

            # Drift-free deterministic PTS target schedule
            if pts_ms_exact + 1e-3 < self._next_sample_pts_ms:
                continue

            pts_ms = int(round(pts_ms_exact))
            self._next_sample_pts_ms += self._sample_interval_ms
            self._emitted_count += 1
            h, w = image_bgr.shape[:2]
            return Frame(
                frame_index=raw_idx,
                timestamp_utc=self._clip_start_utc + timedelta(milliseconds=pts_ms),
                pts_ms=pts_ms,
                width=w,
                height=h,
                image_bgr=image_bgr,
                source_clock_type="video_pts",
            )

    def stats(self) -> VideoSourceStats:
        return VideoSourceStats(
            frames_read=self._emitted_count,
            frames_dropped=0,
            reconnect_attempts=0,
            last_frame_age_sec=0.0 if self._emitted_count > 0 else None,
            source_clock_type="video_pts",
        )

    def close(self) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None
