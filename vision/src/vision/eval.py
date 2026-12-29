from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

import cv2
import numpy as np
import psutil

from vision.analytics.dwell_tracker import DwellTracker
from vision.analytics.hysteresis import AlertHysteresis
from vision.analytics.line_crosser import LineCrosser
from vision.detectors.yolox_onnx import YoloxOnnxDetector
from vision.models import (
    Detection,
    Frame,
    NormalizedPoint,
    ShelfReferenceBundle,
    ZoneConfig,
)
from vision.shelf.reference_v1 import ReferenceCompareV1
from vision.sources.file_source import FileVideoSource
from vision.trackers.bytetrack import ByteTrackAdapter


class _NullFakeDetector:
    """Zero-weight deterministic detector for CLI smoke tests."""

    @property
    def name(self) -> str:
        return "fake_detector"

    @property
    def license_id(self) -> str:
        return "MIT-test-fake"

    @property
    def execution_provider(self) -> str:
        return "CPUExecutionProvider"

    def warmup(self) -> None:
        return None

    def detect(self, frame: Frame) -> list[Detection]:
        return []

    def close(self) -> None:
        return None


def _parse_iso_utc(value: str) -> datetime:
    normalized = value.replace("Z", "+00:00")
    dt = datetime.fromisoformat(normalized)
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _load_zones(path: Path) -> tuple[UUID, list[ZoneConfig]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    camera_id = UUID(raw["camera_id"])
    zones: list[ZoneConfig] = []
    for item in raw.get("zones", []):
        pts = tuple(NormalizedPoint(float(x), float(y)) for x, y in item["polygon_norm"])
        iv = item.get("inward_vector")
        inward = (float(iv[0]), float(iv[1])) if iv is not None else None
        zones.append(
            ZoneConfig(
                zone_id=UUID(item["zone_id"]),
                camera_id=camera_id,
                name=item["name"],
                zone_type=item["zone_type"],
                polygon_norm=pts,
                inward_vector=inward,
            )
        )
    return camera_id, zones


def _load_references(path: Path | None, zones: list[ZoneConfig]) -> dict[UUID, ShelfReferenceBundle]:
    bundles: dict[UUID, ShelfReferenceBundle] = {}
    by_name = {z.name: z.zone_id for z in zones}
    if path is None or not path.exists():
        for z in zones:
            if z.zone_type == "shelf":
                bundles[z.zone_id] = ShelfReferenceBundle(zone_id=z.zone_id, full_image_bgr=None, empty_image_bgr=None)
        return bundles

    raw = json.loads(path.read_text(encoding="utf-8"))
    for name, entry in raw.items():
        zid = by_name.get(name)
        if zid is None:
            continue
        full_p = entry.get("full_path")
        empty_p = entry.get("empty_path")
        full_img = cv2.imread(str(full_p)) if (full_p and Path(full_p).is_file()) else None
        empty_img = cv2.imread(str(empty_p)) if (empty_p and Path(empty_p).is_file()) else None
        bundles[zid] = ShelfReferenceBundle(zone_id=zid, full_image_bgr=full_img, empty_image_bgr=empty_img)
    return bundles


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    k = (len(ordered) - 1) * (pct / 100.0)
    f = int(k)
    c = min(f + 1, len(ordered) - 1)
    if f == c:
        return float(ordered[f])
    return float(ordered[f] + (ordered[c] - ordered[f]) * (k - f))


def score_evaluation(
    gt: dict[str, Any],
    pred_visits: list[dict[str, Any]],
    pred_dwells: list[dict[str, Any]],
    pred_alerts: list[dict[str, Any]],
    precision_tolerance_sec: float = 15.0,
) -> dict[str, Any]:
    gt_inward = sum(1 for e in gt.get("entrances", []) if e.get("direction", "inward") == "inward")
    pred_inward = sum(1 for e in pred_visits if e.get("direction", "inward") == "inward")
    if gt_inward == 0 and pred_inward == 0:
        visitor_err_pct = 0.0
    else:
        visitor_err_pct = abs(pred_inward - gt_inward) / max(gt_inward, 1) * 100.0

    gt_shelf_events = gt.get("shelf_events", [])
    pred_empty_alerts = [a for a in pred_alerts if a.get("alert_type") == "shelf_empty"]

    detected_gt = 0
    latencies: list[float] = []
    for ev in gt_shelf_events:
        zname = ev["zone_name"]
        start = float(ev["becomes_empty_sec"])
        end = float(ev["restocked_sec"])
        matched = [
            a for a in pred_empty_alerts if a.get("zone_name") == zname and start <= float(a["opened_sec"]) <= end
        ]
        if matched:
            detected_gt += 1
            first_alert = min(float(a["opened_sec"]) for a in matched)
            latencies.append(max(0.0, first_alert - start))

    recall_pct = (detected_gt / max(len(gt_shelf_events), 1)) * 100.0 if gt_shelf_events else 0.0

    tp_alerts = 0
    for alert in pred_empty_alerts:
        zname = alert.get("zone_name")
        opened = float(alert["opened_sec"])
        is_tp = any(
            ev["zone_name"] == zname
            and (float(ev["becomes_empty_sec"]) - precision_tolerance_sec)
            <= opened
            <= (float(ev["restocked_sec"]) + precision_tolerance_sec)
            for ev in gt_shelf_events
        )
        if is_tp:
            tp_alerts += 1
    precision_pct = (tp_alerts / max(len(pred_empty_alerts), 1)) * 100.0 if pred_empty_alerts else 0.0

    gt_stops = sum(1 for d in gt.get("dwells", []) if d.get("label") in ("stop", "engaged"))
    gt_engaged = sum(1 for d in gt.get("dwells", []) if d.get("label") == "engaged")
    pred_stops = sum(1 for d in pred_dwells if d.get("is_stop"))
    pred_engaged = sum(1 for d in pred_dwells if d.get("is_engaged"))

    return {
        "gt_inward_visitors": gt_inward,
        "pred_inward_visitors": pred_inward,
        "visitor_count_error_pct": round(visitor_err_pct, 2),
        "gt_empty_shelf_events": len(gt_shelf_events),
        "detected_empty_shelf_events": detected_gt,
        "empty_shelf_recall_pct": round(recall_pct, 2),
        "pred_empty_alerts": len(pred_empty_alerts),
        "tp_empty_alerts": tp_alerts,
        "alert_precision_pct": round(precision_pct, 2),
        "alert_latency_median_sec": round(statistics.median(latencies), 2) if latencies else None,
        "alert_latency_max_sec": round(max(latencies), 2) if latencies else None,
        "dwell_diagnostics": {
            "gt_stops": gt_stops,
            "pred_stops": pred_stops,
            "gt_engaged": gt_engaged,
            "pred_engaged": pred_engaged,
        },
    }


def _generate_synthetic_bench_clip(path: Path, fps: float = 30.0, duration_sec: float = 10.0) -> None:
    """Create a temporary synthetic 640x360 retail-like scene (no real people/PII)."""
    w, h = 640, 360
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(path), fourcc, fps, (w, h))
    if not writer.isOpened():
        raise RuntimeError("Failed to create synthetic benchmark MP4")
    total = int(round(fps * duration_sec))
    rng = np.random.default_rng(123)
    bg = np.full((h, w, 3), 135, dtype=np.uint8)
    for _ in range(120):
        x, y = int(rng.integers(0, w - 20)), int(rng.integers(0, h - 20))
        color = tuple(int(c) for c in rng.integers(50, 210, size=3))
        cv2.rectangle(bg, (x, y), (x + 14, y + 14), color, -1)
    # Draw moving geometric silhouette blocks across floor (purely synthetic)
    for i in range(total):
        frame = bg.copy()
        cx = int(80 + (i / max(total - 1, 1)) * 480)
        cv2.rectangle(frame, (cx - 22, 120), (cx + 22, 300), (60, 80, 140), -1)
        writer.write(frame)
    writer.release()


def run_evaluation(
    clip_path: Path,
    zones: list[ZoneConfig],
    references: dict[UUID, ShelfReferenceBundle],
    gt: dict[str, Any],
    detector_kind: str,
    model_path: Path | None,
    person_fps: float,
    shelf_interval_sec: float,
    is_synthetic_run: bool,
    intra_op_threads: int | None = None,
) -> dict[str, Any]:
    clip_start = _parse_iso_utc(gt.get("clip_start_utc", "2026-12-29T08:00:00Z"))
    source = FileVideoSource(clip_path, clip_start_utc=clip_start, target_person_fps=person_fps)

    if detector_kind == "fake":
        detector: Any = _NullFakeDetector()
    elif detector_kind in ("yolox_s_onnx", "yolox_tiny_onnx"):
        if model_path is None:
            raise ValueError(f"--model-path is required when --detector {detector_kind}")
        detector = YoloxOnnxDetector(
            model_path=model_path,
            input_size=None,
            intra_op_num_threads=intra_op_threads,
            inter_op_num_threads=1,
            model_name=detector_kind,
        )
    else:
        raise ValueError(f"Unsupported detector: {detector_kind}")

    proc = psutil.Process(os.getpid())
    load_t0 = time.perf_counter()
    detector.warmup()
    model_load_ms = (time.perf_counter() - load_t0) * 1000.0

    tracker = ByteTrackAdapter()
    line_crosser = LineCrosser()
    dwell_tracker = DwellTracker()
    shelf_checker = ReferenceCompareV1()
    hysteresis_map = {z.zone_id: AlertHysteresis() for z in zones if z.zone_type == "shelf"}

    pred_visits: list[dict[str, Any]] = []
    pred_dwells: list[dict[str, Any]] = []
    pred_alerts: list[dict[str, Any]] = []
    inference_times_ms: list[float] = []
    peak_rss_mb = proc.memory_info().rss / (1024 * 1024)
    last_shelf_pts_ms: int | None = None
    shelf_interval_ms = int(round(shelf_interval_sec * 1000.0))
    frames_processed = 0

    wall_t0 = time.perf_counter()
    source.open()
    try:
        while (frame := source.read()) is not None:
            inf_t0 = time.perf_counter()
            dets = detector.detect(frame)
            inference_times_ms.append((time.perf_counter() - inf_t0) * 1000.0)
            frames_processed += 1

            tracks = tracker.update(dets, frame.pts_ms, frame.frame_index)
            for ev in line_crosser.process_tracks(tracks, zones, frame.pts_ms):
                pred_visits.append(
                    {"t_sec": ev.frame_ts_ms / 1000.0, "zone_name": ev.zone_name, "direction": ev.direction}
                )
            for dw in dwell_tracker.update(tracks, zones, frame.pts_ms):
                pred_dwells.append(
                    {
                        "zone_name": dw.zone_name,
                        "duration_sec": dw.duration_sec,
                        "is_stop": dw.is_stop,
                        "is_engaged": dw.is_engaged,
                        "stitched_segments": dw.stitched_segments,
                    }
                )

            if last_shelf_pts_ms is None or (frame.pts_ms - last_shelf_pts_ms) >= shelf_interval_ms:
                last_shelf_pts_ms = frame.pts_ms
                person_boxes = [d.bbox_norm for d in dets]
                for z in zones:
                    if z.zone_type != "shelf":
                        continue
                    ref = references.get(
                        z.zone_id, ShelfReferenceBundle(zone_id=z.zone_id, full_image_bgr=None, empty_image_bgr=None)
                    )
                    res = shelf_checker.evaluate(frame, z, ref, person_boxes)
                    tr = hysteresis_map[z.zone_id].update(res)
                    if tr.action in ("open", "escalate") and tr.alert_type is not None:
                        pred_alerts.append(
                            {
                                "zone_name": z.name,
                                "alert_type": tr.alert_type,
                                "opened_sec": frame.pts_ms / 1000.0,
                            }
                        )

            rss_mb = proc.memory_info().rss / (1024 * 1024)
            if rss_mb > peak_rss_mb:
                peak_rss_mb = rss_mb

        for dw in dwell_tracker.flush(last_shelf_pts_ms or 0):
            pred_dwells.append(
                {
                    "zone_name": dw.zone_name,
                    "duration_sec": dw.duration_sec,
                    "is_stop": dw.is_stop,
                    "is_engaged": dw.is_engaged,
                    "stitched_segments": dw.stitched_segments,
                }
            )
    finally:
        stats = source.stats()
        source.close()
        detector.close()

    total_wall_sec = max(time.perf_counter() - wall_t0, 1e-6)
    processing_fps = frames_processed / total_wall_sec
    accuracy = score_evaluation(gt, pred_visits, pred_dwells, pred_alerts)

    return {
        "clip_id": gt.get("clip_id", clip_path.stem),
        "is_synthetic_run": is_synthetic_run,
        "real_store_accuracy_status": (
            "UNMEASURED — pending consented local retail footage"
            if is_synthetic_run
            else "MEASURED — against supplied local ground_truth.json"
        ),
        "host": {
            "os": platform.platform(),
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
            "ram_gb": round(psutil.virtual_memory().total / (1024**3), 2),
        },
        "detector": detector.name,
        "detector_license_id": detector.license_id,
        "execution_provider": detector.execution_provider,
        "target_person_fps": person_fps,
        "shelf_interval_sec": shelf_interval_sec,
        "model_load_ms": round(model_load_ms, 2),
        "frames_processed": frames_processed,
        "frames_dropped": stats.frames_dropped,
        "total_wall_sec": round(total_wall_sec, 3),
        "processing_fps": round(processing_fps, 2),
        "inference_ms_p50": round(_percentile(inference_times_ms, 50), 2),
        "inference_ms_p95": round(_percentile(inference_times_ms, 95), 2),
        "peak_memory_rss_mb": round(peak_rss_mb, 2),
        "metrics": accuracy,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ShelfSense M0 Vision CLI Evaluation Harness")
    parser.add_argument("--clip", type=Path, help="Local video file path (outside Git)")
    parser.add_argument("--zones", type=Path, help="Zones JSON path")
    parser.add_argument("--references", type=Path, default=None, help="Shelf references JSON path")
    parser.add_argument("--ground-truth", type=Path, help="Ground-truth JSON path")
    parser.add_argument("--detector", choices=["yolox_s_onnx", "yolox_tiny_onnx", "fake"], default="yolox_s_onnx")
    parser.add_argument("--model-path", type=Path, default=Path("models/yolox_s.onnx"))
    parser.add_argument("--intra-op-threads", type=int, default=None, help="ONNX Runtime intra_op_num_threads")
    parser.add_argument("--person-fps", type=float, default=6.0)
    parser.add_argument("--shelf-interval-sec", type=float, default=45.0)
    parser.add_argument("--synthetic-bench", action="store_true", help="Run CPU latency benchmark on temp synthetic MP4")
    parser.add_argument("--duration-sec", type=float, default=10.0, help="Duration of --synthetic-bench clip")
    parser.add_argument("--out", type=Path, default=Path("eval_report_m0.json"))
    parser.add_argument("--md-out", type=Path, default=None, help="Optional Markdown pilot accuracy scorecard path")
    args = parser.parse_args(argv)

    if args.synthetic_bench:
        with tempfile.TemporaryDirectory(prefix="shelfsense_bench_") as tmpdir:
            tmp_clip = Path(tmpdir) / "synthetic_bench.mp4"
            _generate_synthetic_bench_clip(tmp_clip, fps=30.0, duration_sec=args.duration_sec)
            gt = {
                "clip_id": f"synthetic_bench_{int(args.duration_sec)}s",
                "clip_start_utc": "2026-12-29T08:00:00Z",
                "entrances": [],
                "dwells": [],
                "shelf_events": [],
            }
            report = run_evaluation(
                clip_path=tmp_clip,
                zones=[],
                references={},
                gt=gt,
                detector_kind=args.detector,
                model_path=args.model_path,
                person_fps=args.person_fps,
                shelf_interval_sec=args.shelf_interval_sec,
                is_synthetic_run=True,
                intra_op_threads=args.intra_op_threads,
            )
    else:
        if not args.clip or not args.zones or not args.ground_truth:
            parser.error("--clip, --zones, and --ground-truth are required unless --synthetic-bench is set")
        _cam_id, zones = _load_zones(args.zones)
        refs = _load_references(args.references, zones)
        gt = json.loads(args.ground_truth.read_text(encoding="utf-8"))
        report = run_evaluation(
            clip_path=args.clip,
            zones=zones,
            references=refs,
            gt=gt,
            detector_kind=args.detector,
            model_path=args.model_path,
            person_fps=args.person_fps,
            shelf_interval_sec=args.shelf_interval_sec,
            is_synthetic_run=(args.detector == "fake"),
            intra_op_threads=args.intra_op_threads,
        )

    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    if args.md_out is not None:
        from vision.clip_prep import render_pilot_scorecard

        args.md_out.parent.mkdir(parents=True, exist_ok=True)
        args.md_out.write_text(render_pilot_scorecard(report), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
