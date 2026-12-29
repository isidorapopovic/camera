from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import numpy as np
import pytest

from vision.interfaces import (
    Detector,
    EventBuffer,
    PrivacyFilter,
    ShelfChecker,
    Tracker,
    VideoSource,
)
from vision.models import (
    Frame,
    NormalizedBBox,
    NormalizedPoint,
    ShelfReferenceBundle,
    ShelfState,
    UnknownReason,
    ZoneConfig,
)
from ..fakes import (
    FakeDetector,
    FakePrivacyFilter,
    FakeShelfChecker,
    FakeTracker,
    FakeVideoSource,
    InMemoryEventBuffer,
)


def test_bbox_floor_point_clamps_to_unit_square() -> None:
    bbox = NormalizedBBox(x1=-0.1, y1=0.2, x2=1.2, y2=1.05)
    fp = bbox.floor_point()
    assert fp.x == pytest.approx(0.55)
    assert fp.y == 1.0

    low_bbox = NormalizedBBox(x1=-0.5, y1=-0.4, x2=-0.1, y2=-0.05)
    assert low_bbox.floor_point() == NormalizedPoint(x=0.0, y=0.0)


def test_bbox_area_non_negative() -> None:
    assert NormalizedBBox(x1=0.2, y1=0.3, x2=0.6, y2=0.8).area() == pytest.approx(0.2)
    assert NormalizedBBox(x1=0.8, y1=0.5, x2=0.2, y2=0.1).area() == 0.0


def test_fakes_satisfy_runtime_protocols() -> None:
    frame = Frame(
        frame_index=0,
        timestamp_utc=datetime.now(tz=timezone.utc),
        pts_ms=0,
        width=64,
        height=64,
        image_bgr=np.zeros((64, 64, 3), dtype=np.uint8),
        source_clock_type="video_pts",
    )
    assert isinstance(FakeVideoSource([frame]), VideoSource)
    assert isinstance(FakeDetector(), Detector)
    assert isinstance(FakeTracker(), Tracker)
    assert isinstance(FakeShelfChecker(), ShelfChecker)
    assert isinstance(FakePrivacyFilter(), PrivacyFilter)
    assert isinstance(InMemoryEventBuffer(), EventBuffer)


def test_shelf_state_and_unknown_reason_values() -> None:
    assert [s.value for s in ShelfState] == ["full", "low", "empty", "unknown"]
    assert {r.value for r in UnknownReason} == {
        "occluded_by_person",
        "camera_offline",
        "camera_moved",
        "poor_image",
        "missing_reference",
    }
    zone = ZoneConfig(
        zone_id=uuid4(),
        camera_id=uuid4(),
        name="shelf_a",
        zone_type="shelf",
        polygon_norm=(
            NormalizedPoint(0.1, 0.1),
            NormalizedPoint(0.9, 0.1),
            NormalizedPoint(0.9, 0.9),
            NormalizedPoint(0.1, 0.9),
        ),
    )
    ref = ShelfReferenceBundle(zone_id=zone.zone_id, full_image_bgr=None, empty_image_bgr=None)
    assert ref.full_image_bgr is None
