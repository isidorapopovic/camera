from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np

from vision.sources.file_source import FileVideoSource


def _write_temp_mp4(path: Path, fps: float = 30.0, num_frames: int = 60) -> None:
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(path), fourcc, fps, (160, 120))
    assert writer.isOpened()
    for i in range(num_frames):
        frame = np.full((120, 160, 3), i % 255, dtype=np.uint8)
        writer.write(frame)
    writer.release()


def test_file_source_deterministic_pts_sampling_zero_drops(tmp_path: Path) -> None:
    clip = tmp_path / "sample.mp4"
    _write_temp_mp4(clip, fps=30.0, num_frames=60)
    start_utc = datetime(2026, 12, 29, 8, 0, 0, tzinfo=timezone.utc)

    src = FileVideoSource(clip, clip_start_utc=start_utc, target_person_fps=6.0)
    src.open()
    frames = []
    while (frame := src.read()) is not None:
        frames.append(frame)
    stats = src.stats()
    src.close()

    assert len(frames) == 12
    assert stats.frames_dropped == 0
    assert stats.source_clock_type == "video_pts"
    assert frames[0].pts_ms == 0
    assert frames[0].timestamp_utc == start_utc
    assert all(b.pts_ms > a.pts_ms for a, b in zip(frames, frames[1:]))
    assert all(b.timestamp_utc > a.timestamp_utc for a, b in zip(frames, frames[1:]))
