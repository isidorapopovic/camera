from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import numpy as np

from vision.config_client import WorkerCameraConfig
from vision.models import Frame, WorkerMetrics
from vision.worker import run_worker_loop

from ..fakes import FakeDetector, FakeTracker, FakeVideoSource


class _CapturingClient:
    def __init__(self) -> None:
        self.heartbeats: list[tuple[WorkerMetrics, str]] = []

    def send_heartbeat(self, metrics: WorkerMetrics, status: str = "online") -> dict:
        self.heartbeats.append((metrics, status))
        return {"ok": True, "camera_id": str(metrics.camera_id), "status": status}


def test_worker_runs_with_zero_zones_and_emits_heartbeat() -> None:
    cam_id = uuid4()
    store_id = uuid4()
    cfg = WorkerCameraConfig(
        camera_id=cam_id,
        store_id=store_id,
        name="Zero Zone Cam",
        source_type="file",
        source_ref="synth.mp4",
        credentials_env_key=None,
        target_person_fps=6.0,
        shelf_check_interval_sec=45,
        dwell_stop_sec=3.0,
        dwell_engaged_sec=15.0,
        save_blurred_alert_snapshots=True,
        zones=(),
    )
    t0 = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)
    frames = [
        Frame(
            frame_index=i,
            timestamp_utc=t0,
            pts_ms=i * 167,
            width=64,
            height=64,
            image_bgr=np.zeros((64, 64, 3), dtype=np.uint8),
            source_clock_type="video_pts",
        )
        for i in range(6)
    ]
    client = _CapturingClient()
    metrics = run_worker_loop(
        config=cfg,
        source=FakeVideoSource(frames),
        detector=FakeDetector(),
        tracker=FakeTracker(),
        client=client,  # type: ignore[arg-type]
        heartbeat_every_frames=3,
    )
    assert metrics.camera_id == cam_id
    assert metrics.processing_fps > 0.0
    assert len(client.heartbeats) >= 2
    assert all(st == "online" for _, st in client.heartbeats)
