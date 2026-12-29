from __future__ import annotations

import argparse
import json
import os
import platform
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime as ort
import psutil

from vision.detectors.yolox_onnx import YoloxOnnxDetector
from vision.models import Frame
from vision.sources.file_source import FileVideoSource


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = (len(ordered) - 1) * (pct / 100.0)
    lo = int(idx)
    hi = min(lo + 1, len(ordered) - 1)
    if lo == hi:
        return float(ordered[lo])
    return float(ordered[lo] + (ordered[hi] - ordered[lo]) * (idx - lo))


def summarize_latencies(values_ms: Sequence[float]) -> dict[str, float]:
    if not values_ms:
        return {"min": 0.0, "mean": 0.0, "p50": 0.0, "p95": 0.0, "max": 0.0}
    return {
        "min": round(float(min(values_ms)), 2),
        "mean": round(float(sum(values_ms) / len(values_ms)), 2),
        "p50": round(_percentile(values_ms, 50.0), 2),
        "p95": round(_percentile(values_ms, 95.0), 2),
        "max": round(float(max(values_ms)), 2),
    }


@dataclass(slots=True)
class BenchmarkConfigResult:
    model_name: str
    model_path: str
    input_size: list[int]
    active_provider: str
    intra_op_num_threads: int
    runs: int
    warmup_ms: float
    inference_ms_p50: float
    inference_ms_p95: float
    processing_fps: float
    peak_memory_rss_mb: float
    frames_dropped: int = 0


def collect_host_metadata() -> dict[str, Any]:
    providers = list(ort.get_available_providers())
    mem = psutil.virtual_memory()
    return {
        "os": platform.platform(),
        "python_version": platform.python_version(),
        "cpu_model": platform.processor() or platform.machine(),
        "cpu_count_logical": os.cpu_count() or 1,
        "ram_gb": round(mem.total / (1024 ** 3), 2),
        "onnxruntime_version": ort.__version__,
        "available_providers": providers,
        "gpu_available": "CUDAExecutionProvider" in providers,
    }


def build_comparison_report(
    *,
    results: Sequence[BenchmarkConfigResult],
    clip_source: str,
    host_metadata: dict[str, Any],
) -> dict[str, Any]:
    baseline_fps = results[0].processing_fps if results and results[0].processing_fps > 0 else 0.0
    rows: list[dict[str, Any]] = []
    for item in results:
        row = asdict(item)
        row["speedup_vs_baseline_x"] = (
            round(item.processing_fps / baseline_fps, 2) if baseline_fps > 0 else 0.0
        )
        rows.append(row)
    return {
        "measured_at_utc": datetime.now(tz=timezone.utc).isoformat().replace("+00:00", "Z"),
        "clip_source": clip_source,
        "camera_capacity_claim": None,
        "note": "Measured on this host only. Do not promise camera counts per machine without target-hardware benchmarks.",
        "host": host_metadata,
        "results": rows,
    }


def _load_frames(*, clip: Path | None, synthetic: bool, runs: int) -> tuple[list[Frame], str]:
    if synthetic or clip is None:
        now = datetime.now(tz=timezone.utc)
        base = np.full((720, 1280, 3), 180, dtype=np.uint8)
        frames = [
            Frame(
                frame_index=i,
                timestamp_utc=now,
                pts_ms=i * 166,
                width=1280,
                height=720,
                image_bgr=base,
                source_clock_type="video_pts",
            )
            for i in range(max(runs, 1))
        ]
        return frames, "synthetic_in_memory"

    src = FileVideoSource(clip, clip_start_utc=datetime.now(tz=timezone.utc), target_person_fps=30.0)
    src.open()
    frames = []
    try:
        while len(frames) < runs:
            frame = src.read()
            if frame is None:
                break
            frames.append(frame)
    finally:
        src.close()
    if not frames:
        raise RuntimeError(f"No frames read from clip: {clip}")
    return frames, str(clip)


def _format_markdown_table(report: dict[str, Any]) -> str:
    lines = [
        "| Model | Input | Provider | Threads | Runs | Warmup (ms) | P50 (ms) | P95 (ms) | FPS | Peak RSS (MB) | Speedup vs Baseline |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in report["results"]:
        inp = f"{r['input_size'][0]}x{r['input_size'][1]}"
        lines.append(
            f"| `{r['model_name']}` | {inp} | `{r['active_provider']}` | {r['intra_op_num_threads']} "
            f"| {r['runs']} | {r['warmup_ms']:.1f} | {r['inference_ms_p50']:.2f} | {r['inference_ms_p95']:.2f} "
            f"| {r['processing_fps']:.2f} | {r['peak_memory_rss_mb']:.1f} | {r['speedup_vs_baseline_x']:.2f}x |"
        )
    return "\n".join(lines)


def _default_detector_factory(model_path: str, threads: int, _providers: list[str]) -> Any:
    return YoloxOnnxDetector(
        model_path=Path(model_path),
        input_size=None,
        intra_op_num_threads=threads,
        inter_op_num_threads=1,
    )


def main(
    argv: list[str] | None = None,
    *,
    detector_factory: Callable[[str, int, list[str]], Any] | None = None,
) -> int:
    parser = argparse.ArgumentParser(description="ShelfSense ONNX Runtime CPU/GPU benchmark CLI")
    parser.add_argument("--clip", type=Path, default=None, help="Path to local video clip (MP4/MKV)")
    parser.add_argument("--synthetic", action="store_true", help="Use deterministic in-memory 1280x720 frames")
    parser.add_argument("--models", default="models/yolox_s.onnx,models/yolox_tiny.onnx", help="Comma-separated ONNX paths")
    parser.add_argument("--threads", default="1,2,4", help="Comma-separated intra_op_num_threads values")
    parser.add_argument("--providers", default="cpu,cuda", help="Comma-separated preferred providers (informational)")
    parser.add_argument("--runs", type=int, default=30)
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON report output path")
    args = parser.parse_args(argv)

    if args.clip is None and not args.synthetic:
        parser.error("Provide --clip <path> or --synthetic")

    model_paths = [m.strip() for m in args.models.split(",") if m.strip()]
    thread_vals = [int(t.strip()) for t in args.threads.split(",") if t.strip()]
    providers = [p.strip() for p in args.providers.split(",") if p.strip()]
    frames, clip_source = _load_frames(clip=args.clip, synthetic=args.synthetic, runs=max(1, args.runs))

    factory = detector_factory or _default_detector_factory
    proc = psutil.Process(os.getpid())
    results: list[BenchmarkConfigResult] = []

    for mpath in model_paths:
        for threads in thread_vals:
            det = factory(mpath, threads, providers)
            try:
                t_warm = time.perf_counter()
                det.warmup()
                warmup_ms = (time.perf_counter() - t_warm) * 1000.0

                timings_ms: list[float] = []
                peak_rss_mb = proc.memory_info().rss / (1024 * 1024)
                t_total = time.perf_counter()
                for i in range(max(1, args.runs)):
                    frame = frames[i % len(frames)]
                    t0 = time.perf_counter()
                    det.detect(frame)
                    timings_ms.append((time.perf_counter() - t0) * 1000.0)
                    rss = proc.memory_info().rss / (1024 * 1024)
                    if rss > peak_rss_mb:
                        peak_rss_mb = rss
                elapsed = max(time.perf_counter() - t_total, 1e-6)
                summary = summarize_latencies(timings_ms)
                inp = getattr(det, "input_size", (640, 640))
                results.append(
                    BenchmarkConfigResult(
                        model_name=str(getattr(det, "name", Path(mpath).stem)),
                        model_path=mpath,
                        input_size=[int(inp[0]), int(inp[1])],
                        active_provider=str(getattr(det, "execution_provider", "unknown")),
                        intra_op_num_threads=threads,
                        runs=max(1, args.runs),
                        warmup_ms=round(warmup_ms, 2),
                        inference_ms_p50=summary["p50"],
                        inference_ms_p95=summary["p95"],
                        processing_fps=round(max(1, args.runs) / elapsed, 2),
                        peak_memory_rss_mb=round(peak_rss_mb, 2),
                        frames_dropped=0,
                    )
                )
            finally:
                det.close()

    report = build_comparison_report(
        results=results,
        clip_source=clip_source,
        host_metadata=collect_host_metadata(),
    )
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(_format_markdown_table(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
