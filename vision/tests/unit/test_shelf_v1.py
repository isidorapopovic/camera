from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import cv2
import numpy as np

from vision.models import (
    Frame,
    NormalizedBBox,
    NormalizedPoint,
    ShelfReferenceBundle,
    ShelfState,
    UnknownReason,
    ZoneConfig,
)
from vision.shelf.reference_v1 import ReferenceCompareV1


def _shelf_zone() -> ZoneConfig:
    return ZoneConfig(
        zone_id=uuid4(),
        camera_id=uuid4(),
        name="soda_shelf",
        zone_type="shelf",
        polygon_norm=(
            NormalizedPoint(0.25, 0.30),
            NormalizedPoint(0.75, 0.30),
            NormalizedPoint(0.75, 0.70),
            NormalizedPoint(0.25, 0.70),
        ),
    )


def _textured_background(h: int = 360, w: int = 480) -> np.ndarray:
    """High-contrast static geometric background so ORB finds many inliers outside shelf ROI."""
    img = np.full((h, w, 3), 120, dtype=np.uint8)
    rng = np.random.default_rng(42)
    for _ in range(180):
        x, y = int(rng.integers(10, w - 20)), int(rng.integers(10, h - 20))
        color = tuple(int(c) for c in rng.integers(30, 220, size=3))
        if rng.random() < 0.5:
            cv2.rectangle(img, (x, y), (x + 12, y + 12), color, -1)
        else:
            cv2.circle(img, (x, y), 6, color, -1)
    return img


def _make_shelf_scene(fill_fraction: float, base_bg: np.ndarray) -> np.ndarray:
    """Draw a synthetic shelf in [0.25..0.75, 0.30..0.70] filled with bright product blocks."""
    img = base_bg.copy()
    h, w = img.shape[:2]
    x1, y1, x2, y2 = int(0.25 * w), int(0.30 * h), int(0.75 * w), int(0.70 * h)
    # Empty dark back panel
    cv2.rectangle(img, (x1, y1), (x2, y2), (35, 35, 40), -1)
    # Product slots (8 columns x 2 rows = 16 items)
    total_cols, total_rows = 8, 2
    n_filled = int(round(fill_fraction * total_cols * total_rows))
    cell_w = (x2 - x1) // total_cols
    cell_h = (y2 - y1) // total_rows
    idx = 0
    for r in range(total_rows):
        for c in range(total_cols):
            if idx < n_filled:
                px1 = x1 + c * cell_w + 3
                py1 = y1 + r * cell_h + 6
                px2 = px1 + cell_w - 6
                py2 = py1 + cell_h - 10
                cv2.rectangle(img, (px1, py1), (px2, py2), (40, 180, 230), -1)
                cv2.rectangle(img, (px1, py1), (px2, py2), (240, 240, 240), 2)
            idx += 1
    return img


def _frame(img: np.ndarray) -> Frame:
    return Frame(
        frame_index=0,
        timestamp_utc=datetime.now(tz=timezone.utc),
        pts_ms=0,
        width=img.shape[1],
        height=img.shape[0],
        image_bgr=img,
        source_clock_type="video_pts",
    )


def test_shelf_missing_reference_returns_unknown() -> None:
    zone = _shelf_zone()
    bg = _textured_background()
    checker = ReferenceCompareV1()
    res = checker.evaluate(
        _frame(_make_shelf_scene(1.0, bg)),
        zone,
        ShelfReferenceBundle(zone_id=zone.zone_id, full_image_bgr=None, empty_image_bgr=None),
        [],
    )
    assert res.state == ShelfState.UNKNOWN
    assert res.unknown_reason == UnknownReason.MISSING_REFERENCE
    assert res.confidence_score is None


def test_shelf_dark_and_overexposed_frame_returns_unknown() -> None:
    zone = _shelf_zone()
    bg = _textured_background()
    ref = ShelfReferenceBundle(
        zone_id=zone.zone_id,
        full_image_bgr=_make_shelf_scene(1.0, bg),
        empty_image_bgr=_make_shelf_scene(0.0, bg),
    )
    checker = ReferenceCompareV1()
    for val in (5, 250):
        res = checker.evaluate(_frame(np.full_like(bg, val)), zone, ref, [])
        assert res.state == ShelfState.UNKNOWN
        assert res.unknown_reason == UnknownReason.POOR_IMAGE


def test_shelf_blurred_frame_returns_unknown() -> None:
    zone = _shelf_zone()
    bg = _textured_background()
    full_img = _make_shelf_scene(1.0, bg)
    ref = ShelfReferenceBundle(
        zone_id=zone.zone_id,
        full_image_bgr=full_img,
        empty_image_bgr=_make_shelf_scene(0.0, bg),
    )
    blurred = cv2.GaussianBlur(full_img, (51, 51), 25)
    res = ReferenceCompareV1().evaluate(_frame(blurred), zone, ref, [])
    assert res.state == ShelfState.UNKNOWN
    assert res.unknown_reason == UnknownReason.POOR_IMAGE


def test_shelf_person_overlap_above_5pct_returns_occluded() -> None:
    zone = _shelf_zone()
    bg = _textured_background()
    full_img = _make_shelf_scene(1.0, bg)
    ref = ShelfReferenceBundle(
        zone_id=zone.zone_id,
        full_image_bgr=full_img,
        empty_image_bgr=_make_shelf_scene(0.0, bg),
    )
    person_box = NormalizedBBox(x1=0.35, y1=0.35, x2=0.55, y2=0.65)
    res = ReferenceCompareV1().evaluate(_frame(full_img), zone, ref, [person_box])
    assert res.state == ShelfState.UNKNOWN
    assert res.unknown_reason == UnknownReason.OCCLUDED_BY_PERSON


def test_shelf_shifted_background_returns_camera_moved() -> None:
    zone = _shelf_zone()
    bg = _textured_background()
    full_img = _make_shelf_scene(1.0, bg)
    ref = ShelfReferenceBundle(
        zone_id=zone.zone_id,
        full_image_bgr=full_img,
        empty_image_bgr=_make_shelf_scene(0.0, bg),
    )
    # Translate entire scene by 60px horizontally (~12.5% > 5% shift)
    M = np.float32([[1, 0, 60], [0, 1, 0]])
    shifted = cv2.warpAffine(full_img, M, (full_img.shape[1], full_img.shape[0]), borderValue=(120, 120, 120))
    res = ReferenceCompareV1().evaluate(_frame(shifted), zone, ref, [])
    assert res.state == ShelfState.UNKNOWN
    assert res.unknown_reason == UnknownReason.CAMERA_MOVED


def test_shelf_distinguishes_full_low_and_empty_synthetic_refs() -> None:
    zone = _shelf_zone()
    bg = _textured_background()
    ref = ShelfReferenceBundle(
        zone_id=zone.zone_id,
        full_image_bgr=_make_shelf_scene(1.0, bg),
        empty_image_bgr=_make_shelf_scene(0.0, bg),
    )
    checker = ReferenceCompareV1()
    res_full = checker.evaluate(_frame(_make_shelf_scene(1.0, bg)), zone, ref, [])
    res_low = checker.evaluate(_frame(_make_shelf_scene(0.5, bg)), zone, ref, [])
    res_empty = checker.evaluate(_frame(_make_shelf_scene(0.0, bg)), zone, ref, [])

    assert res_full.state == ShelfState.FULL
    assert res_low.state == ShelfState.LOW
    assert res_empty.state == ShelfState.EMPTY
    assert res_full.method_version == "ref_cmp_v1"
