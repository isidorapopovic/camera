from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np

from vision.analytics.hysteresis import AlertHysteresis
from vision.models import Frame, NormalizedPoint, ShelfReferenceBundle, ShelfState, ZoneConfig
from vision.sandbox_replay import (
    DEFAULT_SANDBOX_ZONES,
    create_simulated_stockout_clip,
    generate_demo_store_clip,
    load_zones_config,
)
from vision.shelf.reference_v1 import ReferenceCompareV1


def test_generate_demo_clip_and_simulated_stockout_triggers_full_to_empty_alert(tmp_path: Path) -> None:
    src = tmp_path / "demo_store.mp4"
    out = tmp_path / "demo_store_simulated_stockout.mp4"
    generate_demo_store_clip(src, duration_sec=4.0, fps=5.0, width=640, height=360)
    assert src.is_file()

    shelf_spec = next(z for z in DEFAULT_SANDBOX_ZONES if z["zone_type"] == "shelf")
    poly = shelf_spec["polygon_norm"]
    out_path, full_ref, empty_ref = create_simulated_stockout_clip(
        src,
        out,
        poly,
        min_duration_sec=6.0,
        stockout_start_sec=2.0,
    )
    assert out_path == out and out.is_file()

    zone = ZoneConfig(
        zone_id=uuid4(),
        camera_id=uuid4(),
        name="Shelf A",
        zone_type="shelf",
        polygon_norm=tuple(NormalizedPoint(x, y) for x, y in poly),
    )
    refs = ShelfReferenceBundle(
        zone_id=zone.zone_id,
        full_image_bgr=full_ref,
        empty_image_bgr=empty_ref,
    )
    checker = ReferenceCompareV1()
    hyst = AlertHysteresis(n_open=3, m_close=2)
    t0 = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)

    cap = cv2.VideoCapture(str(out))
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 5.0)
        states_early: list[ShelfState] = []
        states_late: list[ShelfState] = []
        actions: list[tuple[str, str | None]] = []

        # Sample early stocked frame (t=0.4s)
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(round(0.4 * fps)))
        ok, img = cap.read()
        assert ok and img is not None
        res_early = checker.evaluate(
            Frame(0, t0, 400, img.shape[1], img.shape[0], img, "video_pts"),
            zone,
            refs,
            [],
        )
        states_early.append(res_early.state)
        hyst.update(res_early)

        # Sample 3 late stockout frames (t=3.0s, 4.0s, 5.0s)
        for idx, sec in enumerate((3.0, 4.0, 5.0), start=1):
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(round(sec * fps)))
            ok, img = cap.read()
            assert ok and img is not None
            res = checker.evaluate(
                Frame(idx, t0 + timedelta(seconds=sec), int(sec * 1000), img.shape[1], img.shape[0], img, "video_pts"),
                zone,
                refs,
                [],
            )
            states_late.append(res.state)
            tr = hyst.update(res)
            actions.append((tr.action, tr.alert_type))
    finally:
        cap.release()

    assert states_early == [ShelfState.FULL]
    assert states_late == [ShelfState.EMPTY, ShelfState.EMPTY, ShelfState.EMPTY]
    assert ("open", "shelf_empty") in actions


def test_simulated_stockout_extends_short_clip_to_min_duration(tmp_path: Path) -> None:
    src = tmp_path / "short.mp4"
    out = tmp_path / "short_simulated_stockout.mp4"
    generate_demo_store_clip(src, duration_sec=5.0, fps=5.0, width=640, height=360)

    shelf_spec = next(z for z in DEFAULT_SANDBOX_ZONES if z["zone_type"] == "shelf")
    poly = shelf_spec["polygon_norm"]
    create_simulated_stockout_clip(src, out, poly, min_duration_sec=45.0, stockout_start_sec=15.0)

    cap = cv2.VideoCapture(str(out))
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 5.0)
        count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration = count / fps
        assert duration >= 45.0

        cap.set(cv2.CAP_PROP_POS_FRAMES, 2)
        ok1, early = cap.read()
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(round(20.0 * fps)))
        ok2, late = cap.read()
        assert ok1 and ok2 and early is not None and late is not None

        h, w = early.shape[:2]
        # Background outside shelf (left side) stays nearly identical (MP4 compression tolerance)
        bg_diff = float(np.abs(early[:, : int(w * 0.4)].astype(np.float32) - late[:, : int(w * 0.4)].astype(np.float32)).mean())
        # Shelf interior (upper-right) changes substantially
        shelf_diff = float(
            np.abs(
                early[int(h * 0.14) : int(h * 0.42), int(w * 0.70) : int(w * 0.92)].astype(np.float32)
                - late[int(h * 0.14) : int(h * 0.42), int(w * 0.70) : int(w * 0.92)].astype(np.float32)
            ).mean()
        )
        assert bg_diff < 5.0
        assert shelf_diff > 20.0
    finally:
        cap.release()


def test_load_zones_config_accepts_list_and_wrapped_dict(tmp_path: Path) -> None:
    list_path = tmp_path / "zones_list.json"
    list_path.write_text(json.dumps(DEFAULT_SANDBOX_ZONES), encoding="utf-8")
    loaded_list = load_zones_config(list_path)
    assert len(loaded_list) == 3
    assert any(z["zone_type"] == "shelf" for z in loaded_list)

    wrapped_path = tmp_path / "zones_wrapped.json"
    wrapped_path.write_text(json.dumps({"zones": DEFAULT_SANDBOX_ZONES}), encoding="utf-8")
    loaded_wrapped = load_zones_config(wrapped_path)
    assert loaded_wrapped == loaded_list


def test_load_zones_config_requires_shelf_zone(tmp_path: Path) -> None:
    bad_path = tmp_path / "zones_bad.json"
    bad_path.write_text(
        json.dumps([z for z in DEFAULT_SANDBOX_ZONES if z["zone_type"] != "shelf"]),
        encoding="utf-8",
    )
    try:
        load_zones_config(bad_path)
    except ValueError as exc:
        assert "shelf" in str(exc).lower()
    else:
        raise AssertionError("Expected ValueError when shelf zone is missing")
