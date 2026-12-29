from __future__ import annotations

import argparse
import logging
import os
import signal
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import psutil

from vision.analytics.dwell_tracker import DwellResult, DwellTracker
from vision.analytics.line_crosser import CrossingEvent, LineCrosser
from vision.buffer.shipper import EventShipper
from vision.buffer.sqlite_buffer import SqliteEventBuffer
from vision.config_client import BackendConfigClient, WorkerCameraConfig
from vision.detectors.yolox_onnx import YoloxOnnxDetector
from vision.interfaces import Detector, EventBuffer, Tracker, VideoSource
from vision.models import EventEnvelope, SourceClockType, WorkerMetrics
from vision.sources.file_source import FileVideoSource
from vision.trackers.bytetrack import ByteTrackAdapter

logger = logging.getLogger(__name__)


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


def _format_utc(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _resolve_utc(
    pts_ms: int,
    pts_to_utc: dict[int, datetime],
    pts_origin_ms: int,
    utc_origin: datetime,
) -> datetime:
    found = pts_to_utc.get(pts_ms)
    if found is not None:
        return found
    return utc_origin + timedelta(milliseconds=(pts_ms - pts_origin_ms))


def _crossing_to_envelope(
    *,
    config: WorkerCameraConfig,
    crossing: CrossingEvent,
    occurred_at_utc: datetime,
    source_clock_type: SourceClockType,
) -> EventEnvelope:
    return EventEnvelope(
        event_id=uuid4(),
        schema_version=1,
        store_id=config.store_id,
        camera_id=config.camera_id,
        occurred_at_utc=occurred_at_utc,
        source_clock_type=source_clock_type,
        type="visit_event",
        payload={
            "zone_id": str(crossing.zone_id),
            "direction": crossing.direction,
            "track_session_id": str(crossing.track_session_id),
        },
    )


def _dwell_to_envelope(
    *,
    config: WorkerCameraConfig,
    dwell: DwellResult,
    entered_at_utc: datetime,
    exited_at_utc: datetime,
    source_clock_type: SourceClockType,
    max_dwell_sec: float,
) -> EventEnvelope:
    capped_duration = min(float(dwell.duration_sec), float(max_dwell_sec))
    if dwell.is_anomaly:
        logger.warning(
            "Anomalous dwell capped camera=%s zone=%s raw_sec=%.2f capped_sec=%.2f",
            config.camera_id,
            dwell.zone_id,
            dwell.duration_sec,
            capped_duration,
        )
    return EventEnvelope(
        event_id=uuid4(),
        schema_version=1,
        store_id=config.store_id,
        camera_id=config.camera_id,
        occurred_at_utc=exited_at_utc,
        source_clock_type=source_clock_type,
        type="dwell_event",
        payload={
            "zone_id": str(dwell.zone_id),
            "track_session_id": str(dwell.track_session_id),
            "entered_at_utc": _format_utc(entered_at_utc),
            "exited_at_utc": _format_utc(exited_at_utc),
            "duration_sec": round(capped_duration, 2),
            "is_stop": dwell.is_stop,
            "is_engaged": dwell.is_engaged,
            "stitched_segments": dwell.stitched_segments,
            "is_anomaly": dwell.is_anomaly,
        },
    )


def _try_send_heartbeat(client: BackendConfigClient, metrics: WorkerMetrics, status: str) -> None:
    try:
        client.send_heartbeat(metrics, status=status)
    except httpx.HTTPError as exc:
        logger.warning("Heartbeat failed (status=%s, camera=%s): %s", status, metrics.camera_id, exc)


def run_worker_loop(
    *,
    config: WorkerCameraConfig,
    source: VideoSource,
    detector: Detector,
    tracker: Tracker,
    client: BackendConfigClient,
    max_frames: int | None = None,
    heartbeat_every_frames: int = 12,
    event_buffer: EventBuffer | None = None,
    shipper: EventShipper | None = None,
    line_crosser: LineCrosser | None = None,
    dwell_tracker: DwellTracker | None = None,
    stop_event: threading.Event | None = None,
) -> WorkerMetrics:
    """Execute VideoSource -> Detector -> Tracker -> Analytics -> EventBuffer/Heartbeat."""
    proc = psutil.Process(os.getpid())
    detector.warmup()
    source.open()

    crosser = line_crosser or LineCrosser()
    dwells = dwell_tracker or DwellTracker(
        dwell_stop_sec=config.dwell_stop_sec,
        dwell_engaged_sec=config.dwell_engaged_sec,
        stitch_window_sec=2.5,
        stitch_radius_norm=0.06,
        max_dwell_sec=1800.0,
    )

    inference_ms: list[float] = []
    frames_processed = 0
    started = time.perf_counter()
    pts_to_utc: dict[int, datetime] = {}
    pts_origin_ms = 0
    utc_origin = datetime.now(tz=timezone.utc)
    last_pts_ms = 0
    last_clock_type: SourceClockType = "video_pts"
    flushed = False

    def _enqueue_dwells(results: list[DwellResult]) -> None:
        if event_buffer is None:
            return
        for res in results:
            entered_utc = _resolve_utc(res.entered_at_ms, pts_to_utc, pts_origin_ms, utc_origin)
            exited_utc = _resolve_utc(res.exited_at_ms, pts_to_utc, pts_origin_ms, utc_origin)
            event_buffer.enqueue(
                _dwell_to_envelope(
                    config=config,
                    dwell=res,
                    entered_at_utc=entered_utc,
                    exited_at_utc=exited_utc,
                    source_clock_type=last_clock_type,
                    max_dwell_sec=dwells.max_dwell_sec,
                )
            )

    def _pending() -> int:
        return event_buffer.pending_count() if event_buffer is not None else 0

    def _flush_open_dwells() -> None:
        nonlocal flushed
        if flushed:
            return
        flushed = True
        _enqueue_dwells(dwells.flush(last_pts_ms))

    last_metrics = WorkerMetrics(
        camera_id=config.camera_id,
        processing_fps=0.0,
        inference_ms_p50=0.0,
        inference_ms_p95=0.0,
        end_to_end_delay_ms=0.0,
        dropped_frames=0,
        cpu_pct=0.0,
        memory_rss_mb=proc.memory_info().rss / (1024 * 1024),
        buffer_pending_count=_pending(),
        execution_provider=detector.execution_provider,
    )

    try:
        while (frame := source.read()) is not None:
            if stop_event is not None and stop_event.is_set():
                break

            if frames_processed == 0:
                pts_origin_ms = frame.pts_ms
                utc_origin = frame.timestamp_utc
            pts_to_utc[frame.pts_ms] = frame.timestamp_utc
            last_pts_ms = frame.pts_ms
            last_clock_type = frame.source_clock_type

            t0 = time.perf_counter()
            dets = detector.detect(frame)
            inf_ms = (time.perf_counter() - t0) * 1000.0
            inference_ms.append(inf_ms)
            tracks = tracker.update(dets, frame.pts_ms, frame.frame_index)
            frames_processed += 1

            crossings = crosser.process_tracks(tracks, config.zones, frame.pts_ms)
            if event_buffer is not None:
                for crossing in crossings:
                    event_buffer.enqueue(
                        _crossing_to_envelope(
                            config=config,
                            crossing=crossing,
                            occurred_at_utc=frame.timestamp_utc,
                            source_clock_type=frame.source_clock_type,
                        )
                    )

            _enqueue_dwells(dwells.update(tracks, config.zones, frame.pts_ms))

            if frames_processed % max(heartbeat_every_frames, 1) == 0:
                if shipper is not None:
                    shipper.ship_once()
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
                    buffer_pending_count=_pending(),
                    execution_provider=detector.execution_provider,
                )
                _try_send_heartbeat(client, last_metrics, status="online")

            if max_frames is not None and frames_processed >= max_frames:
                break

        _flush_open_dwells()
        if shipper is not None:
            shipper.drain(stop_on_error=True)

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
            buffer_pending_count=_pending(),
            execution_provider=detector.execution_provider,
        )
        _try_send_heartbeat(client, last_metrics, status="online")
    except Exception:
        _flush_open_dwells()
        _try_send_heartbeat(client, last_metrics, status="degraded")
        raise
    finally:
        source.close()
        detector.close()

    return last_metrics


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ShelfSense Vision Worker (M3: counting, dwell, offline buffer)")
    parser.add_argument("--camera-id", required=True, type=UUID)
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--model-path", type=Path, default=Path("models/yolox_tiny.onnx"))
    parser.add_argument("--buffer-db", type=Path, default=Path(os.environ.get("VISION_BUFFER_PATH", "local_buffer/events.db")))
    parser.add_argument("--intra-op-threads", type=int, default=4)
    parser.add_argument("--max-frames", type=int, default=None)
    parser.add_argument("--heartbeat-every-frames", type=int, default=12)
    args = parser.parse_args(argv)

    ingest_key = os.environ.get("INGEST_API_KEY", "")
    if not ingest_key:
        raise SystemExit("INGEST_API_KEY environment variable is required")

    stop_event = threading.Event()

    def _handle_stop(_signum: int, _frame: object) -> None:
        stop_event.set()

    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)

    client = BackendConfigClient(api_url=args.api_url, ingest_api_key=ingest_key)
    event_buffer = SqliteEventBuffer(args.buffer_db)
    shipper = EventShipper(buffer=event_buffer, api_url=args.api_url, ingest_api_key=ingest_key)
    try:
        cfg = client.fetch_camera_config(args.camera_id)
        if cfg.source_type != "file":
            raise SystemExit("Live RTSP source is scheduled for Milestone M7; use source_type='file' in M3.")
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
            event_buffer=event_buffer,
            shipper=shipper,
            stop_event=stop_event,
        )
        print(
            f"Worker finished camera={metrics.camera_id} fps={metrics.processing_fps:.2f} "
            f"p50={metrics.inference_ms_p50:.1f}ms rss={metrics.memory_rss_mb:.1f}MB "
            f"pending={metrics.buffer_pending_count} provider={metrics.execution_provider}"
        )
    finally:
        shipper.close()
        event_buffer.close()
        client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
