from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import numpy as np
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend.auth.security import hash_password
from backend.config import get_settings
from backend.db.models import Store, User
from backend.db.session import get_engine
from backend.main import create_app
from vision.config_client import BackendConfigClient
from vision.models import Frame, SourceType, VideoSourceStats
from vision.trackers.bytetrack import ByteTrackAdapter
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
        return 30.0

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
        return "integration_zero_detector"

    @property
    def license_id(self) -> str:
        return "MIT-test-fake"

    @property
    def execution_provider(self) -> str:
        return "CPUExecutionProvider"

    def warmup(self) -> None:
        return None

    def detect(self, frame: Frame) -> list:
        return []

    def close(self) -> None:
        return None


def _setup_test_env(tmp_path: Path) -> str:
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
    os.environ["MEDIA_ROOT"] = str(tmp_path)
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


def test_m2_end_to_end_setup_blurred_snapshot_worker_config_and_heartbeat(tmp_path: Path) -> None:
    url = _setup_test_env(tmp_path)
    engine = create_engine(url, future=True)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    try:
        with SessionLocal() as db:
            store = Store(
                id=uuid4(),
                name="M2 Integration Market",
                timezone="Europe/Belgrade",
                open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []},
                is_demo=True,
            )
            db.add(store)
            db.flush()
            owner = User(
                id=uuid4(),
                store_id=store.id,
                email="m2owner@test.local",
                password_hash=hash_password("M2Owner!2026"),
                role="owner",
                is_active=True,
            )
            db.add(owner)
            db.commit()

        app = create_app()
        client = TestClient(app)
        assert client.post("/api/v1/auth/login", json={"email": "m2owner@test.local", "password": "M2Owner!2026"}).status_code == 200

        # 1. Create camera (demo file source)
        cam = client.post(
            "/api/v1/cameras",
            json={"name": "Front Demo Cam", "source_type": "file", "source_ref": "missing_demo.mp4"},
        )
        assert cam.status_code == 201
        cam_id = cam.json()["id"]

        # 2. Capture synthetic blurred snapshot & fetch it back
        snap = client.post(f"/api/v1/cameras/{cam_id}/snapshot")
        assert snap.status_code == 200
        assert snap.json()["is_synthetic_frame"] is True
        assert client.get(snap.json()["snapshot_url"]).status_code == 200

        # 3. Create entrance line + shelf polygon + link primary product
        ent = client.post(
            "/api/v1/zones",
            json={
                "camera_id": cam_id,
                "name": "Entrance Line",
                "zone_type": "entrance_line",
                "polygon_norm": [[0.1, 0.6], [0.9, 0.6]],
                "inward_vector": [0.0, 1.0],
            },
        )
        assert ent.status_code == 201
        shelf = client.post(
            "/api/v1/zones",
            json={
                "camera_id": cam_id,
                "name": "Bay A Shelf",
                "zone_type": "shelf",
                "polygon_norm": [[0.1, 0.2], [0.4, 0.2], [0.4, 0.5], [0.1, 0.5]],
            },
        )
        assert shelf.status_code == 201
        prod = client.post("/api/v1/products", json={"sku": "SKU-M2", "name": "Espresso", "category": "Coffee"})
        assert prod.status_code == 201
        linked = client.put(
            f"/api/v1/zones/{shelf.json()['id']}/products",
            json=[{"product_id": prod.json()["id"], "is_primary": True}],
        )
        assert linked.status_code == 200
        assert linked.json()["products"][0]["is_primary"] is True

        # 4. Vision worker fetches /config & posts heartbeat via BackendConfigClient
        worker_client = BackendConfigClient(
            api_url="http://testserver",
            ingest_api_key=get_settings().ingest_api_key,
            client=client,  # type: ignore[arg-type]
        )
        wcfg = worker_client.fetch_camera_config(cam_id)
        assert len(wcfg.zones) == 2

        now = datetime.now(tz=timezone.utc)
        frames = [
            Frame(
                frame_index=i,
                timestamp_utc=now,
                pts_ms=i * 167,
                width=64,
                height=64,
                image_bgr=np.zeros((64, 64, 3), dtype=np.uint8),
                source_clock_type="video_pts",
            )
            for i in range(4)
        ]
        metrics = run_worker_loop(
            config=wcfg,
            source=_ListSource(frames),
            detector=_ZeroDetector(),
            tracker=ByteTrackAdapter(),
            client=worker_client,
            heartbeat_every_frames=2,
        )
        assert metrics.processing_fps > 0.0

        # 5. Authenticated /health/details reports camera online with live telemetry
        details = client.get("/api/v1/health/details")
        assert details.status_code == 200
        cam_entry = details.json()["cameras"][0]
        assert cam_entry["status"] == "online"
        assert cam_entry["telemetry"]["processing_fps"] > 0.0
    finally:
        engine.dispose()
        get_settings.cache_clear()
        get_engine.cache_clear()
