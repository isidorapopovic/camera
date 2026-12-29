from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

from vision.eval import score_evaluation


def test_scoring_formulas_match_brief_targets() -> None:
    gt = {
        "clip_id": "unit_clip",
        "entrances": [{"t_sec": 1.0, "zone_name": "main", "direction": "inward"} for _ in range(10)],
        "dwells": [
            {"zone_name": "aisle_a", "start_sec": 2.0, "end_sec": 6.0, "label": "stop"},
            {"zone_name": "aisle_a", "start_sec": 10.0, "end_sec": 30.0, "label": "engaged"},
        ],
        "shelf_events": [
            {"zone_name": "shelf_1", "becomes_empty_sec": 100.0, "restocked_sec": 400.0, "occluded_windows": []},
            {"zone_name": "shelf_1", "becomes_empty_sec": 500.0, "restocked_sec": 800.0, "occluded_windows": []},
        ],
    }
    pred_visits = [{"t_sec": float(i), "zone_name": "main", "direction": "inward"} for i in range(9)]
    pred_dwells = [
        {"zone_name": "aisle_a", "duration_sec": 5.0, "is_stop": True, "is_engaged": False},
        {"zone_name": "aisle_a", "duration_sec": 19.0, "is_stop": True, "is_engaged": True},
    ]
    pred_alerts = [
        {"zone_name": "shelf_1", "alert_type": "shelf_empty", "opened_sec": 190.0},
        {"zone_name": "shelf_1", "alert_type": "shelf_empty", "opened_sec": 620.0},
        {"zone_name": "shelf_1", "alert_type": "shelf_empty", "opened_sec": 950.0},  # FP
    ]

    scores = score_evaluation(gt, pred_visits, pred_dwells, pred_alerts)
    assert scores["visitor_count_error_pct"] == pytest.approx(10.0)
    assert scores["empty_shelf_recall_pct"] == pytest.approx(100.0)
    assert scores["alert_precision_pct"] == pytest.approx(200.0 / 3.0, abs=0.01)
    assert scores["alert_latency_median_sec"] == pytest.approx(105.0)
    assert scores["alert_latency_max_sec"] == pytest.approx(120.0)


def test_scoring_zero_gt_guard() -> None:
    scores = score_evaluation({"entrances": [], "dwells": [], "shelf_events": []}, [], [], [])
    assert scores["visitor_count_error_pct"] == 0.0
    assert scores["empty_shelf_recall_pct"] == 0.0
    assert scores["alert_precision_pct"] == 0.0


def test_cli_fake_detector_smoke_run_writes_valid_json_report(tmp_path: Path) -> None:
    clip = tmp_path / "smoke.mp4"
    writer = cv2.VideoWriter(str(clip), cv2.VideoWriter_fourcc(*"mp4v"), 30.0, (160, 120))
    for _ in range(30):
        writer.write(np.full((120, 160, 3), 120, dtype=np.uint8))
    writer.release()

    zones = tmp_path / "zones.json"
    zones.write_text(json.dumps({"camera_id": "00000000-0000-4000-8000-000000000001", "zones": []}), encoding="utf-8")
    gt = tmp_path / "gt.json"
    gt.write_text(
        json.dumps(
            {
                "clip_id": "smoke",
                "clip_start_utc": "2026-12-29T08:00:00Z",
                "entrances": [],
                "dwells": [],
                "shelf_events": [],
            }
        ),
        encoding="utf-8",
    )
    out = tmp_path / "report.json"

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "vision.eval",
            "--clip",
            str(clip),
            "--zones",
            str(zones),
            "--ground-truth",
            str(gt),
            "--detector",
            "fake",
            "--out",
            str(out),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["detector_license_id"] == "MIT-test-fake"
    assert report["frames_dropped"] == 0
    assert "processing_fps" in report
    assert "peak_memory_rss_mb" in report
