from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import numpy as np
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import sessionmaker

from backend.config import get_settings
from backend.db.models import (
    Camera,
    DwellEvent,
    HourlyStoreMetric,
    HourlyZoneMetric,
    Store,
    VisitEvent,
    Zone,
)
from backend.db.session import get_engine
from backend.main import create_app
from vision.buffer.shipper import EventShipper
from vision.buffer.sqlite_buffer import SqliteEventBuffer
from vision.config_client import WorkerCameraConfig
from vision.models import (
    Detection,
    Frame,
    NormalizedBBox,
    NormalizedPoint,
    SourceType,
    Track,
    VideoSourceStats,
    ZoneConfig,
)
from vision.worker import run_worker_loop

REPO_ROOT = Path(__file__).resolve().parents[2]


class _ListSource:
    def __init__(self, frames: list[Frame]) -> None:
        self._frames = frames
        self._idx = 0
        self._open = False

    @property
    def source_type(self) -> SourceType:
        return "file"

    @property
    def native_fps(self) -> float:
        return 2.0

    @property
    def is_connected(self) -> bool:
        return self._open

    def open(self) -> None:
        self._open = True

    def read(self) -> Frame | None:
        if not self._open or self._idx >= len(self._frames):
            return None
        f = self._frames[self._idx]
        self._idx += 1
        return f

    def stats(self) -> VideoSourceStats:
        return VideoSourceStats(
            frames_read=self._idx,
            frames_dropped=0,
            reconnect_attempts=0,
            last_frame_age_sec=0.0,
            source_clock_type="video_pts",
        )

    def close(self) -> None:
        self._open = False


class _ZeroDetector:
    @property
    def name(self) -> str:
        return "m3_zero_detector"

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


class _ScriptedTracker:
    def __init__(self, scripted: list[list[Track]]) -> None:
        self._scripted = scripted
        self._idx = 0

    def update(self, detections: list[Detection], frame_ts_ms: int, frame_index: int) -> list[Track]:
        if self._idx < len(self._scripted):
            out = self._scripted[self._idx]
            self._idx += 1
            return out
        return []

    def reset(self) -> None:
        self._idx = 0


class _OfflineHeartbeatClient:
    def send_heartbeat(self, metrics, status: str = "online") -> dict:
        raise httpx.ConnectError("backend unreachable during outage")


def _track(track_id: int, sid: UUID, cx: float, by: float) -> Track:
    return Track(
        track_id=track_id,
        track_session_id=sid,
        bbox_norm=NormalizedBBox(max(0.0, cx - 0.04), max(0.0, by - 0.2), min(1.0, cx + 0.04), by),
        floor_point=NormalizedPoint(cx, by),
        confidence=0.95,
        state="active",
        age_frames=1,
        hits=1,
    )


def _setup_clean_db() -> str:
    env_file = REPO_ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())
    user = os.environ.get("POSTGRES_USER", "shelfsense")
    pwd = os.environ.get("POSTGRES_PASSWORD", "")
    url = f"postgresql+pg8000://{user}:{pwd}@127.0.0.1:5432/shelfsense_test"
    os.environ["DATABASE_URL"] = url
    get_settings.cache_clear()
    get_engine.cache_clear()

    cfg = Config(str(REPO_ROOT / "backend" / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "backend" / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")

    engine = create_engine(url, future=True)
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE user_session, promotion_suggestion, sales_line, sales_transaction, "
                "sales_import_batch, alert, shelf_observation, dwell_event, visit_event, "
                "shelf_reference, zone_product, product, zone, camera, hourly_zone_metric, "
                'hourly_store_metric, "user", store RESTART IDENTITY CASCADE'
            )
        )
    engine.dispose()
    return url


def _build_scenario_frames_and_tracks(
    t0: datetime,
) -> tuple[list[Frame], list[list[Track]]]:
    """Produce 10 inward entrance crossings and 5 stitched shelf dwells (step=500ms)."""
    step_ms = 500
    scripted: list[list[Track]] = []

    # Part A: 10 distinct visitors crossing y=0.25 -> y=0.45 across entrance line y=0.35.
    # Stay clear of shelf polygon (y in [0.55, 0.90]).
    for i in range(10):
        sid = uuid4()
        cx = 0.2 + (i % 5) * 0.15
        scripted.append([_track(100 + i, sid, cx, 0.25)])
        scripted.append([_track(100 + i, sid, cx, 0.45)])

    # Part B: 5 stitched shelf dwells sequentially inside y in [0.55, 0.90].
    # Each dwell: present 2 frames (1.0s? No, use 4 frames=1.5s), missing 2 frames (enters pending_stitch),
    # reappear 1.5s after last_seen with NEW track_id 0.04 away, stay 6 frames (2.5s) -> total ~5.5s >= 3.0s,
    # then absent 6 frames (3.0s > 2.5s stitch_window) so it finalizes cleanly before next dwell.
    base_id = 500
    for d in range(5):
        sid_a = uuid4()
        sid_b = uuid4()
        cx = 0.3 + d * 0.1
        id_a = base_id + d * 10
        id_b = base_id + d * 10 + 1
        # Segment A: 4 frames (t+0, +500, +1000, +1500)
        for _ in range(4):
            scripted.append([_track(id_a, sid_a, cx, 0.70)])
        # Brief occlusion: 2 frames missing (+2000, +2500 -> pending_stitch, last_seen=+1500)
        scripted.append([])
        scripted.append([])
        # Segment B: reappear at +3000 (gap=1.5s <= 2.5s), dx=0.04 <= 0.06, stay 6 frames (+3000..+5500)
        for _ in range(6):
            scripted.append([_track(id_b, sid_b, cx + 0.04, 0.70)])
        # Exit gap: 7 empty frames (+6000..+9000) -> expires pending_stitch cleanly
        for _ in range(7):
            scripted.append([])

    frames = [
        Frame(
            frame_index=idx,
            timestamp_utc=t0 + timedelta(milliseconds=idx * step_ms),
            pts_ms=idx * step_ms,
            width=64,
            height=64,
            image_bgr=np.zeros((64, 64, 3), dtype=np.uint8),
            source_clock_type="video_pts",
        )
        for idx in range(len(scripted))
    ]
    return frames, scripted


def test_offline_sqlite_wal_buffering_recovery_and_idempotent_replay(tmp_path: Path) -> None:
    url = _setup_clean_db()
    engine = create_engine(url, future=True)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    try:
        with SessionLocal() as db:
            store = Store(
                id=uuid4(),
                name="M3 Outage Market",
                timezone="Europe/Belgrade",
                open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []},
                is_demo=False,
            )
            db.add(store)
            db.flush()
            cam = Camera(
                id=uuid4(),
                store_id=store.id,
                name="Main Cam",
                source_type="file",
                source_ref="outage_test.mp4",
                status="online",
            )
            db.add(cam)
            db.flush()
            entrance = Zone(
                id=uuid4(),
                store_id=store.id,
                camera_id=cam.id,
                name="Entrance Line",
                zone_type="entrance_line",
                polygon_norm=[[0.1, 0.35], [0.9, 0.35]],
                inward_vector=[0.0, 1.0],
            )
            shelf = Zone(
                id=uuid4(),
                store_id=store.id,
                camera_id=cam.id,
                name="Promo Shelf",
                zone_type="shelf",
                polygon_norm=[[0.15, 0.55], [0.85, 0.55], [0.85, 0.90], [0.15, 0.90]],
            )
            db.add_all([entrance, shelf])
            db.commit()
            store_id, cam_id, ent_id, shelf_id = store.id, cam.id, entrance.id, shelf.id

        wcfg = WorkerCameraConfig(
            camera_id=cam_id,
            store_id=store_id,
            name="Main Cam",
            source_type="file",
            source_ref="outage_test.mp4",
            credentials_env_key=None,
            target_person_fps=2.0,
            shelf_check_interval_sec=45,
            dwell_stop_sec=3.0,
            dwell_engaged_sec=15.0,
            save_blurred_alert_snapshots=True,
            zones=(
                ZoneConfig(
                    zone_id=ent_id,
                    camera_id=cam_id,
                    name="Entrance Line",
                    zone_type="entrance_line",
                    polygon_norm=(NormalizedPoint(0.1, 0.35), NormalizedPoint(0.9, 0.35)),
                    inward_vector=(0.0, 1.0),
                ),
                ZoneConfig(
                    zone_id=shelf_id,
                    camera_id=cam_id,
                    name="Promo Shelf",
                    zone_type="shelf",
                    polygon_norm=(
                        NormalizedPoint(0.15, 0.55),
                        NormalizedPoint(0.85, 0.55),
                        NormalizedPoint(0.85, 0.90),
                        NormalizedPoint(0.15, 0.90),
                    ),
                ),
            ),
        )

        # Phase 1: API outage (503 Service Unavailable + unreachable heartbeat)
        db_path = tmp_path / "outage_buffer.db"
        buf = SqliteEventBuffer(db_path)
        assert buf.journal_mode() == "wal"

        outage_client = httpx.Client(
            transport=httpx.MockTransport(lambda _req: httpx.Response(503, json={"detail": "down"}))
        )
        outage_shipper = EventShipper(
            buffer=buf,
            api_url="http://backend.local",
            ingest_api_key=get_settings().ingest_api_key,
            client=outage_client,
        )
        t0 = datetime(2026, 12, 29, 9, 0, 0, tzinfo=timezone.utc)
        frames, scripted = _build_scenario_frames_and_tracks(t0)

        run_worker_loop(
            config=wcfg,
            source=_ListSource(frames),
            detector=_ZeroDetector(),
            tracker=_ScriptedTracker(scripted),
            client=_OfflineHeartbeatClient(),  # type: ignore[arg-type]
            heartbeat_every_frames=10,
            event_buffer=buf,
            shipper=outage_shipper,
        )

        assert buf.pending_count() == 15
        snapshot_envelopes = buf.dequeue_batch(limit=100)
        assert len(snapshot_envelopes) == 15
        outage_shipper.close()
        outage_client.close()
        buf.close()

        with SessionLocal() as db:
            assert db.scalar(select(func.count()).select_from(VisitEvent)) == 0
            assert db.scalar(select(func.count()).select_from(DwellEvent)) == 0

        # Phase 2: Re-open durable SQLite WAL buffer and drain to live FastAPI backend
        app = create_app()
        api_client = TestClient(app)
        reopened = SqliteEventBuffer(db_path)
        assert reopened.pending_count() == 15
        live_shipper = EventShipper(
            buffer=reopened,
            api_url="http://testserver",
            ingest_api_key=get_settings().ingest_api_key,
            batch_size=100,
            client=api_client,  # type: ignore[arg-type]
        )
        res_drain = live_shipper.drain(stop_on_error=True)
        assert res_drain.acked_count == 15
        assert res_drain.duplicate_count == 0
        assert res_drain.rejected_count == 0
        assert reopened.pending_count() == 0

        with SessionLocal() as db:
            assert db.scalar(select(func.count()).select_from(VisitEvent)) == 10
            dwells = db.execute(select(DwellEvent)).scalars().all()
            assert len(dwells) == 5
            assert all(d.stitched_segments == 2 for d in dwells)
            assert all(d.is_stop is True for d in dwells)

            sm = db.execute(select(HourlyStoreMetric).where(HourlyStoreMetric.store_id == store_id)).scalar_one()
            assert sm.visits_inward == 10
            zm = db.execute(select(HourlyZoneMetric).where(HourlyZoneMetric.zone_id == shelf_id)).scalar_one()
            assert zm.stops_count == 5

        # Phase 3: Replay exact same 15 envelopes -> zero duplicates or double increments
        for env in snapshot_envelopes:
            reopened.enqueue(env)
        assert reopened.pending_count() == 15
        res_replay = live_shipper.drain(stop_on_error=True)
        assert res_replay.acked_count == 15
        assert res_replay.duplicate_count == 15
        assert res_replay.rejected_count == 0
        assert reopened.pending_count() == 0

        with SessionLocal() as db:
            assert db.scalar(select(func.count()).select_from(VisitEvent)) == 10
            assert db.scalar(select(func.count()).select_from(DwellEvent)) == 5
            sm2 = db.execute(select(HourlyStoreMetric).where(HourlyStoreMetric.store_id == store_id)).scalar_one()
            assert sm2.visits_inward == 10
            zm2 = db.execute(select(HourlyZoneMetric).where(HourlyZoneMetric.zone_id == shelf_id)).scalar_one()
            assert zm2.stops_count == 5

        live_shipper.close()
        reopened.close()
    finally:
        engine.dispose()
        get_settings.cache_clear()
        get_engine.cache_clear()
