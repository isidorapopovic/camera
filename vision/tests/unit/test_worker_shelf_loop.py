from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import numpy as np

from vision.config_client import WorkerCameraConfig
from vision.models import (
    Detection,
    Frame,
    NormalizedBBox,
    NormalizedPoint,
    ShelfReferenceBundle,
    ShelfState,
    WorkerMetrics,
    ZoneConfig,
)
from vision.shelf.reference_v1 import ReferenceCompareV1
from vision.worker import run_worker_loop

from ..fakes import FakeDetector, FakeShelfChecker, FakeTracker, FakeVideoSource, InMemoryEventBuffer


class _CapturingClient:
    def send_heartbeat(self, metrics: WorkerMetrics, status: str = "online") -> dict:
        return {"ok": True, "camera_id": str(metrics.camera_id), "status": status}


class _SpyPrivacyFilter:
    def __init__(self) -> None:
        self.calls: int = 0
        self.last_box_count: int = 0

    def blur_persons(self, frame: Frame, person_boxes) -> np.ndarray:
        self.calls += 1
        self.last_box_count = len(person_boxes)
        return np.full_like(frame.image_bgr, 128)


def _textured_frame(idx: int, t0: datetime, step_ms: int = 1000) -> Frame:
    rng = np.random.default_rng(42)
    img = rng.integers(30, 220, size=(120, 160, 3), dtype=np.uint8)
    return Frame(
        frame_index=idx,
        timestamp_utc=t0 + timedelta(milliseconds=idx * step_ms),
        pts_ms=idx * step_ms,
        width=160,
        height=120,
        image_bgr=img,
        source_clock_type="video_pts",
    )


def _shelf_config(
    cam_id,
    zone_id,
    *,
    interval_sec: int = 45,
    save_snapshots: bool = True,
) -> WorkerCameraConfig:
    return WorkerCameraConfig(
        camera_id=cam_id,
        store_id=uuid4(),
        name="Shelf Cam",
        source_type="file",
        source_ref="shelf.mp4",
        credentials_env_key=None,
        target_person_fps=1.0,
        shelf_check_interval_sec=interval_sec,
        dwell_stop_sec=3.0,
        dwell_engaged_sec=15.0,
        save_blurred_alert_snapshots=save_snapshots,
        zones=(
            ZoneConfig(
                zone_id=zone_id,
                camera_id=cam_id,
                name="Coffee Shelf",
                zone_type="shelf",
                polygon_norm=(
                    NormalizedPoint(0.2, 0.2),
                    NormalizedPoint(0.8, 0.2),
                    NormalizedPoint(0.8, 0.8),
                    NormalizedPoint(0.2, 0.8),
                ),
            ),
        ),
    )


def test_shelf_check_runs_on_configured_interval_not_every_person_frame() -> None:
    cam_id, zone_id = uuid4(), uuid4()
    cfg = _shelf_config(cam_id, zone_id, interval_sec=45)
    t0 = datetime(2026, 12, 29, 10, 0, 0, tzinfo=timezone.utc)
    frames = [_textured_frame(i, t0, step_ms=1000) for i in range(100)]
    buf = InMemoryEventBuffer()

    run_worker_loop(
        config=cfg,
        source=FakeVideoSource(frames),
        detector=FakeDetector(),
        tracker=FakeTracker(),
        client=_CapturingClient(),  # type: ignore[arg-type]
        event_buffer=buf,
        shelf_checker=FakeShelfChecker(ShelfState.FULL),
    )
    obs = [e for e in buf.dequeue_batch(limit=100) if e.type == "shelf_observation"]
    assert len(obs) == 3
    assert [o.occurred_at_utc for o in obs] == [
        t0,
        t0 + timedelta(seconds=45),
        t0 + timedelta(seconds=90),
    ]


def test_occluded_shelf_emits_unknown_with_reason_and_null_confidence() -> None:
    cam_id, zone_id = uuid4(), uuid4()
    cfg = _shelf_config(cam_id, zone_id, interval_sec=45)
    t0 = datetime(2026, 12, 29, 10, 0, 0, tzinfo=timezone.utc)
    frame = _textured_frame(0, t0)
    person = Detection(
        bbox_norm=NormalizedBBox(0.3, 0.3, 0.7, 0.7),
        confidence=0.9,
        class_id=0,
        class_name="person",
    )
    refs = {
        zone_id: ShelfReferenceBundle(
            zone_id=zone_id,
            full_image_bgr=frame.image_bgr.copy(),
            empty_image_bgr=np.full_like(frame.image_bgr, 220),
        )
    }
    buf = InMemoryEventBuffer()
    run_worker_loop(
        config=cfg,
        source=FakeVideoSource([frame]),
        detector=FakeDetector([[person]]),
        tracker=FakeTracker(),
        client=_CapturingClient(),  # type: ignore[arg-type]
        event_buffer=buf,
        shelf_checker=ReferenceCompareV1(),
        shelf_references=refs,
    )
    obs = [e for e in buf.dequeue_batch(limit=10) if e.type == "shelf_observation"]
    assert len(obs) == 1
    assert obs[0].payload["state"] == "unknown"
    assert obs[0].payload["unknown_reason"] == "occluded_by_person"
    assert obs[0].payload["confidence_score"] is None


def test_missing_reference_emits_unknown_missing_reference() -> None:
    cam_id, zone_id = uuid4(), uuid4()
    cfg = _shelf_config(cam_id, zone_id, interval_sec=45)
    t0 = datetime(2026, 12, 29, 10, 0, 0, tzinfo=timezone.utc)
    frame = _textured_frame(0, t0)
    buf = InMemoryEventBuffer()

    run_worker_loop(
        config=cfg,
        source=FakeVideoSource([frame]),
        detector=FakeDetector(),
        tracker=FakeTracker(),
        client=_CapturingClient(),  # type: ignore[arg-type]
        event_buffer=buf,
        shelf_checker=ReferenceCompareV1(),
        shelf_references={},
    )
    obs = [e for e in buf.dequeue_batch(limit=10) if e.type == "shelf_observation"]
    assert len(obs) == 1
    assert obs[0].payload["state"] == "unknown"
    assert obs[0].payload["unknown_reason"] == "missing_reference"
    assert obs[0].payload["confidence_score"] is None


def test_alert_snapshot_blurred_only_when_store_setting_enabled(tmp_path: Path) -> None:
    cam_id, zone_id = uuid4(), uuid4()
    t0 = datetime(2026, 12, 29, 10, 0, 0, tzinfo=timezone.utc)
    frame = _textured_frame(0, t0)
    person = Detection(
        bbox_norm=NormalizedBBox(0.0, 0.0, 0.1, 0.1),
        confidence=0.8,
        class_id=0,
        class_name="person",
    )

    # Enabled -> privacy filter invoked and PNG saved
    spy_on = _SpyPrivacyFilter()
    buf_on = InMemoryEventBuffer()
    cfg_on = _shelf_config(cam_id, zone_id, save_snapshots=True)
    run_worker_loop(
        config=cfg_on,
        source=FakeVideoSource([frame]),
        detector=FakeDetector([[person]]),
        tracker=FakeTracker(),
        client=_CapturingClient(),  # type: ignore[arg-type]
        event_buffer=buf_on,
        shelf_checker=FakeShelfChecker(ShelfState.EMPTY),
        privacy_filter=spy_on,
        alert_snapshot_dir=tmp_path / "alerts",
    )
    obs_on = [e for e in buf_on.dequeue_batch(limit=10) if e.type == "shelf_observation"]
    assert spy_on.calls == 1
    assert spy_on.last_box_count == 1
    assert obs_on[0].payload["blurred_snapshot_path"].startswith("/api/v1/media/alerts/")
    assert len(list((tmp_path / "alerts" / str(cfg_on.store_id)).glob("*.png"))) == 1

    # Disabled -> zero blur calls, zero files written
    spy_off = _SpyPrivacyFilter()
    buf_off = InMemoryEventBuffer()
    cfg_off = _shelf_config(cam_id, zone_id, save_snapshots=False)
    run_worker_loop(
        config=cfg_off,
        source=FakeVideoSource([frame]),
        detector=FakeDetector([[person]]),
        tracker=FakeTracker(),
        client=_CapturingClient(),  # type: ignore[arg-type]
        event_buffer=buf_off,
        shelf_checker=FakeShelfChecker(ShelfState.EMPTY),
        privacy_filter=spy_off,
        alert_snapshot_dir=tmp_path / "alerts_off",
    )
    obs_off = [e for e in buf_off.dequeue_batch(limit=10) if e.type == "shelf_observation"]
    assert spy_off.calls == 0
    assert obs_off[0].payload["blurred_snapshot_path"] is None
    assert not (tmp_path / "alerts_off").exists()
