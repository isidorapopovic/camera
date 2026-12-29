from __future__ import annotations

import argparse
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import psutil

from vision.config_client import BackendConfigClient, WorkerCameraConfig
from vision.detectors.yolox_onnx import YoloxOnnxDetector
from vision.interfaces import Detector, Tracker, VideoSource
from vision.models import WorkerMetrics
from vision.sources.file_source import FileVideoSource
from vision.trackers.bytetrack import ByteTrackAdapter


def _pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = (len(ordered) - 1) * (p / 100.0)
    lo = int(idx)
    hi = min(lo + 1, len(ordered) - 1)
    if lo == hi:
        return float(ordered[lo])
    return float(ordered[lo] + (ordered[hi] - ordered[lo]) * (idx - lo))


def run_worker_loop(
    *,
    config: WorkerCameraConfig,
    source: VideoSource,
    detector: Detector,
    tracker: Tracker,
    client: BackendConfigClient,
    max_frames: int | None = None,
    heartbeat_every_frames: int = 12,
) -> WorkerMetrics:
    """Execute VideoSource -> Detector -> Tracker and emit periodic heartbeats."""
    proc = psutil.Process(os.getpid())
    detector.warmup()
    source.open()

    inference_ms: list[float] = []
    frames_processed = 0
    started = time.perf_counter()
    last_metrics = WorkerMetrics(
        camera_id=config.camera_id,
        processing_fps=0.0,
        inference_ms_p50=0.0,
        inference_ms_p95=0.0,
        end_to_end_delay_ms=0.0,
        dropped_frames=0,
        cpu_pct=0.0,
        memory_rss_mb=proc.memory_info().rss / (1024 * 1024),
        buffer_pending_count=0,
        execution_provider=detector.execution_provider,
    )

    try:
        while (frame := source.read()) is not None:
            t0 = time.perf_counter()
            dets = detector.detect(frame)
            inf_ms = (time.perf_counter() - t0) * 1000.0
            inference_ms.append(inf_ms)
            tracker.update(dets, frame.pts_ms, frame.frame_index)
            frames_processed += 1

            if frames_processed % max(heartbeat_every_frames, 1) == 0:
                elapsed = max(time.perf_counter() - started, 1e-6)
                stats = source.stats()
                last_metrics = WorkerMetrics(
                    camera_id=config.camera_id,
                    processing_fps=frames_processed / elapsed,
                    inference_ms_p50=_pct(inference_ms, 50),
                    inference_ms_p95=_pct(inference_ms, 95),
                    end_to_end_delay_ms=inf_ms,
                    dropped_frames=stats.frames_dropped,
                    cpu_pct=proc.cpu_percent(interval=None),
                    memory_rss_mb=proc.memory_info().rss / (1024 * 1024),
                    buffer_pending_count=0,
                    execution_provider=detector.execution_provider,
                )
                client.send_heartbeat(last_metrics, status="online")

            if max_frames is not None and frames_processed >= max_frames:
                break

        # Final heartbeat on clean EOF / max_frames completion
        elapsed = max(time.perf_counter() - started, 1e-6)
        stats = source.stats()
        last_metrics = WorkerMetrics(
            camera_id=config.camera_id,
            processing_fps=frames_processed / elapsed if frames_processed > 0 else 0.0,
            inference_ms_p50=_pct(inference_ms, 50),
            inference_ms_p95=_pct(inference_ms, 95),
            end_to_end_delay_ms=inference_ms[-1] if inference_ms else 0.0,
            dropped_frames=stats.frames_dropped,
            cpu_pct=proc.cpu_percent(interval=None),
            memory_rss_mb=proc.memory_info().rss / (1024 * 1024),
            buffer_pending_count=0,
            execution_provider=detector.execution_provider,
        )
        client.send_heartbeat(last_metrics, status="online")
    except Exception:
        client.send_heartbeat(last_metrics, status="degraded")
        raise
    finally:
        source.close()
        detector.close()

    return last_metrics


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ShelfSense Vision Worker (M2: tracking + heartbeat)")
    parser.add_argument("--camera-id", required=True, type=UUID)
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--model-path", type=Path, default=Path("models/yolox_tiny.onnx"))
    parser.add_argument("--intra-op-threads", type=int, default=4)
    parser.add_argument("--max-frames", type=int, default=None)
    parser.add_argument("--heartbeat-every-frames", type=int, default=12)
    args = parser.parse_args(argv)

    ingest_key = os.environ.get("INGEST_API_KEY", "")
    if not ingest_key:
        raise SystemExit("INGEST_API_KEY environment variable is required")

    client = BackendConfigClient(api_url=args.api_url, ingest_api_key=ingest_key)
    try:
        cfg = client.fetch_camera_config(args.camera_id)
        if cfg.source_type != "file":
            raise SystemExit("Live RTSP source is scheduled for Milestone M7; use source_type='file' in M2.")
        source = FileVideoSource(
            path=cfg.source_ref,
            clip_start_utc=datetime.now(tz=timezone.utc),
            target_person_fps=cfg.target_person_fps,
        )
        detector = YoloxOnnxDetector(
            model_path=args.model_path,
            input_size=None,
            intra_op_num_threads=args.intra_op_threads,
            inter_op_num_threads=1,
        )
        tracker = ByteTrackAdapter()
        metrics = run_worker_loop(
            config=cfg,
            source=source,
            detector=detector,
            tracker=tracker,
            client=client,
            max_frames=args.max_frames,
            heartbeat_every_frames=args.heartbeat_every_frames,
        )
        print(
            f"Worker finished camera={metrics.camera_id} fps={metrics.processing_fps:.2f} "
            f"p50={metrics.inference_ms_p50:.1f}ms rss={metrics.memory_rss_mb:.1f}MB "
            f"provider={metrics.execution_provider}"
        )
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
