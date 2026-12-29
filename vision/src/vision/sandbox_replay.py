from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

import cv2
import httpx
import numpy as np
from numpy.typing import NDArray

from vision.buffer.shipper import EventShipper
from vision.buffer.sqlite_buffer import SqliteEventBuffer
from vision.config_client import BackendConfigClient
from vision.detectors.yolox_onnx import YoloxOnnxDetector
from vision.models import ShelfReferenceBundle
from vision.privacy.blur import PersonBlurFilter
from vision.shelf.reference_v1 import ReferenceCompareV1
from vision.sources.file_source import FileVideoSource
from vision.trackers.bytetrack import ByteTrackAdapter
from vision.worker import run_worker_loop

SANDBOX_STORE_NAME = "Pilot Sandbox Store"
SANDBOX_OWNER_EMAIL = "sandbox@shelfsense.local"
DEFAULT_SANDBOX_ZONES: list[dict[str, Any]] = [
    {
        "name": "Main Entrance",
        "zone_type": "entrance_line",
        "polygon_norm": [[0.15, 0.84], [0.85, 0.84]],
        "inward_vector": [0.0, -1.0],
    },
    {
        "name": "Aisle 1",
        "zone_type": "aisle",
        "polygon_norm": [[0.06, 0.42], [0.32, 0.42], [0.32, 0.76], [0.06, 0.76]],
        "inward_vector": None,
    },
    {
        "name": "Shelf A",
        "zone_type": "shelf",
        "polygon_norm": [[0.68, 0.12], [0.94, 0.12], [0.94, 0.44], [0.68, 0.44]],
        "inward_vector": None,
    },
]


def load_zones_config(path: Path) -> list[dict[str, Any]]:
    """Load sandbox zone definitions from a JSON list or {'zones': [...]} wrapper."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    zones = raw.get("zones") if isinstance(raw, dict) else raw
    if not isinstance(zones, list) or not zones:
        raise ValueError(f"Zone config must be a non-empty list: {path}")
    required = {"name", "zone_type", "polygon_norm"}
    normalized: list[dict[str, Any]] = []
    for item in zones:
        if not isinstance(item, dict) or not required.issubset(item.keys()):
            raise ValueError(f"Invalid zone entry in {path}: {item!r}")
        normalized.append(
            {
                "name": str(item["name"]),
                "zone_type": str(item["zone_type"]),
                "polygon_norm": item["polygon_norm"],
                "inward_vector": item.get("inward_vector"),
            }
        )
    if not any(z["zone_type"] == "shelf" for z in normalized):
        raise ValueError(f"Zone config must include at least one 'shelf' zone: {path}")
    return normalized


def _sync_alert_snapshots_to_docker(
    container_name: str,
    alert_snapshot_dir: Path,
    store_id: str,
) -> int:
    src_dir = alert_snapshot_dir / store_id
    if not src_dir.is_dir():
        return 0
    files = sorted(src_dir.glob("*.png"))
    if not files:
        return 0
    dest_dir = f"/data/media/alerts/{store_id}"
    subprocess.run(
        ["docker", "exec", container_name, "mkdir", "-p", dest_dir],
        check=True,
    )
    for png in files:
        subprocess.run(
            ["docker", "cp", str(png), f"{container_name}:{dest_dir}/{png.name}"],
            check=True,
        )
    return len(files)


def _load_dotenv(env_path: Path = Path(".env")) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for line in env_path.read_text(encoding="utf-8").splitlines():
        raw = line.strip()
        if not raw or raw.startswith("#") or "=" not in raw:
            continue
        k, v = raw.split("=", 1)
        values[k.strip()] = v.strip().strip('"').strip("'")
    return values


def _host_db_url(raw_url: str) -> str:
    return raw_url.replace("@postgres:5432/", "@127.0.0.1:5432/")


def apply_empty_shelf_mask(
    image_bgr: NDArray[np.uint8],
    shelf_polygon_norm: list[list[float]],
) -> NDArray[np.uint8]:
    """Replace the interior of the shelf polygon with a clean matte empty-shelf surface.

    Background outside the shelf polygon remains untouched so ORB homography alignment succeeds.
    """
    out = image_bgr.copy()
    h, w = out.shape[:2]
    pts = np.array(
        [[int(round(x * w)), int(round(y * h))] for x, y in shelf_polygon_norm],
        dtype=np.int32,
    )
    mask = np.zeros((h, w), dtype=np.uint8)
    cv2.fillPoly(mask, [pts], 255)

    empty_bg = np.full_like(out, 236)
    xs = pts[:, 0]
    ys = pts[:, 1]
    y1, y2 = int(ys.min()), int(ys.max())
    x1, x2 = int(xs.min()), int(xs.max())
    # Draw subtle horizontal empty-shelf lip rails
    for frac in (0.33, 0.66, 0.94):
        ry = int(y1 + (y2 - y1) * frac)
        cv2.line(empty_bg, (x1, ry), (x2, ry), (150, 155, 160), 2)
    out[mask > 0] = empty_bg[mask > 0]
    return out


def generate_demo_store_clip(
    path: Path,
    *,
    duration_sec: float = 45.0,
    fps: float = 10.0,
    width: int = 640,
    height: int = 360,
) -> Path:
    """Generate a synthetic textured retail-like clip (rich background features + stocked Shelf A)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(2026)
    bg = np.full((height, width, 3), 165, dtype=np.uint8)

    # Static architectural grid + textured markers outside Shelf A for reliable ORB keypoints
    for x in range(0, width, 40):
        cv2.line(bg, (x, 0), (x, height), (140, 145, 150), 1)
    for y in range(0, height, 40):
        cv2.line(bg, (0, y), (width, y), (140, 145, 150), 1)
    for _ in range(180):
        rx = int(rng.integers(8, width - 26))
        ry = int(rng.integers(8, height - 26))
        color = tuple(int(c) for c in rng.integers(35, 225, size=3))
        cv2.rectangle(bg, (rx, ry), (rx + 12, ry + 12), color, -1)

    # Vivid stocked Shelf A products inside [0.68..0.94, 0.12..0.44]
    sx1, sy1 = int(width * 0.68), int(height * 0.12)
    sx2, sy2 = int(width * 0.94), int(height * 0.44)
    cv2.rectangle(bg, (sx1, sy1), (sx2, sy2), (55, 65, 75), -1)
    palette = [(35, 130, 45), (30, 75, 190), (195, 95, 25), (155, 45, 125)]
    cols = 6
    rows = 3
    cw = max(8, (sx2 - sx1 - 14) // cols)
    ch = max(10, (sy2 - sy1 - 12) // rows)
    for r in range(rows):
        for c in range(cols):
            bx1 = sx1 + 7 + c * cw
            by1 = sy1 + 6 + r * ch
            col = palette[(r * 3 + c) % len(palette)]
            cv2.rectangle(bg, (bx1, by1), (bx1 + cw - 4, by1 + ch - 4), col, -1)
            cv2.rectangle(bg, (bx1, by1), (bx1 + cw - 4, by1 + ch - 4), (22, 22, 22), 1)

    cv2.putText(
        bg,
        "SYNTHETIC SANDBOX DEMO CLIP (NO REAL PEOPLE)",
        (12, 24),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.5,
        (15, 20, 30),
        2,
    )

    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(path), fourcc, fps, (width, height))
    if not writer.isOpened():
        raise RuntimeError(f"Failed to open VideoWriter for {path}")
    total_frames = max(1, int(round(duration_sec * fps)))
    try:
        for _ in range(total_frames):
            writer.write(bg)
    finally:
        writer.release()
    return path


def create_simulated_stockout_clip(
    src_clip: Path,
    out_clip: Path,
    shelf_polygon_norm: list[list[float]],
    *,
    min_duration_sec: float = 45.0,
    stockout_start_sec: float = 15.0,
) -> tuple[Path, NDArray[np.uint8], NDArray[np.uint8]]:
    """Build a gitignored MP4 transitioning Shelf A from stocked to empty midway without moving the camera."""
    cap = cv2.VideoCapture(str(src_clip))
    if not cap.isOpened():
        raise RuntimeError(f"Failed to open source clip: {src_clip}")
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 10.0)
        if fps <= 0.0:
            fps = 10.0
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 640)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 360)
        source_frames: list[NDArray[np.uint8]] = []
        while True:
            ok, img = cap.read()
            if not ok or img is None:
                break
            source_frames.append(img)
    finally:
        cap.release()

    if not source_frames:
        raise RuntimeError(f"No frames read from {src_clip}")

    full_ref = source_frames[0].copy()
    empty_ref = apply_empty_shelf_mask(full_ref, shelf_polygon_norm)

    total_frames = max(len(source_frames), int(round(min_duration_sec * fps)))
    stockout_idx = int(round(stockout_start_sec * fps))
    out_clip.parent.mkdir(parents=True, exist_ok=True)

    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(out_clip), fourcc, fps, (w, h))
    if not writer.isOpened():
        raise RuntimeError(f"Failed to open VideoWriter for {out_clip}")
    try:
        for i in range(total_frames):
            base = source_frames[i % len(source_frames)]
            frame = apply_empty_shelf_mask(base, shelf_polygon_norm) if i >= stockout_idx else base
            writer.write(frame)
    finally:
        writer.release()

    return out_clip, full_ref, empty_ref


def _encode_png(img_bgr: NDArray[np.uint8]) -> bytes:
    ok, buf = cv2.imencode(".png", img_bgr)
    if not ok:
        raise RuntimeError("Failed to encode PNG reference image")
    return buf.tobytes()


def _bootstrap_store_and_verify(
    *,
    db_url: str,
    password: str,
    camera_id: UUID | None = None,
) -> dict[str, Any]:
    from sqlalchemy import create_engine, func, select
    from sqlalchemy.orm import sessionmaker

    from backend.db.models import (
        Alert,
        DwellEvent,
        HourlyStoreMetric,
        HourlyZoneMetric,
        ShelfObservation,
        VisitEvent,
    )
    from backend.services.sandbox_bootstrap import ensure_pilot_sandbox_store

    engine = create_engine(db_url, pool_pre_ping=True, future=True)
    SessionMaker = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    try:
        with SessionMaker() as db:
            store, user = ensure_pilot_sandbox_store(db, password=password)
            summary: dict[str, Any] = {
                "store_id": str(store.id),
                "store_name": store.name,
                "is_demo": store.is_demo,
                "owner_email": user.email,
            }
            if camera_id is not None:
                summary["visit_events"] = int(
                    db.scalar(select(func.count(VisitEvent.id)).where(VisitEvent.camera_id == camera_id)) or 0
                )
                summary["dwell_events"] = int(
                    db.scalar(select(func.count(DwellEvent.id)).where(DwellEvent.camera_id == camera_id)) or 0
                )
                summary["shelf_observations"] = int(
                    db.scalar(select(func.count(ShelfObservation.id)).where(ShelfObservation.camera_id == camera_id)) or 0
                )
                summary["shelf_states"] = dict(
                    db.execute(
                        select(ShelfObservation.state, func.count(ShelfObservation.id))
                        .where(ShelfObservation.camera_id == camera_id)
                        .group_by(ShelfObservation.state)
                    ).all()
                )
                summary["hourly_store_rows"] = int(
                    db.scalar(select(func.count(HourlyStoreMetric.id)).where(HourlyStoreMetric.store_id == store.id)) or 0
                )
                summary["hourly_zone_rows"] = int(
                    db.scalar(select(func.count(HourlyZoneMetric.id)).where(HourlyZoneMetric.store_id == store.id)) or 0
                )
                summary["alerts"] = [
                    {"alert_type": a.alert_type, "severity": a.severity, "status": a.status}
                    for a in db.execute(select(Alert).where(Alert.camera_id == camera_id)).scalars()
                ]
                dup_visits = (
                    db.execute(
                        select(VisitEvent.event_id)
                        .where(VisitEvent.camera_id == camera_id)
                        .group_by(VisitEvent.event_id)
                        .having(func.count(VisitEvent.id) > 1)
                    ).all()
                )
                dup_obs = (
                    db.execute(
                        select(ShelfObservation.event_id)
                        .where(ShelfObservation.camera_id == camera_id)
                        .group_by(ShelfObservation.event_id)
                        .having(func.count(ShelfObservation.id) > 1)
                    ).all()
                )
                summary["duplicate_event_ids"] = len(dup_visits) + len(dup_obs)
            return summary
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Bootstrap non-demo Pilot Sandbox Store, generate simulated stockout clip, and replay into live stack."
    )
    parser.add_argument("--clip", type=Path, default=None, help="Path to local MP4 clip inside local_clips/")
    parser.add_argument("--generate-demo-clip", action="store_true", help="Generate a temporary textured demo MP4 clip")
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    parser.add_argument("--model-path", type=Path, default=Path("models/yolox_tiny.onnx"))
    parser.add_argument("--intra-op-threads", type=int, default=4)
    parser.add_argument("--person-fps", type=float, default=6.0)
    parser.add_argument("--shelf-interval-sec", type=int, default=10)
    parser.add_argument("--min-duration-sec", type=float, default=45.0)
    parser.add_argument("--stockout-start-sec", type=float, default=15.0)
    parser.add_argument("--zones-json", type=Path, default=None, help="Optional JSON file overriding sandbox zones")
    parser.add_argument(
        "--alert-snapshot-dir",
        type=Path,
        default=None,
        help="Optional directory to write person-blurred alert verification crops",
    )
    parser.add_argument(
        "--sync-docker-backend",
        type=str,
        default=None,
        help="Optional Docker backend container name to copy blurred alert PNGs into /data/media/alerts/",
    )
    parser.add_argument(
        "--clean-stale-cameras",
        action="store_true",
        help="Delete leftover 'Sandbox: _temp_sandbox_demo' camera from Pilot Sandbox Store before replay",
    )
    parser.add_argument("--cleanup-demo-clip", action="store_true", help="Remove generated demo/stockout MP4s after replay")
    args = parser.parse_args(argv)

    if args.clip is None and not args.generate_demo_clip:
        parser.error("Provide --clip local_clips/<name>.mp4 or --generate-demo-clip")

    dotenv = _load_dotenv()
    ingest_key = os.environ.get("INGEST_API_KEY") or dotenv.get("INGEST_API_KEY", "")
    if not ingest_key:
        raise SystemExit("INGEST_API_KEY must be set in environment or .env")

    raw_db_url = os.environ.get("DATABASE_URL") or dotenv.get("DATABASE_URL", "")
    if not raw_db_url:
        raise SystemExit("DATABASE_URL must be set in environment or .env")
    db_url = _host_db_url(raw_db_url)
    sandbox_password = (
        os.environ.get("PILOT_SANDBOX_OWNER_PASSWORD")
        or dotenv.get("PILOT_SANDBOX_OWNER_PASSWORD")
        or "SandboxOwner!2026"
    )

    local_clips_dir = Path("local_clips")
    local_clips_dir.mkdir(parents=True, exist_ok=True)
    generated_paths: list[Path] = []

    if args.generate_demo_clip:
        src_clip = local_clips_dir / "_temp_sandbox_demo.mp4"
        generate_demo_store_clip(src_clip, duration_sec=args.min_duration_sec, fps=10.0)
        generated_paths.append(src_clip)
    else:
        src_clip = args.clip
        assert src_clip is not None
        if not src_clip.is_file():
            raise SystemExit(f"Clip not found: {src_clip}")

    zone_specs = load_zones_config(args.zones_json) if args.zones_json is not None else DEFAULT_SANDBOX_ZONES

    stem = src_clip.stem
    stockout_clip = local_clips_dir / f"{stem}_simulated_stockout.mp4"
    shelf_poly = next(z["polygon_norm"] for z in zone_specs if z["zone_type"] == "shelf")
    stockout_clip, full_ref_bgr, empty_ref_bgr = create_simulated_stockout_clip(
        src_clip,
        stockout_clip,
        shelf_poly,
        min_duration_sec=args.min_duration_sec,
        stockout_start_sec=args.stockout_start_sec,
    )
    if args.cleanup_demo_clip:
        generated_paths.append(stockout_clip)

    try:
        # 1. Idempotently ensure dedicated non-demo Pilot Sandbox Store + owner
        boot = _bootstrap_store_and_verify(db_url=db_url, password=sandbox_password)
        print(f"Store ready: {boot['store_name']} (id={boot['store_id']}, is_demo={boot['is_demo']})")

        # 2. Authenticate via live FastAPI and register camera + blurred snapshot + zones + references
        http = httpx.Client(base_url=args.api_url.rstrip("/"), timeout=30.0)
        try:
            r_login = http.post(
                "/api/v1/auth/login",
                json={"email": SANDBOX_OWNER_EMAIL, "password": sandbox_password},
            )
            r_login.raise_for_status()

            cam_name = f"Sandbox: {stem}"
            source_ref = f"/app/local_clips/{stockout_clip.name}"
            cams = http.get("/api/v1/cameras").json()
            if args.clean_stale_cameras:
                for stale in cams:
                    if stale["name"].startswith("Sandbox: _temp_"):
                        r_del = http.delete(f"/api/v1/cameras/{stale['id']}")
                        r_del.raise_for_status()
                cams = http.get("/api/v1/cameras").json()

            existing_cam = next((c for c in cams if c["name"] == cam_name), None)
            if existing_cam is None:
                r_cam = http.post(
                    "/api/v1/cameras",
                    json={
                        "name": cam_name,
                        "source_type": "file",
                        "source_ref": source_ref,
                        "target_person_fps": args.person_fps,
                        "shelf_check_interval_sec": args.shelf_interval_sec,
                    },
                )
                r_cam.raise_for_status()
                cam_id = UUID(r_cam.json()["id"])
            else:
                cam_id = UUID(existing_cam["id"])
                r_upd = http.patch(
                    f"/api/v1/cameras/{cam_id}",
                    json={
                        "source_ref": source_ref,
                        "target_person_fps": args.person_fps,
                        "shelf_check_interval_sec": args.shelf_interval_sec,
                    },
                )
                r_upd.raise_for_status()

            # Trigger fail-closed ONNX person-blurred snapshot from /app/local_clips/...
            r_snap = http.post(f"/api/v1/cameras/{cam_id}/snapshot")
            r_snap.raise_for_status()
            print(f"Snapshot captured (status={r_snap.status_code}, blurred_persons={r_snap.json()['blurred_person_count']})")

            # Ensure zones exist and match configured normalized coordinates
            existing_zones = http.get(f"/api/v1/zones?camera_id={cam_id}").json()
            by_name = {z["name"]: z for z in existing_zones}
            zone_ids: dict[str, str] = {}
            for spec in zone_specs:
                if spec["name"] in by_name:
                    zid = by_name[spec["name"]]["id"]
                    r_pz = http.patch(
                        f"/api/v1/zones/{zid}",
                        json={
                            "polygon_norm": spec["polygon_norm"],
                            "inward_vector": spec["inward_vector"],
                        },
                    )
                    r_pz.raise_for_status()
                    zone_ids[spec["name"]] = zid
                else:
                    r_z = http.post(
                        "/api/v1/zones",
                        json={
                            "camera_id": str(cam_id),
                            "name": spec["name"],
                            "zone_type": spec["zone_type"],
                            "polygon_norm": spec["polygon_norm"],
                            "inward_vector": spec["inward_vector"],
                        },
                    )
                    r_z.raise_for_status()
                    zone_ids[spec["name"]] = r_z.json()["id"]

            shelf_zone_name = next(z["name"] for z in zone_specs if z["zone_type"] == "shelf")
            shelf_zone_id = zone_ids[shelf_zone_name]

            # Ensure sample SKU linked as primary on Shelf A
            products = http.get("/api/v1/products").json()
            prod = next((p for p in products if p["sku"] == "SKU-SANDBOX-01"), None)
            if prod is None:
                r_p = http.post(
                    "/api/v1/products",
                    json={"sku": "SKU-SANDBOX-01", "name": "Sandbox Test SKU", "category": "General"},
                )
                r_p.raise_for_status()
                prod = r_p.json()
            http.post(
                f"/api/v1/zones/{shelf_zone_id}/products",
                json={"product_id": prod["id"], "is_primary": True},
            )

            # Upload full & empty references through fail-closed backend ONNX person blurring
            r_full = http.post(
                f"/api/v1/zones/{shelf_zone_id}/references",
                data={"reference_type": "full"},
                files={"file": ("full.png", _encode_png(full_ref_bgr), "image/png")},
            )
            r_full.raise_for_status()
            r_empty = http.post(
                f"/api/v1/zones/{shelf_zone_id}/references",
                data={"reference_type": "empty"},
                files={"file": ("empty.png", _encode_png(empty_ref_bgr), "image/png")},
            )
            r_empty.raise_for_status()
            print(f"Shelf references uploaded (full={r_full.status_code}, empty={r_empty.status_code})")

            # 3. Run worker loop directly against local stockout_clip into live FastAPI ingest
            with tempfile.TemporaryDirectory(prefix="shelfsense_sandbox_buf_") as tmpdir:
                buf_path = Path(tmpdir) / "events.db"
                client = BackendConfigClient(api_url=args.api_url, ingest_api_key=ingest_key)
                event_buffer = SqliteEventBuffer(buf_path)
                shipper = EventShipper(buffer=event_buffer, api_url=args.api_url, ingest_api_key=ingest_key)
                try:
                    cfg = client.fetch_camera_config(cam_id)
                    source = FileVideoSource(
                        path=stockout_clip,
                        clip_start_utc=datetime.now(tz=timezone.utc),
                        target_person_fps=cfg.target_person_fps,
                    )
                    detector = YoloxOnnxDetector(
                        model_path=args.model_path,
                        input_size=None,
                        intra_op_num_threads=args.intra_op_threads,
                        inter_op_num_threads=1,
                    )
                    refs_bundle = {
                        UUID(shelf_zone_id): ShelfReferenceBundle(
                            zone_id=UUID(shelf_zone_id),
                            full_image_bgr=full_ref_bgr,
                            empty_image_bgr=empty_ref_bgr,
                        )
                    }
                    metrics = run_worker_loop(
                        config=cfg,
                        source=source,
                        detector=detector,
                        tracker=ByteTrackAdapter(),
                        client=client,
                        heartbeat_every_frames=12,
                        event_buffer=event_buffer,
                        shipper=shipper,
                        shelf_checker=ReferenceCompareV1(),
                        shelf_references=refs_bundle,
                        privacy_filter=PersonBlurFilter(),
                        alert_snapshot_dir=args.alert_snapshot_dir,
                    )
                    print(
                        f"Worker replay complete: fps={metrics.processing_fps:.2f} "
                        f"p50={metrics.inference_ms_p50:.1f}ms rss={metrics.memory_rss_mb:.1f}MB "
                        f"pending={metrics.buffer_pending_count}"
                    )
                finally:
                    shipper.close()
                    event_buffer.close()
                    client.close()

            if args.alert_snapshot_dir is not None and args.sync_docker_backend:
                synced = _sync_alert_snapshots_to_docker(
                    args.sync_docker_backend,
                    args.alert_snapshot_dir,
                    boot["store_id"],
                )
                print(f"Synced {synced} blurred alert snapshot(s) to {args.sync_docker_backend}:/data/media/alerts/{boot['store_id']}/")

            # 4. Verify Postgres rows & open alert via API
            verify = _bootstrap_store_and_verify(db_url=db_url, password=sandbox_password, camera_id=cam_id)
            open_alerts = http.get("/api/v1/alerts?status=open").json()
            print("DB verification:", verify)
            print("API open alerts:", len(open_alerts))
            assert verify["duplicate_event_ids"] == 0, f"Duplicate event_ids found: {verify['duplicate_event_ids']}"
            assert verify["shelf_observations"] >= 4, f"Expected >=4 shelf observations, got {verify['shelf_observations']}"
            assert any(a["alert_type"] == "shelf_empty" for a in verify["alerts"]), (
                f"Expected shelf_empty alert, got {verify['alerts']}"
            )
            print("")
            print("Inspect live results in browser:")
            print("  URL:   http://localhost:5173")
            print(f"  Store: {SANDBOX_STORE_NAME} (is_demo = false)")
            print(f"  Email: {SANDBOX_OWNER_EMAIL}")
            print("  Pass:  PILOT_SANDBOX_OWNER_PASSWORD in .env (or default local sandbox password)")
        finally:
            http.close()
    finally:
        if args.cleanup_demo_clip:
            for p in generated_paths:
                p.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
