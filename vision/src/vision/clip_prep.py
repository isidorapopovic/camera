from __future__ import annotations

import argparse
import json
import os
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import cv2
import httpx
import numpy as np
from numpy.typing import NDArray

from vision.detectors.yolox_onnx import YoloxOnnxDetector
from vision.models import Frame
from vision.privacy.blur import PersonBlurFilter


def inspect_video_metadata(clip_path: Path) -> dict[str, Any]:
    """Read resolution, native FPS, frame count, and duration from a local video file."""
    cap = cv2.VideoCapture(str(clip_path))
    try:
        if not cap.isOpened():
            raise RuntimeError(f"Failed to open video clip: {clip_path}")
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration_sec = (frame_count / fps) if fps > 0.0 else 0.0
        return {
            "width": width,
            "height": height,
            "native_fps": round(fps, 3),
            "frame_count": frame_count,
            "duration_sec": round(duration_sec, 3),
        }
    finally:
        cap.release()


def draw_coordinate_ruler_grid(image_bgr: NDArray[np.uint8]) -> NDArray[np.uint8]:
    """Overlay crisp [0.0..1.0] ruler grid (0.1 major, 0.05 minor ticks) onto a blurred frame."""
    out = image_bgr.copy()
    h, w = out.shape[:2]
    font = cv2.FONT_HERSHEY_SIMPLEX
    scale = max(0.35, min(w, h) / 1350.0)

    # Minor 0.05 ticks/lines
    for step in range(1, 20):
        if step % 2 == 0:
            continue
        frac = step * 0.05
        x = int(round(frac * w))
        y = int(round(frac * h))
        cv2.line(out, (x, 0), (x, h), (150, 170, 165), 1, lineType=cv2.LINE_AA)
        cv2.line(out, (0, y), (w, y), (150, 170, 165), 1, lineType=cv2.LINE_AA)
        # Edge tick marks
        cv2.line(out, (x, 0), (x, 8), (235, 255, 245), 1)
        cv2.line(out, (0, y), (8, y), (235, 255, 245), 1)

    # Major 0.1 lines with high-contrast labels
    for step in range(1, 10):
        frac = step * 0.1
        x = int(round(frac * w))
        y = int(round(frac * h))
        cv2.line(out, (x, 0), (x, h), (80, 225, 190), 1, lineType=cv2.LINE_AA)
        cv2.line(out, (0, y), (w, y), (80, 225, 190), 1, lineType=cv2.LINE_AA)
        label = f"{frac:.1f}"
        cv2.putText(out, label, (x + 2, 18), font, scale, (15, 20, 24), 3, cv2.LINE_AA)
        cv2.putText(out, label, (x + 2, 18), font, scale, (235, 255, 245), 1, cv2.LINE_AA)
        cv2.putText(out, label, (4, max(18, y - 4)), font, scale, (15, 20, 24), 3, cv2.LINE_AA)
        cv2.putText(out, label, (4, max(18, y - 4)), font, scale, (235, 255, 245), 1, cv2.LINE_AA)

    cv2.rectangle(out, (0, h - 24), (w, h), (16, 24, 32), -1)
    cv2.putText(
        out,
        "PERSON-BLURRED [0.0..1.0] RULER GRID (0.1 major / 0.05 minor) - DO NOT COMMIT",
        (8, h - 7),
        font,
        max(0.32, min(w, h) / 1450.0),
        (230, 240, 245),
        1,
        cv2.LINE_AA,
    )
    return out


def build_starter_zones(camera_id: UUID) -> dict[str, Any]:
    """Build valid eval.py zones JSON with sample zones positioned away from center watermarks."""
    return {
        "camera_id": str(camera_id),
        "zones": [
            {
                "zone_id": str(uuid4()),
                "name": "Main Entrance",
                "zone_type": "entrance_line",
                "polygon_norm": [[0.15, 0.84], [0.85, 0.84]],
                "inward_vector": [0.0, -1.0],
            },
            {
                "zone_id": str(uuid4()),
                "name": "Aisle 1",
                "zone_type": "aisle",
                "polygon_norm": [[0.06, 0.42], [0.32, 0.42], [0.32, 0.76], [0.06, 0.76]],
                "inward_vector": None,
            },
            {
                "zone_id": str(uuid4()),
                "name": "Shelf A",
                "zone_type": "shelf",
                "polygon_norm": [[0.68, 0.12], [0.94, 0.12], [0.94, 0.44], [0.68, 0.44]],
                "inward_vector": None,
            },
        ],
    }


def build_starter_refs(out_dir: Path, stem: str) -> dict[str, Any]:
    """Build valid eval.py shelf references JSON pointing to blurred reference frame PNGs."""
    return {
        "Shelf A": {
            "full_path": str(out_dir / f"{stem}.ref_full_blurred.png"),
            "empty_path": str(out_dir / f"{stem}.ref_empty_blurred.png"),
        }
    }


def build_starter_gt(stem: str, clip_start_utc: str) -> dict[str, Any]:
    """Build valid eval.py ground-truth JSON with clear manual-labeling instructions."""
    return {
        "clip_id": stem,
        "clip_start_utc": clip_start_utc,
        "instructions": (
            "Watch the clip and replace the placeholder entries below with real timestamps (seconds from clip start). "
            "entrances: each inward/outward crossing of Main Entrance. "
            "dwells: each shopper stop (>=3s -> 'stop') or engaged visit (>=15s -> 'engaged') inside Aisle 1 / Shelf A. "
            "shelf_events: each unoccluded empty window for Shelf A (leave [] if the shelf never empties). "
            "Keep this file outside Git."
        ),
        "entrances": [],
        "dwells": [],
        "shelf_events": [],
    }


def render_pilot_scorecard(eval_report: dict[str, Any]) -> str:
    """Render a Markdown Pilot Accuracy Report Card comparing measured metrics to Brief §12 goals."""
    m = eval_report.get("metrics", {})
    is_synth = bool(eval_report.get("is_synthetic_run", True))
    status_line = str(eval_report.get("real_store_accuracy_status", "UNMEASURED"))

    gt_inward = int(m.get("gt_inward_visitors", 0))
    pred_inward = int(m.get("pred_inward_visitors", 0))
    vis_err = float(m.get("visitor_count_error_pct", 0.0))

    gt_empty = int(m.get("gt_empty_shelf_events", 0))
    det_empty = int(m.get("detected_empty_shelf_events", 0))
    recall = float(m.get("empty_shelf_recall_pct", 0.0))

    pred_alerts = int(m.get("pred_empty_alerts", 0))
    tp_alerts = int(m.get("tp_empty_alerts", 0))
    precision = float(m.get("alert_precision_pct", 0.0))

    lat_med = m.get("alert_latency_median_sec")
    lat_max = m.get("alert_latency_max_sec")

    def _gate(ok: bool, applicable: bool) -> str:
        if is_synth:
            return "UNMEASURED"
        if not applicable:
            return "N/A (no GT events)"
        return "PASS" if ok else "FAIL"

    vis_measured = f"{vis_err:.2f}% ({pred_inward} pred vs {gt_inward} GT)" if gt_inward > 0 else "N/A (0 GT inward)"
    rec_measured = f"{recall:.2f}% ({det_empty}/{gt_empty} detected)" if gt_empty > 0 else "N/A (0 GT empty)"
    prec_measured = f"{precision:.2f}% ({tp_alerts}/{pred_alerts} true positive)" if pred_alerts > 0 else "N/A (0 pred alerts)"
    lat_measured = (
        f"median {lat_med:.1f}s / max {lat_max:.1f}s"
        if lat_med is not None and lat_max is not None
        else "N/A"
    )

    return "\n".join(
        [
            f"# ShelfSense Pilot Accuracy Report Card — `{eval_report.get('clip_id', 'unknown')}`",
            "",
            f"**Accuracy Status:** {status_line}  ",
            f"**Detector:** `{eval_report.get('detector', 'unknown')}` (`{eval_report.get('execution_provider', 'unknown')}`)  ",
            f"**Runtime:** `{eval_report.get('processing_fps', 0.0):.2f} FPS` · P50 `{eval_report.get('inference_ms_p50', 0.0):.2f} ms` · P95 `{eval_report.get('inference_ms_p95', 0.0):.2f} ms` · Peak RSS `{eval_report.get('peak_memory_rss_mb', 0.0):.1f} MB` · Dropped `{eval_report.get('frames_dropped', 0)}`",
            "",
            "> Initial evaluation goals from `specs/00-product-brief.md` §5 (Project Brief §12) — targets to measure, not guarantees.",
            "",
            "| Metric | Brief §12 Goal | Measured Result | Status |",
            "|---|---|---|---|",
            f"| Visitor count error | `< 10%` | {vis_measured} | {_gate(vis_err < 10.0, gt_inward > 0)} |",
            f"| Empty-shelf recall | `>= 90%` | {rec_measured} | {_gate(recall >= 90.0, gt_empty > 0)} |",
            f"| Alert precision | `>= 80%` | {prec_measured} | {_gate(precision >= 80.0, pred_alerts > 0)} |",
            f"| Empty-shelf alert latency | `<= 300s (5 min)` | {lat_measured} | {_gate(lat_max is not None and float(lat_max) <= 300.0, lat_max is not None)} |",
            "",
        ]
    )


def export_zones_from_backend(
    camera_id: str,
    api_url: str,
    ingest_api_key: str,
    out_path: Path,
) -> Path:
    """Export zones drawn in the React Cameras and setup UI into eval.py zones JSON."""
    resp = httpx.get(
        f"{api_url.rstrip('/')}/api/v1/cameras/{camera_id}/config",
        headers={"Authorization": f"Bearer {ingest_api_key}"},
        timeout=10.0,
    )
    resp.raise_for_status()
    data = resp.json()
    payload = {
        "camera_id": data["camera"]["id"],
        "zones": [
            {
                "zone_id": z["zone_id"],
                "name": z["name"],
                "zone_type": z["zone_type"],
                "polygon_norm": z["polygon_norm"],
                "inward_vector": z["inward_vector"],
            }
            for z in data.get("zones", [])
        ],
    }
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return out_path


def _default_detector_factory(model_path: Path, threads: int) -> Any:
    return YoloxOnnxDetector(
        model_path=model_path,
        input_size=None,
        intra_op_num_threads=threads,
        inter_op_num_threads=1,
    )


def _write_json_safe(path: Path, data: dict[str, Any], overwrite: bool) -> bool:
    if path.exists() and not overwrite:
        return False
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return True


def _write_atomic(path: Path, data: bytes) -> None:
    tmp = path.parent / f".{path.name}.tmp"
    tmp.write_bytes(data)
    os.replace(tmp, path)


def main(
    argv: list[str] | None = None,
    *,
    detector_factory: Callable[[Path, int], Any] | None = None,
) -> int:
    parser = argparse.ArgumentParser(
        description="Inspect a local MP4 clip, save a person-blurred [0.0..1.0] ruler grid JPG, and create starter eval JSONs."
    )
    parser.add_argument("--clip", required=True, type=Path, help="Local MP4 clip path (inside gitignored local_clips/)")
    parser.add_argument("--frame-sec", type=float, default=0.0, help="Timestamp in seconds of setup frame to extract")
    parser.add_argument("--out-dir", type=Path, default=None, help="Output dir (default: clip's parent directory)")
    parser.add_argument("--model-path", type=Path, default=Path("models/yolox_tiny.onnx"), help="Apache-2.0 ONNX detector path")
    parser.add_argument("--intra-op-threads", type=int, default=4)
    parser.add_argument(
        "--clip-start-utc",
        default=datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing starter JSON files")
    parser.add_argument(
        "--export-zones-from-camera",
        default=None,
        help="Optional backend camera UUID to export zones drawn in the React UI directly to <name>.zones.json",
    )
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    args = parser.parse_args(argv)

    clip_path: Path = args.clip
    if not clip_path.is_file():
        raise SystemExit(f"Video clip not found: {clip_path}")

    out_dir: Path = args.out_dir if args.out_dir is not None else clip_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = clip_path.stem

    # Fail closed before opening/writing any image if ONNX detector weights are missing.
    if detector_factory is None and not args.model_path.is_file():
        raise SystemExit(
            f"ONNX person detector weights not found at {args.model_path}. "
            "Refusing to save an unblurred setup image."
        )

    meta = inspect_video_metadata(clip_path)
    print(
        f"Clip metadata: {clip_path.name} | {meta['width']}x{meta['height']} | "
        f"{meta['native_fps']:.2f} FPS | {meta['frame_count']} frames | {meta['duration_sec']:.2f}s"
    )

    factory = detector_factory or _default_detector_factory
    detector = factory(args.model_path, max(1, int(args.intra_op_threads)))
    try:
        detector.warmup()
        cap = cv2.VideoCapture(str(clip_path))
        try:
            if not cap.isOpened():
                raise SystemExit(f"Failed to open video clip: {clip_path}")
            if args.frame_sec > 0.0 and meta["native_fps"] > 0.0:
                target_idx = int(round(args.frame_sec * meta["native_fps"]))
                if meta["frame_count"] > 0:
                    target_idx = min(target_idx, meta["frame_count"] - 1)
                cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, target_idx))
            ok, image_bgr = cap.read()
            if not ok or image_bgr is None:
                raise SystemExit(f"Video clip returned no frame at --frame-sec {args.frame_sec}")
        finally:
            cap.release()

        h, w = image_bgr.shape[:2]
        frame = Frame(
            frame_index=0,
            timestamp_utc=datetime.now(tz=timezone.utc),
            pts_ms=int(round(max(0.0, args.frame_sec) * 1000.0)),
            width=w,
            height=h,
            image_bgr=image_bgr,
            source_clock_type="video_pts",
        )
        dets = detector.detect(frame)
        person_boxes = [d.bbox_norm for d in dets]
        # Mandatory person blur BEFORE saving either the clean reference PNG or ruler grid JPG.
        blurred = PersonBlurFilter().blur_persons(frame, person_boxes)

        ok_png, png_bytes = cv2.imencode(".png", blurred)
        if not ok_png:
            raise SystemExit("Failed to encode blurred reference PNG")
        ref_full_path = out_dir / f"{stem}.ref_full_blurred.png"
        _write_atomic(ref_full_path, png_bytes.tobytes())

        grid_img = draw_coordinate_ruler_grid(blurred)
        ok_jpg, jpg_bytes = cv2.imencode(".jpg", grid_img, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
        if not ok_jpg:
            raise SystemExit("Failed to encode blurred ruler grid JPG")
        grid_jpg_path = out_dir / f"{stem}.grid_blurred.jpg"
        _write_atomic(grid_jpg_path, jpg_bytes.tobytes())
    finally:
        detector.close()

    zones_path = out_dir / f"{stem}.zones.json"
    refs_path = out_dir / f"{stem}.refs.json"
    gt_path = out_dir / f"{stem}.gt.json"

    if args.export_zones_from_camera:
        ingest_key = os.environ.get("INGEST_API_KEY", "")
        if not ingest_key:
            raise SystemExit("INGEST_API_KEY env var required for --export-zones-from-camera")
        export_zones_from_backend(args.export_zones_from_camera, args.api_url, ingest_key, zones_path)
    else:
        _write_json_safe(zones_path, build_starter_zones(uuid4()), args.overwrite)

    _write_json_safe(refs_path, build_starter_refs(out_dir, stem), args.overwrite)
    _write_json_safe(gt_path, build_starter_gt(stem, args.clip_start_utc), args.overwrite)

    bench_out = out_dir / f"benchmark_report_{stem}.json"
    eval_out = out_dir / f"eval_report_{stem}.json"
    md_out = out_dir / f"pilot_report_{stem}.md"

    print(f"Blurred setup outputs ({len(person_boxes)} person box(es) blurred): {grid_jpg_path}, {ref_full_path}")
    print(f"Starter JSONs: {zones_path}, {refs_path}, {gt_path}")
    print("")
    print("Next commands:")
    print(
        f"  1) .\\.venv\\Scripts\\python.exe -m vision.benchmark --clip \"{clip_path}\" "
        f"--models models/yolox_tiny.onnx,models/yolox_s.onnx --threads 4 --runs 30 --out \"{bench_out}\""
    )
    print(
        f"  2) .\\.venv\\Scripts\\python.exe -m vision.eval --clip \"{clip_path}\" "
        f"--zones \"{zones_path}\" --references \"{refs_path}\" --ground-truth \"{gt_path}\" "
        f"--detector yolox_tiny_onnx --model-path models/yolox_tiny.onnx --intra-op-threads 4 "
        f"--out \"{eval_out}\" --md-out \"{md_out}\""
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
