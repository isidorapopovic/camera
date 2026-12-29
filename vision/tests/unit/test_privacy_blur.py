from __future__ import annotations

from datetime import datetime, timezone

import numpy as np

from vision.models import Frame, NormalizedBBox
from vision.privacy.blur import PersonBlurFilter


def _make_frame(image: np.ndarray) -> Frame:
    return Frame(
        frame_index=0,
        timestamp_utc=datetime.now(tz=timezone.utc),
        pts_ms=0,
        width=image.shape[1],
        height=image.shape[0],
        image_bgr=image,
        source_clock_type="video_pts",
    )


def test_blur_modifies_person_region_and_leaves_original_immutable() -> None:
    rng = np.random.default_rng(7)
    img = rng.integers(0, 255, size=(200, 200, 3), dtype=np.uint8)
    original_copy = img.copy()

    flt = PersonBlurFilter(margin_norm=0.02)
    box = NormalizedBBox(x1=0.25, y1=0.25, x2=0.75, y2=0.75)
    blurred = flt.blur_persons(_make_frame(img), [box])

    # Original image untouched
    assert np.array_equal(img, original_copy)
    # Person region significantly smoothed (variance drops sharply)
    roi_orig = img[50:150, 50:150].astype(np.float32)
    roi_blur = blurred[50:150, 50:150].astype(np.float32)
    assert not np.array_equal(roi_orig, roi_blur)
    assert roi_blur.std() < roi_orig.std() * 0.5
    # Far outside margin stays exact
    assert np.array_equal(blurred[0:20, 0:20], img[0:20, 0:20])


def test_blur_handles_border_clamped_boxes_and_empty_list() -> None:
    rng = np.random.default_rng(11)
    img = rng.integers(0, 255, size=(100, 100, 3), dtype=np.uint8)
    flt = PersonBlurFilter(margin_norm=0.05)

    same = flt.blur_persons(_make_frame(img), [])
    assert np.array_equal(same, img)
    assert same is not img

    clamped_box = NormalizedBBox(x1=-0.2, y1=-0.1, x2=0.3, y2=0.4)
    blurred = flt.blur_persons(_make_frame(img), [clamped_box])
    assert blurred.shape == img.shape
    assert not np.array_equal(blurred[0:30, 0:25], img[0:30, 0:25])
