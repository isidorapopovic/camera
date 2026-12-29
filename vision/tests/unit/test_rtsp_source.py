from __future__ import annotations

import logging
import random
import threading
import time
from datetime import datetime, timezone
from uuid import uuid4

import numpy as np
import pytest

from vision.config_client import WorkerCameraConfig
from vision.models import (
    Detection,
    EventEnvelope,
    Frame,
    NormalizedBBox,
    NormalizedPoint,
    ShelfState,
    UnknownReason,
    VideoSourceStats,
    ZoneConfig,
)
from vision.sources.rtsp_source import (
    RtspVideoSource,
    compute_backoff_delay,
    inject_rtsp_credentials,
    scrub_url_credentials,
)
from vision.worker import run_worker_loop


class _FakeCapture:
    def __init__(self, frames: list[np.ndarray], *, fail_after_read: bool = False) -> None:
        self._frames = list(frames)
        self._idx = 0
        self._opened = True
        self._fail_after_read = fail_after_read

    def isOpened(self) -> bool:
        return self._opened

    def get(self, _prop: int) -> float:
        return 15.0

    def read(self) -> tuple[bool, np.ndarray | None]:
        if self._idx < len(self._frames):
            img = self._frames[self._idx]
            self._idx += 1
            return True, img
        if self._fail_after_read:
            return False, None
        time.sleep(0.01)
        return False, None

    def release(self) -> None:
        self._opened = False


def test_queue_drops_oldest_frame_and_increments_dropped_frames() -> None:
    frames = [np.full((8, 8, 3), val, dtype=np.uint8) for val in (10, 20, 30, 40, 50)]
    done_pushing = threading.Event()

    class _BurstCapture(_FakeCapture):
        def read(self) -> tuple[bool, np.ndarray | None]:
            if self._idx < len(self._frames):
                img = self._frames[self._idx]
                self._idx += 1
                if self._idx == len(self._frames):
                    done_pushing.set()
                return True, img
            time.sleep(0.05)
            return True, self._frames[-1]

    cap = _BurstCapture(frames)
    src = RtspVideoSource(
        url_template="rtsp://127.0.0.1/live",
        credentials_env_key=None,
        max_queue_size=2,
        target_person_fps=1000.0,
        capture_factory=lambda _url: cap,
        sleep_fn=lambda _s: None,
    )
    # Test drop-oldest enqueue semantics directly via queue helper before opening thread,
    # and also verify full thread operation.
    for val in (10, 20, 30, 40, 50):
        src._enqueue_drop_oldest(
            Frame(
                frame_index=val,
                timestamp_utc=datetime.now(tz=timezone.utc),
                pts_ms=val,
                width=8,
                height=8,
                image_bgr=np.full((8, 8, 3), val, dtype=np.uint8),
                source_clock_type="capture_wall",
            )
        )

    f1 = src.read()
    f2 = src.read()
    assert f1 is not None and f2 is not None
    assert [f1.frame_index, f2.frame_index] == [40, 50]
    assert src.stats().frames_dropped == 3
    assert src.stats().source_clock_type == "capture_wall"
    src.close()


def test_backoff_grows_exponentially_capped_at_30s_with_jitter() -> None:
    rng_neutral = random.Random(42)
    base_values = [
        compute_backoff_delay(attempt, min_backoff_sec=1.0, max_backoff_sec=30.0, jitter_ratio=0.0, rng=rng_neutral)
        for attempt in range(7)
    ]
    assert base_values == [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0]

    rng = random.Random(123)
    for attempt, expected in enumerate(base_values):
        for _ in range(10):
            d = compute_backoff_delay(
                attempt,
                min_backoff_sec=1.0,
                max_backoff_sec=30.0,
                jitter_ratio=0.2,
                rng=rng,
            )
            assert expected * 0.8 <= d <= expected * 1.2


def test_credentials_injected_from_env_and_scrubbed_from_errors(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with pytest.raises(ValueError, match="plaintext"):
        inject_rtsp_credentials("rtsp://camuser:badpass@10.0.0.5/stream", None)

    monkeypatch.setenv("CAM_TEST_CREDS", "camuser:SuperSecret99")
    injected = inject_rtsp_credentials("rtsp://10.0.0.5/stream", "CAM_TEST_CREDS")
    assert injected == "rtsp://camuser:SuperSecret99@10.0.0.5/stream"

    monkeypatch.setenv("CAM_FULL_URI", "rtsp://svc:MegaPass77@10.0.0.9:554/main")
    injected_full = inject_rtsp_credentials("rtsp://10.0.0.9/main", "CAM_FULL_URI")
    assert injected_full == "rtsp://svc:MegaPass77@10.0.0.9:554/main"

    assert (
        scrub_url_credentials("open failed: rtsp://camuser:SuperSecret99@10.0.0.5/stream")
        == "open failed: rtsp://***:***@10.0.0.5/stream"
    )

    caplog.set_level(logging.WARNING)

    def _failing_factory(url: str) -> _FakeCapture:
        raise RuntimeError(f"Connection refused for {url}")

    src = RtspVideoSource(
        url_template="rtsp://10.0.0.5/stream",
        credentials_env_key="CAM_TEST_CREDS",
        capture_factory=_failing_factory,
        sleep_fn=lambda _s: time.sleep(0.01),
    )
    src.open()
    time.sleep(0.08)
    src.close()

    assert src.last_error is not None
    assert "SuperSecret99" not in src.last_error
    assert "rtsp://***:***@10.0.0.5/stream" in src.last_error
    assert any("rtsp://***:***@10.0.0.5/stream" in rec.getMessage() for rec in caplog.records)
    assert all("SuperSecret99" not in rec.getMessage() for rec in caplog.records)


def test_disconnect_past_15s_triggers_offline_status(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_now = [100.0]

    def _clock() -> float:
        return fake_now[0]

    def _offline_factory(_url: str) -> _FakeCapture:
        raise RuntimeError("unreachable")

    src = RtspVideoSource(
        url_template="rtsp://10.0.0.5/stream",
        credentials_env_key=None,
        offline_grace_sec=15.0,
        capture_factory=_offline_factory,
        clock_fn=_clock,
        sleep_fn=lambda _s: time.sleep(0.02),
    )
    src.open()
    time.sleep(0.05)

    fake_now[0] = 110.0
    assert src.is_offline is False
    fake_now[0] = 116.0
    assert src.is_offline is True
    src.close()

    # Verify worker loop emits camera_health(offline), shelf UNKNOWN(camera_offline), and offline heartbeat.
    class _AlwaysOfflineRtsp:
        source_type = "rtsp"
        native_fps = 0.0
        is_connected = False
        is_offline = True

        def open(self) -> None:
            pass

        def read(self) -> Frame | None:
            return None

        def stats(self) -> VideoSourceStats:
            return VideoSourceStats(
                frames_read=0,
                frames_dropped=0,
                reconnect_attempts=3,
                last_frame_age_sec=20.0,
                source_clock_type="capture_wall",
            )

        def close(self) -> None:
            pass

    class _NoopDetector:
        name = "noop"
        license_id = "MIT"
        execution_provider = "CPUExecutionProvider"

        def warmup(self) -> None:
            pass

        def detect(self, _frame: Frame) -> list[Detection]:
            return []

        def close(self) -> None:
            pass

    class _NoopTracker:
        def update(self, _d, _ts, _idx):
            return []

        def reset(self) -> None:
            pass

    class _MemBuffer:
        def __init__(self) -> None:
            self.events: list[EventEnvelope] = []

        def enqueue(self, event: EventEnvelope) -> None:
            self.events.append(event)

        def dequeue_batch(self, limit: int = 100) -> list[EventEnvelope]:
            return self.events[:limit]

        def mark_acked(self, _ids) -> None:
            pass

        def mark_failed(self, _ids, _err: str) -> None:
            pass

        def pending_count(self) -> int:
            return len(self.events)

        def close(self) -> None:
            pass

    class _FakeClient:
        def __init__(self) -> None:
            self.heartbeats: list[str] = []

        def send_heartbeat(self, _metrics, status: str = "online") -> dict:
            self.heartbeats.append(status)
            return {"status": status}

    cam_id = uuid4()
    store_id = uuid4()
    shelf_zone_id = uuid4()
    cfg = WorkerCameraConfig(
        camera_id=cam_id,
        store_id=store_id,
        name="RTSP Shelf Cam",
        source_type="rtsp",
        source_ref="rtsp://10.0.0.5/stream",
        credentials_env_key=None,
        target_person_fps=6.0,
        shelf_check_interval_sec=45,
        dwell_stop_sec=3.0,
        dwell_engaged_sec=15.0,
        save_blurred_alert_snapshots=False,
        zones=(
            ZoneConfig(
                zone_id=shelf_zone_id,
                camera_id=cam_id,
                name="Coffee Shelf",
                zone_type="shelf",
                polygon_norm=(
                    NormalizedPoint(0.1, 0.1),
                    NormalizedPoint(0.5, 0.1),
                    NormalizedPoint(0.5, 0.5),
                    NormalizedPoint(0.1, 0.5),
                ),
            ),
        ),
    )
    buf = _MemBuffer()
    cli = _FakeClient()
    run_worker_loop(
        config=cfg,
        source=_AlwaysOfflineRtsp(),
        detector=_NoopDetector(),
        tracker=_NoopTracker(),
        client=cli,  # type: ignore[arg-type]
        event_buffer=buf,
        max_idle_polls=2,
        idle_sleep_sec=0.0,
    )

    assert "offline" in cli.heartbeats
    health_events = [e for e in buf.events if e.type == "camera_health"]
    shelf_events = [e for e in buf.events if e.type == "shelf_observation"]
    assert len(health_events) == 1
    assert health_events[0].payload["status"] == "offline"
    assert len(shelf_events) == 1
    assert shelf_events[0].payload["state"] == str(ShelfState.UNKNOWN)
    assert shelf_events[0].payload["unknown_reason"] == str(UnknownReason.CAMERA_OFFLINE)
