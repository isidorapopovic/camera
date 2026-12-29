from __future__ import annotations

from vision.models import Detection, NormalizedBBox
from vision.trackers.bytetrack import ByteTrackAdapter


def _det(cx: float, by: float, conf: float = 0.85) -> Detection:
    return Detection(
        bbox_norm=NormalizedBBox(x1=cx - 0.04, y1=by - 0.16, x2=cx + 0.04, y2=by),
        confidence=conf,
        class_id=0,
        class_name="person",
    )


def test_bytetrack_maintains_id_and_recovers_low_conf_detection() -> None:
    tracker = ByteTrackAdapter(high_thresh=0.5, low_thresh=0.1, match_thresh=0.3, max_lost_frames=10)

    # Establish track moving right slowly
    t0 = tracker.update([_det(0.20, 0.70, conf=0.9)], frame_ts_ms=0, frame_index=0)
    t1 = tracker.update([_det(0.21, 0.70, conf=0.9)], frame_ts_ms=167, frame_index=1)
    assert len(t0) == 1 and len(t1) == 1
    assert t1[0].track_id == t0[0].track_id
    assert t1[0].track_session_id == t0[0].track_session_id

    # Low-confidence second-stage recovery
    t2 = tracker.update([_det(0.22, 0.70, conf=0.25)], frame_ts_ms=334, frame_index=2)
    assert len(t2) == 1
    assert t2[0].track_id == t0[0].track_id
    assert t2[0].track_session_id == t0[0].track_session_id

    # 2-frame dropout then reappearance
    tracker.update([], frame_ts_ms=500, frame_index=3)
    tracker.update([], frame_ts_ms=667, frame_index=4)
    t5 = tracker.update([_det(0.24, 0.70, conf=0.88)], frame_ts_ms=834, frame_index=5)
    assert len(t5) == 1
    assert t5[0].track_id == t0[0].track_id


def test_bytetrack_reset_clears_tracks_and_issues_fresh_session_uuid() -> None:
    tracker = ByteTrackAdapter()
    first = tracker.update([_det(0.5, 0.6, conf=0.9)], frame_ts_ms=0, frame_index=0)
    assert len(first) == 1
    old_sid = first[0].track_session_id

    tracker.reset()
    second = tracker.update([_det(0.5, 0.6, conf=0.9)], frame_ts_ms=0, frame_index=0)
    assert len(second) == 1
    assert second[0].track_session_id != old_sid
