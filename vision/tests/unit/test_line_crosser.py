from __future__ import annotations

from uuid import uuid4

from vision.analytics.line_crosser import LineCrosser
from vision.models import NormalizedBBox, NormalizedPoint, Track, ZoneConfig


def _entrance_zone(inward_vector: tuple[float, float] = (0.0, 1.0)) -> ZoneConfig:
    return ZoneConfig(
        zone_id=uuid4(),
        camera_id=uuid4(),
        name="main_entrance",
        zone_type="entrance_line",
        polygon_norm=(NormalizedPoint(0.2, 0.5), NormalizedPoint(0.8, 0.5)),
        inward_vector=inward_vector,
    )


def _track(track_id: int, session_id, cx: float, by: float) -> Track:
    bbox = NormalizedBBox(x1=cx - 0.03, y1=by - 0.15, x2=cx + 0.03, y2=by)
    return Track(
        track_id=track_id,
        track_session_id=session_id,
        bbox_norm=bbox,
        floor_point=bbox.floor_point(),
        confidence=0.9,
        state="active",
        age_frames=1,
        hits=1,
    )


def test_inward_and_outward_crossing() -> None:
    zone = _entrance_zone(inward_vector=(0.0, 1.0))
    crosser = LineCrosser(min_cross_distance_norm=0.02, entrance_debounce_sec=3.0)
    sid_in = uuid4()
    sid_out = uuid4()

    assert crosser.process_tracks([_track(1, sid_in, 0.5, 0.45), _track(2, sid_out, 0.6, 0.55)], [zone], 0) == []
    events = crosser.process_tracks([_track(1, sid_in, 0.5, 0.55), _track(2, sid_out, 0.6, 0.45)], [zone], 200)
    by_sid = {e.track_session_id: e.direction for e in events}
    assert by_sid == {sid_in: "inward", sid_out: "outward"}


def test_parallel_slide_ignored() -> None:
    zone = _entrance_zone(inward_vector=(0.0, 1.0))
    crosser = LineCrosser(min_cross_distance_norm=0.02, entrance_debounce_sec=3.0)
    sid = uuid4()
    assert crosser.process_tracks([_track(1, sid, 0.3, 0.5)], [zone], 0) == []
    assert crosser.process_tracks([_track(1, sid, 0.7, 0.5)], [zone], 200) == []


def test_oscillation_debounced_within_3s() -> None:
    zone = _entrance_zone(inward_vector=(0.0, 1.0))
    crosser = LineCrosser(min_cross_distance_norm=0.02, entrance_debounce_sec=3.0)
    sid = uuid4()

    crosser.process_tracks([_track(1, sid, 0.5, 0.42)], [zone], 0)
    ev1 = crosser.process_tracks([_track(1, sid, 0.5, 0.58)], [zone], 500)
    assert len(ev1) == 1 and ev1[0].direction == "inward"

    # Oscillate back and forth inside 3s debounce window
    assert crosser.process_tracks([_track(1, sid, 0.5, 0.42)], [zone], 1000) == []
    assert crosser.process_tracks([_track(1, sid, 0.5, 0.58)], [zone], 2000) == []

    # After 3.0s debounce expires (ev1 was at 500ms), crossing at 3600ms counts outward
    ev_out = crosser.process_tracks([_track(1, sid, 0.5, 0.42)], [zone], 3600)
    assert len(ev_out) == 1 and ev_out[0].direction == "outward"
    # Immediate bounce back inward inside new 3s debounce window is ignored
    assert crosser.process_tracks([_track(1, sid, 0.5, 0.58)], [zone], 4100) == []


def test_sub_threshold_displacement_ignored() -> None:
    zone = _entrance_zone(inward_vector=(0.0, 1.0))
    crosser = LineCrosser(min_cross_distance_norm=0.02, entrance_debounce_sec=3.0)
    sid = uuid4()

    crosser.process_tracks([_track(1, sid, 0.5, 0.495)], [zone], 0)
    assert crosser.process_tracks([_track(1, sid, 0.5, 0.505)], [zone], 200) == []


def test_multiple_tracks_cross_independently() -> None:
    zone = _entrance_zone(inward_vector=(0.0, 1.0))
    crosser = LineCrosser()
    s1, s2 = uuid4(), uuid4()
    crosser.process_tracks([_track(1, s1, 0.3, 0.4), _track(2, s2, 0.7, 0.4)], [zone], 0)
    events = crosser.process_tracks([_track(1, s1, 0.3, 0.6), _track(2, s2, 0.7, 0.6)], [zone], 300)
    assert len(events) == 2
    assert {e.track_session_id for e in events} == {s1, s2}
