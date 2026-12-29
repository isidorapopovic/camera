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

import cv2
import httpx
import psutil

from vision.analytics.dwell_tracker import DwellResult, DwellTracker
from vision.analytics.line_crosser import CrossingEvent, LineCrosser
from vision.buffer.shipper import EventShipper
from vision.buffer.sqlite_buffer import SqliteEventBuffer
from vision.config_client import BackendConfigClient, WorkerCameraConfig
from vision.detectors.yolox_onnx import YoloxOnnxDetector
from vision.interfaces import Detector, EventBuffer, PrivacyFilter, ShelfChecker, Tracker, VideoSource
from vision.models import (
    EventEnvelope,
    ShelfCheckResult,
    ShelfReferenceBundle,
    ShelfState,
    SourceClockType,
    UnknownReason,
    WorkerMetrics,
)
from vision.preview import render_blurred_preview
from vision.privacy.blur import PersonBlurFilter
from vision.shelf.reference_v1 import ReferenceCompareV1
from vision.sources.file_source import FileVideoSource
from vision.sources.rtsp_source import RtspVideoSource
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


def _shelf_obs_to_envelope(
    *,
    config: WorkerCameraConfig,
    result: ShelfCheckResult,
    source_clock_type: SourceClockType,
    blurred_snapshot_path: str | None,
) -> EventEnvelope:
    return EventEnvelope(
        event_id=uuid4(),
        schema_version=1,
        store_id=config.store_id,
        camera_id=config.camera_id,
        occurred_at_utc=result.observed_at_utc,
        source_clock_type=source_clock_type,
        type="shelf_observation",
        payload={
            "zone_id": str(result.zone_id),
            "observed_at_utc": _format_utc(result.observed_at_utc),
            "state": str(result.state),
            "confidence_score": result.confidence_score,
            "unknown_reason": str(result.unknown_reason) if result.unknown_reason is not None else None,
            "method_version": result.method_version,
            "blurred_snapshot_path": blurred_snapshot_path,
        },
    )


def _try_send_heartbeat(client: BackendConfigClient, metrics: WorkerMetrics, status: str) -> None:
    try:
        client.send_heartbeat(metrics, status=status)
    except httpx.HTTPError as exc:
        logger.warning("Heartbeat failed (status=%s, camera=%s): %s", status, metrics.camera_id, exc)


def _try_push_preview(
    client: BackendConfigClient,
    *,
    camera_id: UUID,
    hud_jpeg: bytes,
    clean_jpeg: bytes,
    fps: float,
    active_tracks: int,
    status: str = "online",
) -> None:
    push_fn = getattr(client, "push_preview_frame", None)
    if push_fn is None:
        return
    try:
        push_fn(
            camera_id,
            hud_jpeg,
            clean_jpeg,
            fps=fps,
            active_tracks=active_tracks,
            status=status,
        )
    except httpx.HTTPError as exc:
        logger.debug("Preview frame push failed (camera=%s): %s", camera_id, exc)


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
    shelf_checker: ShelfChecker | None = None,
    shelf_references: dict[UUID, ShelfReferenceBundle] | None = None,
    privacy_filter: PrivacyFilter | None = None,
    alert_snapshot_dir: Path | None = None,
    max_idle_polls: int | None = None,
    idle_sleep_sec: float = 0.25,
    preview_fps: float = 2.5,
    enable_preview: bool = True,
    preview_only: bool = False,
    realtime_pacing: bool = False,
    loop_file: bool = False,
) -> WorkerMetrics:
    """Execute VideoSource -> Detector -> Tracker -> Analytics/Shelf -> EventBuffer/Heartbeat."""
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
    blurrer: PrivacyFilter = privacy_filter or PersonBlurFilter()
    shelf_zones = [z for z in config.zones if z.zone_type == "shelf"]
    shelf_interval_ms = max(1, int(config.shelf_check_interval_sec)) * 1000
    last_shelf_pts_ms: int | None = None
    refs_map = shelf_references or {}
    shelf_states: dict[UUID, ShelfState] = {z.zone_id: ShelfState.UNKNOWN for z in shelf_zones}
    min_preview_interval_sec = (1.0 / preview_fps) if (enable_preview and preview_fps > 0.0) else None
    last_preview_push_mono = -1e9
    frame_pace_sec = (1.0 / max(config.target_person_fps, 0.5)) if (realtime_pacing and source.source_type == "file") else 0.0
    next_frame_mono = time.monotonic()

    inference_ms: list[float] = []
    frames_processed = 0
    started = time.perf_counter()
    pts_to_utc: dict[int, datetime] = {}
    pts_origin_ms = 0
    utc_origin = datetime.now(tz=timezone.utc)
    last_pts_ms = 0
    last_clock_type: SourceClockType = "capture_wall" if source.source_type == "rtsp" else "video_pts"
    flushed = False
    idle_polls = 0
    was_offline = False
    last_offline_emit_mono = -1e9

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
        if not preview_only:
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

    def _emit_offline_status() -> None:
        nonlocal was_offline, last_offline_emit_mono, last_metrics
        now_mono = time.monotonic()
        if was_offline and (now_mono - last_offline_emit_mono) < 60.0:
            return
        was_offline = True
        last_offline_emit_mono = now_mono
        now_utc = datetime.now(tz=timezone.utc)
        if event_buffer is not None:
            event_buffer.enqueue(
                EventEnvelope(
                    event_id=uuid4(),
                    schema_version=1,
                    store_id=config.store_id,
                    camera_id=config.camera_id,
                    occurred_at_utc=now_utc,
                    source_clock_type="capture_wall",
                    type="camera_health",
                    payload={
                        "status": "offline",
                        "reported_minutes": 1,
                        "unknown_reason": str(UnknownReason.CAMERA_OFFLINE),
                    },
                )
            )
            for sz in shelf_zones:
                event_buffer.enqueue(
                    _shelf_obs_to_envelope(
                        config=config,
                        result=ShelfCheckResult(
                            zone_id=sz.zone_id,
                            observed_at_utc=now_utc,
                            state=ShelfState.UNKNOWN,
                            confidence_score=None,
                            unknown_reason=UnknownReason.CAMERA_OFFLINE,
                            method_version="camera_health",
                        ),
                        source_clock_type="capture_wall",
                        blurred_snapshot_path=None,
                    )
                )
        if shipper is not None:
            shipper.ship_once()
        stats = source.stats()
        last_metrics = WorkerMetrics(
            camera_id=config.camera_id,
            processing_fps=0.0,
            inference_ms_p50=_pct(inference_ms, 50),
            inference_ms_p95=_pct(inference_ms, 95),
            end_to_end_delay_ms=0.0,
            dropped_frames=stats.frames_dropped,
            cpu_pct=proc.cpu_percent(interval=None),
            memory_rss_mb=proc.memory_info().rss / (1024 * 1024),
            buffer_pending_count=_pending(),
            execution_provider=detector.execution_provider,
        )
        _try_send_heartbeat(client, last_metrics, status="offline")

    try:
        while True:
            if stop_event is not None and stop_event.is_set():
                break

            frame = source.read()
            if frame is None:
                if source.source_type != "rtsp":
                    if loop_file and (stop_event is None or not stop_event.is_set()):
                        source.close()
                        source.open()
                        tracker.reset()
                        dwells.reset()
                        last_shelf_pts_ms = None
                        for sz in shelf_zones:
                            shelf_states[sz.zone_id] = ShelfState.UNKNOWN
                        continue
                    break
                idle_polls += 1
                if getattr(source, "is_offline", False):
                    _emit_offline_status()
                if max_idle_polls is not None and idle_polls >= max_idle_polls:
                    break
                if idle_sleep_sec > 0.0:
                    time.sleep(idle_sleep_sec)
                continue

            idle_polls = 0
            was_offline = False

            if frame_pace_sec > 0.0:
                now_mono = time.monotonic()
                if next_frame_mono > now_mono:
                    time.sleep(next_frame_mono - now_mono)
                next_frame_mono = max(now_mono, next_frame_mono) + frame_pace_sec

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
            if not preview_only and event_buffer is not None:
                for crossing in crossings:
                    event_buffer.enqueue(
                        _crossing_to_envelope(
                            config=config,
                            crossing=crossing,
                            occurred_at_utc=frame.timestamp_utc,
                            source_clock_type=frame.source_clock_type,
                        )
                    )

            emitted_dwells = dwells.update(tracks, config.zones, frame.pts_ms)
            if not preview_only:
                _enqueue_dwells(emitted_dwells)

            if (
                shelf_checker is not None
                and shelf_zones
                and (not preview_only and event_buffer is not None or preview_only)
                and (last_shelf_pts_ms is None or (frame.pts_ms - last_shelf_pts_ms) >= shelf_interval_ms)
            ):
                last_shelf_pts_ms = frame.pts_ms
                person_boxes = [d.bbox_norm for d in dets]
                for sz in shelf_zones:
                    ref_bundle = refs_map.get(
                        sz.zone_id,
                        ShelfReferenceBundle(
                            zone_id=sz.zone_id,
                            full_image_bgr=None,
                            empty_image_bgr=None,
                        ),
                    )
                    shelf_res = shelf_checker.evaluate(frame, sz, ref_bundle, person_boxes)
                    shelf_states[sz.zone_id] = shelf_res.state
                    snap_url: str | None = None
                    if (
                        not preview_only
                        and event_buffer is not None
                        and config.save_blurred_alert_snapshots
                        and alert_snapshot_dir is not None
                        and shelf_res.state in (ShelfState.LOW, ShelfState.EMPTY)
                    ):
                        # Mandatory person-blurring BEFORE writing any alert crop to disk.
                        blurred_img = blurrer.blur_persons(frame, person_boxes)
                        ok, encoded = cv2.imencode(".png", blurred_img)
                        if ok:
                            ts_slug = shelf_res.observed_at_utc.strftime("%Y%m%dT%H%M%S%fZ")
                            fname = f"{sz.zone_id}_{ts_slug}.png"
                            out_dir = alert_snapshot_dir / str(config.store_id)
                            out_dir.mkdir(parents=True, exist_ok=True)
                            target = out_dir / fname
                            tmp_file = out_dir / f".{fname}.tmp"
                            tmp_file.write_bytes(encoded.tobytes())
                            os.replace(tmp_file, target)
                            snap_url = f"/api/v1/media/alerts/{fname}"
                    if not preview_only and event_buffer is not None:
                        event_buffer.enqueue(
                            _shelf_obs_to_envelope(
                                config=config,
                                result=shelf_res,
                                source_clock_type=frame.source_clock_type,
                                blurred_snapshot_path=snap_url,
                            )
                        )

            if min_preview_interval_sec is not None and getattr(client, "push_preview_frame", None) is not None:
                now_mono = time.monotonic()
                if (now_mono - last_preview_push_mono) >= min_preview_interval_sec:
                    last_preview_push_mono = now_mono
                    elapsed_preview = max(time.perf_counter() - started, 1e-6)
                    live_fps = frames_processed / elapsed_preview
                    active_tracks = [t for t in tracks if t.state == "active"]
                    rendered = render_blurred_preview(
                        frame=frame,
                        person_boxes=[d.bbox_norm for d in dets],
                        tracks=active_tracks,
                        zones=config.zones,
                        shelf_states=shelf_states,
                        dwell_seconds=dwells.active_dwell_seconds(frame.pts_ms),
                        fps=live_fps,
                        status="online",
                        store_timezone=config.store_timezone,
                        privacy_filter=blurrer,
                        jpeg_quality=70,
                    )
                    _try_push_preview(
                        client,
                        camera_id=config.camera_id,
                        hud_jpeg=rendered.hud_jpeg,
                        clean_jpeg=rendered.clean_jpeg,
                        fps=live_fps,
                        active_tracks=len(active_tracks),
                        status="online",
                    )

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
        final_status = "offline" if was_offline else "online"
        _try_send_heartbeat(client, last_metrics, status=final_status)
    except Exception:
        _flush_open_dwells()
        _try_send_heartbeat(client, last_metrics, status="degraded")
        raise
    finally:
        source.close()
        detector.close()

    return last_metrics


def _resolve_source_path(
    source_ref: str,
    clip_override: Path | None = None,
    local_clips_root: Path | None = None,
) -> Path:
    """Resolve a camera file path cleanly across Docker (/app/local_clips/...) and host runs."""
    if clip_override is not None:
        return clip_override
    direct = Path(source_ref)
    if direct.is_file():
        return direct
    prefix = "/app/local_clips/"
    normalized = source_ref.replace("\\", "/")
    if normalized.startswith(prefix):
        rel = normalized[len(prefix) :]
        root = local_clips_root or (Path(__file__).resolve().parents[3] / "local_clips")
        candidate = root / rel
        if candidate.is_file():
            return candidate
    return direct


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ShelfSense Vision Worker (counting, dwell, shelf, offline buffer, RTSP)")
    parser.add_argument("--camera-id", required=True, type=UUID)
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--model-path", type=Path, default=Path("models/yolox_tiny.onnx"))
    parser.add_argument("--buffer-db", type=Path, default=Path(os.environ.get("VISION_BUFFER_PATH", "local_buffer/events.db")))
    parser.add_argument("--intra-op-threads", type=int, default=4)
    parser.add_argument("--max-frames", type=int, default=None)
    parser.add_argument("--heartbeat-every-frames", type=int, default=12)
    parser.add_argument("--clip-override", type=Path, default=None, help="Override camera file source_ref for local MP4 replay")
    parser.add_argument(
        "--clip-start-utc",
        default=None,
        help="Optional ISO UTC start timestamp for file replay (defaults to now UTC so events show in today's dashboard)",
    )
    parser.add_argument(
        "--preview-fps",
        type=float,
        default=2.5,
        help="Rate to push blurred RAM-only preview frames to backend (0 disables)",
    )
    parser.add_argument("--realtime", action="store_true", help="Pace file reads to target_person_fps")
    parser.add_argument("--loop", action="store_true", help="Loop file source continuously until interrupted")
    parser.add_argument(
        "--preview-only",
        action="store_true",
        help="Stream blurred preview HUD + heartbeats without persisting duplicate DB events",
    )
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
        if cfg.source_type == "file":
            clip_start = (
                datetime.fromisoformat(args.clip_start_utc.replace("Z", "+00:00"))
                if args.clip_start_utc
                else datetime.now(tz=timezone.utc)
            )
            if clip_start.tzinfo is None:
                clip_start = clip_start.replace(tzinfo=timezone.utc)
            source: VideoSource = FileVideoSource(
                path=_resolve_source_path(cfg.source_ref, clip_override=args.clip_override),
                clip_start_utc=clip_start,
                target_person_fps=cfg.target_person_fps,
            )
        elif cfg.source_type == "rtsp":
            source = RtspVideoSource(
                url_template=cfg.source_ref,
                credentials_env_key=cfg.credentials_env_key,
                target_person_fps=cfg.target_person_fps,
            )
        else:
            raise SystemExit(f"Unsupported camera source_type: {cfg.source_type}")
        detector = YoloxOnnxDetector(
            model_path=args.model_path,
            input_size=None,
            intra_op_num_threads=args.intra_op_threads,
            inter_op_num_threads=1,
        )
        tracker = ByteTrackAdapter()
        shelf_refs = client.fetch_shelf_references(cfg)
        alert_dir = Path(os.environ.get("MEDIA_ROOT", "/data/media")) / "alerts"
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
            shelf_checker=ReferenceCompareV1(),
            shelf_references=shelf_refs,
            privacy_filter=PersonBlurFilter(),
            alert_snapshot_dir=alert_dir,
            preview_fps=args.preview_fps,
            enable_preview=args.preview_fps > 0.0,
            preview_only=args.preview_only,
            realtime_pacing=args.realtime,
            loop_file=args.loop,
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
