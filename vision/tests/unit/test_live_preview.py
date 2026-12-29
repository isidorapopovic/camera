from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import cv2
import httpx
import numpy as np
import pytest

from vision.config_client import WorkerCameraConfig
from vision.models import (
    Detection,
    Frame,
    NormalizedBBox,
    NormalizedPoint,
    ShelfState,
    Track,
    ZoneConfig,
)
from vision.preview import draw_operational_hud, render_blurred_preview
from vision.privacy.blur import PersonBlurFilter
from vision.worker import run_worker_loop

from ..fakes import FakeDetector, FakeVideoSource


class _NoopTracker:
    def update(self, detections, frame_ts_ms: int, frame_index: int):
        return []

    def reset(self) -> None:
        return None


def _make_textured_frame(width: int = 320, height: int = 240) -> Frame:
    rng = np.random.default_rng(7)
    img = rng.integers(0, 255, size=(height, width, 3), dtype=np.uint8)
    return Frame(
        frame_index=1,
        timestamp_utc=datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone.utc),
        pts_ms=1000,
        width=width,
        height=height,
        image_bgr=img,
        source_clock_type="video_pts",
    )


def _sample_zones(camera_id) -> tuple[ZoneConfig, ...]:
    return (
        ZoneConfig(
            zone_id=uuid4(),
            camera_id=camera_id,
            name="Main Entrance",
            zone_type="entrance_line",
            polygon_norm=(NormalizedPoint(0.1, 0.8), NormalizedPoint(0.9, 0.8)),
            inward_vector=(0.0, -1.0),
        ),
        ZoneConfig(
            zone_id=uuid4(),
            camera_id=camera_id,
            name="Aisle 1",
            zone_type="aisle",
            polygon_norm=(
                NormalizedPoint(0.1, 0.4),
                NormalizedPoint(0.45, 0.4),
                NormalizedPoint(0.45, 0.75),
                NormalizedPoint(0.1, 0.75),
            ),
        ),
        ZoneConfig(
            zone_id=uuid4(),
            camera_id=camera_id,
            name="Shelf A",
            zone_type="shelf",
            polygon_norm=(
                NormalizedPoint(0.6, 0.1),
                NormalizedPoint(0.9, 0.1),
                NormalizedPoint(0.9, 0.4),
                NormalizedPoint(0.6, 0.4),
            ),
        ),
    )


def test_render_blurred_preview_blurs_before_drawing_hud() -> None:
    cam_id = uuid4()
    frame = _make_textured_frame()
    person_box = NormalizedBBox(0.15, 0.25, 0.40, 0.70)
    track = Track(
        track_id=1,
        track_session_id=uuid4(),
        bbox_norm=person_box,
        floor_point=NormalizedPoint(0.275, 0.70),
        confidence=0.92,
        state="active",
        age_frames=3,
        hits=3,
    )

    call_log: list[str] = []

    class SpyBlur:
        def __init__(self) -> None:
            self._inner = PersonBlurFilter()

        def blur_persons(self, f: Frame, boxes):
            call_log.append("blur")
            return self._inner.blur_persons(f, boxes)

    zones = _sample_zones(cam_id)
    rendered = render_blurred_preview(
        frame=frame,
        person_boxes=[person_box],
        tracks=[track],
        zones=zones,
        shelf_states={zones[2].zone_id: ShelfState.EMPTY},
        dwell_seconds={1: 4.5},
        fps=6.0,
        status="online",
        store_timezone="Europe/Belgrade",
        privacy_filter=SpyBlur(),
        jpeg_quality=70,
    )

    assert call_log == ["blur"]
    assert rendered.blurred_persons == 1
    assert rendered.clean_jpeg[:2] == b"\xff\xd8"
    assert rendered.hud_jpeg[:2] == b"\xff\xd8"
    assert rendered.hud_jpeg != rendered.clean_jpeg

    raw_roi = frame.image_bgr[70:155, 55:118].astype(np.float32)
    clean_img = cv2.imdecode(np.frombuffer(rendered.clean_jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
    hud_img = cv2.imdecode(np.frombuffer(rendered.hud_jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert clean_img is not None and hud_img is not None

    raw_std = float(raw_roi.std())
    clean_std = float(clean_img[70:155, 55:118].astype(np.float32).std())
    # Interior of the person bbox (away from box border) must be heavily blurred in clean preview
    assert clean_std < raw_std * 0.45

    # HUD preview overlays zones/tracks/telemetry strip so pixels differ from clean preview
    diff = float(np.abs(hud_img.astype(np.float32) - clean_img.astype(np.float32)).mean())
    assert diff > 1.5


def test_draw_operational_hud_colors_shelf_states_and_does_not_mutate_input() -> None:
    cam_id = uuid4()
    zones = _sample_zones(cam_id)
    base = np.full((240, 320, 3), 200, dtype=np.uint8)
    base_copy = base.copy()
    track = Track(
        track_id=7,
        track_session_id=uuid4(),
        bbox_norm=NormalizedBBox(0.15, 0.42, 0.30, 0.72),
        floor_point=NormalizedPoint(0.225, 0.72),
        confidence=0.9,
        state="active",
        age_frames=10,
        hits=10,
    )

    out_full = draw_operational_hud(
        base,
        zones=zones,
        tracks=[track],
        shelf_states={zones[2].zone_id: ShelfState.FULL},
        dwell_seconds={7: 16.2},
        fps=5.8,
        status="online",
        timestamp_utc=datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone.utc),
        store_timezone="Europe/Belgrade",
    )
    out_empty = draw_operational_hud(
        base,
        zones=zones,
        tracks=[track],
        shelf_states={zones[2].zone_id: ShelfState.EMPTY},
        dwell_seconds={7: 16.2},
        fps=5.8,
        status="online",
        timestamp_utc=datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone.utc),
        store_timezone="Europe/Belgrade",
    )
    assert np.array_equal(base, base_copy)
    assert not np.array_equal(out_full, out_empty)


def test_worker_throttles_preview_pushes_and_ignores_preview_http_errors() -> None:
    cam_id = uuid4()
    store_id = uuid4()
    cfg = WorkerCameraConfig(
        camera_id=cam_id,
        store_id=store_id,
        name="Cam 1",
        source_type="file",
        source_ref="fake.mp4",
        credentials_env_key=None,
        target_person_fps=10.0,
        shelf_check_interval_sec=45,
        dwell_stop_sec=3.0,
        dwell_engaged_sec=15.0,
        save_blurred_alert_snapshots=False,
        zones=_sample_zones(cam_id),
        store_timezone="Europe/Belgrade",
    )
    frames = [
        Frame(
            frame_index=i,
            timestamp_utc=datetime(2026, 12, 29, 12, 0, i % 60, tzinfo=timezone.utc),
            pts_ms=i * 100,
            width=320,
            height=240,
            image_bgr=np.full((240, 320, 3), 120 + (i % 10), dtype=np.uint8),
            source_clock_type="video_pts",
        )
        for i in range(6)
    ]
    det = Detection(bbox_norm=NormalizedBBox(0.2, 0.3, 0.35, 0.7), confidence=0.9, class_id=0, class_name="person")
    source = FakeVideoSource(frames)
    detector = FakeDetector([[det]] * 6)
    tracker = _NoopTracker()

    pushes: list[tuple[bytes, bytes]] = []

    class DummyClient:
        def send_heartbeat(self, metrics, status="online"):
            return {"ok": True}

        def push_preview_frame(self, camera_id, hud_jpeg, clean_jpeg, *, fps, active_tracks, status):
            pushes.append((hud_jpeg, clean_jpeg))
            raise httpx.ConnectError("preview endpoint down")

    metrics = run_worker_loop(
        config=cfg,
        source=source,
        detector=detector,
        tracker=tracker,
        client=DummyClient(),  # type: ignore[arg-type]
        heartbeat_every_frames=100,
        preview_fps=2.0,
        enable_preview=True,
    )
    assert metrics.camera_id == cam_id
    # 6 rapid frames inside <0.5s should throttle to 1 preview push (not 6)
    assert len(pushes) == 1
    assert pushes[0][0][:2] == b"\xff\xd8"
    assert pushes[0][1][:2] == b"\xff\xd8"
