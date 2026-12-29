from __future__ import annotations

import threading
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import httpx
import numpy as np

from vision.config_client import WorkerCameraConfig
from vision.models import (
    Detection,
    Frame,
    NormalizedBBox,
    NormalizedPoint,
    Track,
    WorkerMetrics,
    ZoneConfig,
)
from vision.worker import run_worker_loop

from ..fakes import FakeDetector, FakeVideoSource, InMemoryEventBuffer


class _CapturingClient:
    def __init__(self, fail_with: Exception | None = None) -> None:
        self.heartbeats: list[tuple[WorkerMetrics, str]] = []
        self._fail_with = fail_with

    def send_heartbeat(self, metrics: WorkerMetrics, status: str = "online") -> dict:
        if self._fail_with is not None:
            raise self._fail_with
        self.heartbeats.append((metrics, status))
        return {"ok": True, "camera_id": str(metrics.camera_id), "status": status}


class _ScriptedTracker:
    """Returns exact scripted Track lists per frame index."""

    def __init__(self, scripted: Sequence[list[Track]]) -> None:
        self._scripted = list(scripted)
        self._idx = 0

    def update(self, detections: Sequence[Detection], frame_ts_ms: int, frame_index: int) -> list[Track]:
        if self._idx < len(self._scripted):
            out = self._scripted[self._idx]
            self._idx += 1
            return list(out)
        return []

    def reset(self) -> None:
        self._idx = 0


def _make_track(track_id: int, sid: UUID, cx: float, by: float) -> Track:
    bbox = NormalizedBBox(x1=max(0.0, cx - 0.05), y1=max(0.0, by - 0.2), x2=min(1.0, cx + 0.05), y2=by)
    return Track(
        track_id=track_id,
        track_session_id=sid,
        bbox_norm=bbox,
        floor_point=NormalizedPoint(x=cx, y=by),
        confidence=0.9,
        state="active",
        age_frames=1,
        hits=1,
    )


def _make_frames(count: int, t0: datetime, step_ms: int = 1000) -> list[Frame]:
    return [
        Frame(
            frame_index=i,
            timestamp_utc=t0 + timedelta(milliseconds=i * step_ms),
            pts_ms=i * step_ms,
            width=64,
            height=64,
            image_bgr=np.zeros((64, 64, 3), dtype=np.uint8),
            source_clock_type="video_pts",
        )
        for i in range(count)
    ]


def _make_config(zones: tuple[ZoneConfig, ...]) -> WorkerCameraConfig:
    cam_id = zones[0].camera_id if zones else uuid4()
    return WorkerCameraConfig(
        camera_id=cam_id,
        store_id=uuid4(),
        name="Worker Event Cam",
        source_type="file",
        source_ref="synth.mp4",
        credentials_env_key=None,
        target_person_fps=6.0,
        shelf_check_interval_sec=45,
        dwell_stop_sec=3.0,
        dwell_engaged_sec=15.0,
        save_blurred_alert_snapshots=True,
        zones=zones,
    )


def test_worker_emits_visit_and_stitched_dwell_envelopes_matching_schema() -> None:
    cam_id = uuid4()
    entrance = ZoneConfig(
        zone_id=uuid4(),
        camera_id=cam_id,
        name="Entrance",
        zone_type="entrance_line",
        polygon_norm=(NormalizedPoint(0.1, 0.3), NormalizedPoint(0.9, 0.3)),
        inward_vector=(0.0, 1.0),
    )
    shelf = ZoneConfig(
        zone_id=uuid4(),
        camera_id=cam_id,
        name="Coffee Shelf",
        zone_type="shelf",
        polygon_norm=(
            NormalizedPoint(0.2, 0.4),
            NormalizedPoint(0.8, 0.4),
            NormalizedPoint(0.8, 0.9),
            NormalizedPoint(0.2, 0.9),
        ),
    )
    cfg = _make_config((entrance, shelf))
    t0 = datetime(2026, 12, 29, 10, 0, 0, tzinfo=timezone.utc)
    # 12 frames at 1s step (pts: 0..11000ms)
    frames = _make_frames(12, t0, step_ms=1000)

    sid1 = uuid4()
    sid2 = uuid4()
    # Cross entrance line inward between t=0 (y=0.2) and t=1 (y=0.5).
    # Stay in shelf t=1..2 (id=1, x=0.50, y=0.50).
    # Disappear t=3..4 (2 missed frames -> pending_stitch, last_seen=2000ms).
    # Wait: t=3 -> missed=1, t=4 -> missed=2 (enters pending_stitch).
    # Reappear t=5 with new track_id=2, 0.04 away (x=0.54, y=0.50) — gap=3s? No, last_seen=2000ms -> t=4 is 2.0s!
    # So disappear only at t=3 (gap=1s) -> Wait: exit_grace_frames=2 needs 2 missed frames, so use step_ms=500!
    frames = _make_frames(24, t0, step_ms=500)
    scripted: list[list[Track]] = []
    for i in range(24):
        ts_ms = i * 500
        if ts_ms == 0:
            scripted.append([_make_track(1, sid1, 0.50, 0.20)])
        elif ts_ms in (500, 1000, 1500, 2000):
            scripted.append([_make_track(1, sid1, 0.50, 0.50)])
        elif ts_ms in (2500, 3000):
            # Missing for 1.0s (2 frames -> enters pending_stitch, last_seen=2000ms)
            scripted.append([])
        elif ts_ms in (3500, 4000, 4500, 5000, 5500, 6000):
            # Reappears at t=3500ms (1.5s <= 2.5s after last_seen=2000ms), 0.04 <= 0.06 away
            scripted.append([_make_track(2, sid2, 0.54, 0.50)])
        else:
            # Gone long enough (>2.5s after 6000ms) to finalize before EOF
            scripted.append([])

    buf = InMemoryEventBuffer()
    client = _CapturingClient()
    metrics = run_worker_loop(
        config=cfg,
        source=FakeVideoSource(frames),
        detector=FakeDetector(),
        tracker=_ScriptedTracker(scripted),
        client=client,  # type: ignore[arg-type]
        event_buffer=buf,
        heartbeat_every_frames=6,
    )

    events = buf.dequeue_batch(limit=50)
    visits = [e for e in events if e.type == "visit_event"]
    dwells = [e for e in events if e.type == "dwell_event"]

    assert len(visits) == 1
    assert visits[0].payload["direction"] == "inward"
    assert visits[0].payload["zone_id"] == str(entrance.zone_id)
    assert visits[0].schema_version == 1

    assert len(dwells) == 1
    assert dwells[0].payload["zone_id"] == str(shelf.zone_id)
    assert dwells[0].payload["stitched_segments"] == 2
    assert dwells[0].payload["is_stop"] is True
    assert dwells[0].payload["is_engaged"] is False
    assert dwells[0].payload["duration_sec"] == 5.5
    assert metrics.buffer_pending_count == 2


def test_worker_flushes_open_dwell_on_eof() -> None:
    cam_id = uuid4()
    shelf = ZoneConfig(
        zone_id=uuid4(),
        camera_id=cam_id,
        name="Snack Shelf",
        zone_type="shelf",
        polygon_norm=(
            NormalizedPoint(0.1, 0.1),
            NormalizedPoint(0.9, 0.1),
            NormalizedPoint(0.9, 0.9),
            NormalizedPoint(0.1, 0.9),
        ),
    )
    cfg = _make_config((shelf,))
    t0 = datetime(2026, 12, 29, 10, 0, 0, tzinfo=timezone.utc)
    frames = _make_frames(5, t0, step_ms=1000)
    sid = uuid4()
    scripted = [[_make_track(1, sid, 0.5, 0.5)] for _ in range(5)]

    buf = InMemoryEventBuffer()
    run_worker_loop(
        config=cfg,
        source=FakeVideoSource(frames),
        detector=FakeDetector(),
        tracker=_ScriptedTracker(scripted),
        client=_CapturingClient(),  # type: ignore[arg-type]
        event_buffer=buf,
    )
    dwells = [e for e in buf.dequeue_batch(limit=10) if e.type == "dwell_event"]
    assert len(dwells) == 1
    assert dwells[0].payload["duration_sec"] == 4.0
    assert dwells[0].payload["is_stop"] is True


def test_worker_flushes_open_dwell_on_stop_event() -> None:
    cam_id = uuid4()
    shelf = ZoneConfig(
        zone_id=uuid4(),
        camera_id=cam_id,
        name="Dairy Shelf",
        zone_type="shelf",
        polygon_norm=(
            NormalizedPoint(0.1, 0.1),
            NormalizedPoint(0.9, 0.1),
            NormalizedPoint(0.9, 0.9),
            NormalizedPoint(0.1, 0.9),
        ),
    )
    cfg = _make_config((shelf,))
    t0 = datetime(2026, 12, 29, 10, 0, 0, tzinfo=timezone.utc)
    frames = _make_frames(10, t0, step_ms=1000)
    sid = uuid4()
    stop_event = threading.Event()

    class _StopAfterFourTracker(_ScriptedTracker):
        def update(self, detections: Sequence[Detection], frame_ts_ms: int, frame_index: int) -> list[Track]:
            if frame_index == 4:
                stop_event.set()
            return [_make_track(1, sid, 0.5, 0.5)]

    buf = InMemoryEventBuffer()
    run_worker_loop(
        config=cfg,
        source=FakeVideoSource(frames),
        detector=FakeDetector(),
        tracker=_StopAfterFourTracker([]),
        client=_CapturingClient(),  # type: ignore[arg-type]
        event_buffer=buf,
        stop_event=stop_event,
    )
    dwells = [e for e in buf.dequeue_batch(limit=10) if e.type == "dwell_event"]
    assert len(dwells) == 1
    assert dwells[0].payload["duration_sec"] == 4.0
    assert dwells[0].payload["is_stop"] is True


def test_worker_caps_anomalous_dwell_at_1800s() -> None:
    cam_id = uuid4()
    shelf = ZoneConfig(
        zone_id=uuid4(),
        camera_id=cam_id,
        name="Display Shelf",
        zone_type="shelf",
        polygon_norm=(
            NormalizedPoint(0.1, 0.1),
            NormalizedPoint(0.9, 0.1),
            NormalizedPoint(0.9, 0.9),
            NormalizedPoint(0.1, 0.9),
        ),
    )
    cfg = _make_config((shelf,))
    t0 = datetime(2026, 12, 29, 10, 0, 0, tzinfo=timezone.utc)
    frames = _make_frames(2, t0, step_ms=2_000_000)
    sid = uuid4()
    scripted = [[_make_track(1, sid, 0.5, 0.5)], [_make_track(1, sid, 0.5, 0.5)]]

    buf = InMemoryEventBuffer()
    run_worker_loop(
        config=cfg,
        source=FakeVideoSource(frames),
        detector=FakeDetector(),
        tracker=_ScriptedTracker(scripted),
        client=_CapturingClient(),  # type: ignore[arg-type]
        event_buffer=buf,
    )
    dwells = [e for e in buf.dequeue_batch(limit=10) if e.type == "dwell_event"]
    assert len(dwells) == 1
    assert dwells[0].payload["duration_sec"] == 1800.0
    assert dwells[0].payload["is_anomaly"] is True


def test_all_event_envelopes_carry_uuid_and_schema_version_1_and_survive_heartbeat_outage() -> None:
    cam_id = uuid4()
    entrance = ZoneConfig(
        zone_id=uuid4(),
        camera_id=cam_id,
        name="Entrance",
        zone_type="entrance_line",
        polygon_norm=(NormalizedPoint(0.1, 0.5), NormalizedPoint(0.9, 0.5)),
        inward_vector=(0.0, 1.0),
    )
    cfg = _make_config((entrance,))
    t0 = datetime(2026, 12, 29, 10, 0, 0, tzinfo=timezone.utc)
    frames = _make_frames(3, t0, step_ms=500)
    sid = uuid4()
    scripted = [
        [_make_track(1, sid, 0.5, 0.3)],
        [_make_track(1, sid, 0.5, 0.7)],
        [_make_track(1, sid, 0.5, 0.8)],
    ]
    buf = InMemoryEventBuffer()
    failing_client = _CapturingClient(fail_with=httpx.ConnectError("backend down"))

    metrics = run_worker_loop(
        config=cfg,
        source=FakeVideoSource(frames),
        detector=FakeDetector(),
        tracker=_ScriptedTracker(scripted),
        client=failing_client,  # type: ignore[arg-type]
        event_buffer=buf,
        heartbeat_every_frames=1,
    )
    events = buf.dequeue_batch(limit=10)
    assert len(events) == 1
    ev = events[0]
    assert isinstance(ev.event_id, UUID)
    assert ev.schema_version == 1
    assert ev.store_id == cfg.store_id
    assert ev.camera_id == cfg.camera_id
    assert metrics.buffer_pending_count == 1
