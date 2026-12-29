from __future__ import annotations

import json
from pathlib import Path

from vision.benchmark import (
    BenchmarkConfigResult,
    build_comparison_report,
    main as benchmark_main,
    summarize_latencies,
)
from vision.models import Detection, Frame


def test_percentile_and_summary_stats_math() -> None:
    stats = summarize_latencies([10.0, 20.0, 30.0, 40.0, 100.0])
    assert stats["p50"] == 30.0
    assert stats["p95"] == 88.0
    assert stats["min"] == 10.0
    assert stats["max"] == 100.0
    assert stats["mean"] == 40.0

    empty = summarize_latencies([])
    assert empty["p50"] == 0.0 and empty["p95"] == 0.0


def test_benchmark_report_schema_with_fake_detector_and_delta_calculation() -> None:
    base = BenchmarkConfigResult(
        model_name="yolox_s",
        model_path="models/yolox_s.onnx",
        input_size=[640, 640],
        active_provider="CPUExecutionProvider",
        intra_op_num_threads=1,
        runs=10,
        warmup_ms=250.0,
        inference_ms_p50=200.0,
        inference_ms_p95=300.0,
        processing_fps=5.0,
        peak_memory_rss_mb=220.0,
        frames_dropped=0,
    )
    fast = BenchmarkConfigResult(
        model_name="yolox_tiny",
        model_path="models/yolox_tiny.onnx",
        input_size=[416, 416],
        active_provider="CPUExecutionProvider",
        intra_op_num_threads=4,
        runs=10,
        warmup_ms=120.0,
        inference_ms_p50=50.0,
        inference_ms_p95=75.0,
        processing_fps=20.0,
        peak_memory_rss_mb=150.0,
        frames_dropped=0,
    )
    report = build_comparison_report(
        results=[base, fast],
        clip_source="synthetic_in_memory",
        host_metadata={"os": "Windows", "cpu_count_logical": 8, "gpu_available": False},
    )
    assert report["results"][0]["speedup_vs_baseline_x"] == 1.0
    assert report["results"][1]["speedup_vs_baseline_x"] == 4.0
    assert report["clip_source"] == "synthetic_in_memory"
    assert report["camera_capacity_claim"] is None


def test_benchmark_cli_writes_valid_json_report_with_synthetic_frames(tmp_path: Path) -> None:
    out_file = tmp_path / "bench.json"

    class _FakeDet:
        def __init__(self, **_kwargs) -> None:
            self.name = "fake_det"
            self.input_size = (416, 416)
            self.execution_provider = "CPUExecutionProvider"

        def warmup(self) -> None:
            pass

        def detect(self, _frame: Frame) -> list[Detection]:
            return []

        def close(self) -> None:
            pass

    rc = benchmark_main(
        [
            "--synthetic",
            "--models",
            "fake.onnx",
            "--threads",
            "1,2",
            "--runs",
            "4",
            "--out",
            str(out_file),
        ],
        detector_factory=lambda path, threads, _providers: _FakeDet(),
    )
    assert rc == 0
    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert len(data["results"]) == 2
    assert data["host"]["onnxruntime_version"]
    assert data["results"][0]["runs"] == 4
    assert "speedup_vs_baseline_x" in data["results"][1]
    assert data["camera_capacity_claim"] is None
