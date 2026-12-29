from __future__ import annotations

from uuid import uuid4

import pytest

from vision.analytics.dwell_tracker import DwellTracker
from vision.models import NormalizedBBox, NormalizedPoint, Track, ZoneConfig


def _aisle_zone() -> ZoneConfig:
    return ZoneConfig(
        zone_id=uuid4(),
        camera_id=uuid4(),
        name="beverage_aisle",
        zone_type="aisle",
        polygon_norm=(
            NormalizedPoint(0.2, 0.2),
            NormalizedPoint(0.8, 0.2),
            NormalizedPoint(0.8, 0.8),
            NormalizedPoint(0.2, 0.8),
        ),
    )


def _track(track_id: int, sid, cx: float, by: float) -> Track:
    bbox = NormalizedBBox(x1=cx - 0.03, y1=by - 0.12, x2=cx + 0.03, y2=by)
    return Track(
        track_id=track_id,
        track_session_id=sid,
        bbox_norm=bbox,
        floor_point=bbox.floor_point(),
        confidence=0.9,
        state="active",
        age_frames=1,
        hits=1,
    )


def test_dwell_thresholds_stop_and_engaged() -> None:
    zone = _aisle_zone()
    tracker = DwellTracker(dwell_stop_sec=3.0, dwell_engaged_sec=15.0, stitch_window_sec=2.5, stitch_radius_norm=0.06)

    # Short pass (2.0s), stop (5.0s), engaged (16.0s)
    s1, s2, s3 = uuid4(), uuid4(), uuid4()
    emitted = []
    emitted.extend(tracker.update([_track(1, s1, 0.5, 0.5), _track(2, s2, 0.6, 0.6), _track(3, s3, 0.3, 0.5)], [zone], 0))
    emitted.extend(tracker.update([_track(1, s1, 0.5, 0.5), _track(2, s2, 0.6, 0.6), _track(3, s3, 0.3, 0.5)], [zone], 2000))
    # s1 exits after 2.0s
    emitted.extend(tracker.update([_track(2, s2, 0.6, 0.6), _track(3, s3, 0.3, 0.5)], [zone], 5000))
    # s2 exits after 5.0s; s3 stays until 16.0s
    emitted.extend(tracker.update([_track(3, s3, 0.3, 0.5)], [zone], 16000))
    emitted.extend(tracker.flush(16000))

    results = {r.track_session_id: r for r in emitted}
    assert results[s1].is_stop is False and results[s1].is_engaged is False
    assert results[s2].is_stop is True and results[s2].is_engaged is False
    assert results[s3].is_stop is True and results[s3].is_engaged is True


def test_track_id_swap_within_2_5s_and_0_06_radius_stitches_into_one_stop() -> None:
    zone = _aisle_zone()
    tracker = DwellTracker(stitch_window_sec=2.5, stitch_radius_norm=0.06)
    s1, s2 = uuid4(), uuid4()

    tracker.update([_track(1, s1, 0.50, 0.50)], [zone], 0)
    tracker.update([_track(1, s1, 0.50, 0.50)], [zone], 2000)
    # Disappears for 2.0s (<= 2.5s), reappears 0.04 away (<= 0.06)
    tracker.update([], [zone], 2500)
    tracker.update([_track(2, s2, 0.54, 0.50)], [zone], 4000)
    tracker.update([_track(2, s2, 0.54, 0.50)], [zone], 6000)

    results = tracker.flush(6000)
    assert len(results) == 1
    assert results[0].track_session_id == s1
    assert results[0].stitched_segments == 2
    assert results[0].duration_sec == pytest.approx(6.0)
    assert results[0].is_stop is True


def test_swap_outside_2_5s_window_splits_two_stops() -> None:
    zone = _aisle_zone()
    tracker = DwellTracker(stitch_window_sec=2.5, stitch_radius_norm=0.06)
    s1, s2 = uuid4(), uuid4()

    tracker.update([_track(1, s1, 0.50, 0.50)], [zone], 0)
    tracker.update([_track(1, s1, 0.50, 0.50)], [zone], 1000)
    # Gap of 3.0s (> 2.5s)
    emitted = tracker.update([_track(2, s2, 0.51, 0.50)], [zone], 4000)
    emitted.extend(tracker.flush(5000))
    assert len(emitted) == 2


def test_swap_outside_0_06_radius_splits_two_stops() -> None:
    zone = _aisle_zone()
    tracker = DwellTracker(stitch_window_sec=2.5, stitch_radius_norm=0.06)
    s1, s2 = uuid4(), uuid4()

    tracker.update([_track(1, s1, 0.30, 0.50)], [zone], 0)
    tracker.update([_track(1, s1, 0.30, 0.50)], [zone], 1000)
    # Same window, distance 0.12 (> 0.06)
    tracker.update([_track(2, s2, 0.42, 0.50)], [zone], 2000)
    results = tracker.flush(3000)
    assert len(results) == 2


def test_two_tracks_greedy_nearest_stitch() -> None:
    zone = _aisle_zone()
    tracker = DwellTracker(stitch_window_sec=2.5, stitch_radius_norm=0.06)
    sa, sb, sc = uuid4(), uuid4(), uuid4()

    tracker.update([_track(1, sa, 0.30, 0.50), _track(2, sb, 0.35, 0.50)], [zone], 0)
    tracker.update([], [zone], 500)
    # New track appears closer to sb (0.01) than sa (0.04)
    tracker.update([_track(3, sc, 0.34, 0.50)], [zone], 1000)
    results = {r.track_session_id: r for r in tracker.flush(1500)}
    assert results[sb].stitched_segments == 2
    assert results[sa].stitched_segments == 1


def test_eof_flush_emits_pending() -> None:
    zone = _aisle_zone()
    tracker = DwellTracker(stitch_window_sec=2.5, stitch_radius_norm=0.06)
    sid = uuid4()
    tracker.update([_track(1, sid, 0.5, 0.5)], [zone], 0)
    assert tracker.update([], [zone], 1000) == []
    flushed = tracker.flush(1200)
    assert len(flushed) == 1
    assert flushed[0].track_session_id == sid
    assert tracker.flush(1300) == []


def test_max_dwell_anomaly_flagged() -> None:
    zone = _aisle_zone()
    tracker = DwellTracker(max_dwell_sec=1800.0)
    sid = uuid4()
    tracker.update([_track(1, sid, 0.5, 0.5)], [zone], 0)
    tracker.update([_track(1, sid, 0.5, 0.5)], [zone], 1_850_000)
    results = tracker.flush(1_850_000)
    assert len(results) == 1
    assert results[0].is_anomaly is True
    assert results[0].duration_sec == pytest.approx(1850.0)
