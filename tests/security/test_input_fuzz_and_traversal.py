from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import sessionmaker

from backend.auth.security import hash_password
from backend.config import get_settings
from backend.db.models import Alert, Camera, Product, PromotionSuggestion, Store, User, VisitEvent, Zone
from backend.db.session import get_engine
from backend.main import create_app
from backend.services.analytics_queries import escape_csv_cell

REPO_ROOT = Path(__file__).resolve().parents[2]
TRACE_NEEDLES = ("Traceback (most recent call last)", "sqlalchemy.", 'File "/app/', "pg8000.exceptions")


def _load_env_defaults() -> None:
    env_file = REPO_ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


@pytest.fixture()
def fuzz_env(tmp_path: Path, monkeypatch):
    _load_env_defaults()
    user = os.environ.get("POSTGRES_USER", "shelfsense")
    pwd = os.environ.get("POSTGRES_PASSWORD", "ShelfSenseLocalDb2026")
    host = os.environ.get("POSTGRES_HOST", "127.0.0.1")
    port = os.environ.get("POSTGRES_PORT", "5432")
    url = f"postgresql+pg8000://{user}:{pwd}@{host}:{port}/shelfsense_test"
    os.environ["DATABASE_URL"] = url
    os.environ["ASYNC_DATABASE_URL"] = f"postgresql+asyncpg://{user}:{pwd}@{host}:{port}/shelfsense_test"
    media_root = tmp_path / "media"
    media_root.mkdir()
    monkeypatch.setenv("MEDIA_ROOT", str(media_root))
    from backend.auth.rate_limit import login_rate_limiter, session_revocation_registry

    login_rate_limiter.reset()
    session_revocation_registry.reset()
    get_settings.cache_clear()
    get_engine.cache_clear()

    cfg = Config(str(REPO_ROOT / "backend" / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "backend" / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")

    engine = create_engine(url, future=True)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    now = datetime.now(tz=timezone.utc)
    with SessionLocal() as db:
        table_names = [
            "user_session",
            "promotion_suggestion",
            "sales_line",
            "sales_transaction",
            "sales_import_batch",
            "alert",
            "shelf_observation",
            "dwell_event",
            "visit_event",
            "shelf_hysteresis_state",
            "shelf_reference",
            "zone_product",
            "product",
            "zone",
            "camera",
            "hourly_zone_metric",
            "hourly_store_metric",
            '"user"',
            "store",
        ]
        db.execute(text(f"TRUNCATE TABLE {', '.join(table_names)} RESTART IDENTITY CASCADE"))
        st = Store(name="Fuzz Store", timezone="Europe/Belgrade", is_demo=False)
        db.add(st)
        db.flush()
        owner = User(store_id=st.id, email="fuzz@store.local", password_hash=hash_password("FuzzPass!2026"), role="owner")
        cam = Camera(store_id=st.id, name="Cam Fuzz", source_type="file", source_ref="local_clips/f.mp4")
        db.add_all([owner, cam])
        db.flush()
        door = Zone(
            store_id=st.id,
            camera_id=cam.id,
            name="Door",
            zone_type="entrance_line",
            polygon_norm=[[0.1, 0.8], [0.9, 0.8]],
            inward_vector=[0.0, -1.0],
        )
        prod = Product(store_id=st.id, sku="SKU-FUZZ", name="=1+1 Formula", category="Cat")
        db.add_all([door, prod])
        db.flush()
        alert = Alert(
            store_id=st.id,
            camera_id=cam.id,
            zone_id=None,
            alert_type="camera_offline",
            severity="warning",
            status="open",
            opened_at_utc=now,
            last_confirmed_at_utc=now,
        )
        promo = PromotionSuggestion(
            store_id=st.id,
            zone_id=None,
            product_id=prod.id,
            rule_code="QUIET_HOURS_OFFER",
            status="pending",
            title="Promo Race",
            recommendation_text="Test",
            window_start_utc=now - timedelta(days=7),
            window_end_utc=now,
            sample_size_json={},
            evidence_json={"observed_metrics": {}, "thresholds": {}},
            comparison_disclaimer="Directional only",
        )
        db.add_all([alert, promo])
        db.commit()
        yield {
            "url": url,
            "store_id": str(st.id),
            "cam_id": str(cam.id),
            "door_id": str(door.id),
            "alert_id": str(alert.id),
            "promo_id": str(promo.id),
            "email": owner.email,
            "password": "FuzzPass!2026",
            "ingest_key": get_settings().ingest_api_key,
        }
    engine.dispose()


def _assert_clean_error(resp, *, secret: str = "") -> None:
    assert resp.status_code < 500, f"Unexpected 5xx: {resp.status_code} {resp.request.method} {resp.url} -> {resp.text[:200]}"
    for needle in TRACE_NEEDLES:
        assert needle not in resp.text, f"Stack trace leaked ({needle}) on {resp.url}"
    if secret:
        assert secret not in resp.text, f"Secret leaked in response on {resp.url}"


def test_traversal_invalid_uuid_rtsp_secret_and_polygon_fuzz(fuzz_env: dict[str, str]) -> None:
    app = create_app()
    secret_pw = "SUPER_SECRET_RTSP_PW_999"
    with TestClient(app) as c:
        c.post("/api/v1/auth/login", json={"email": fuzz_env["email"], "password": fuzz_env["password"]}).raise_for_status()

        # Path traversal, null bytes, invalid bucket
        for path in (
            "/api/v1/media/snapshots/..%2f..%2fetc%2fpasswd",
            "/api/v1/media/snapshots/%2e%2e%2fsecret.png",
            "/api/v1/media/snapshots/file%00.png",
            "/api/v1/media/../../etc/passwd",
            "/api/v1/media/unknown_bucket/file.png",
        ):
            r = c.get(path)
            assert r.status_code in (400, 404, 422), f"{path} -> {r.status_code}"
            _assert_clean_error(r)

        # Invalid UUIDs -> 422
        for path in (
            "/api/v1/cameras/not-a-uuid",
            "/api/v1/zones/not-a-uuid",
            "/api/v1/alerts/not-a-uuid",
        ):
            r = c.request("PATCH" if "alerts" in path else "GET", path, json={"action": "acknowledge"} if "alerts" in path else None)
            assert r.status_code in (404, 405, 422)
            _assert_clean_error(r)

        # Oversized JSON payload -> 4xx (never 500)
        r_big = c.post(
            "/api/v1/cameras",
            json={"name": "A" * 200_000, "source_type": "file", "source_ref": "local_clips/x.mp4"},
        )
        assert r_big.status_code == 422
        _assert_clean_error(r_big)

        # Plaintext RTSP credentials rejected without echoing secret
        r_rtsp = c.post(
            "/api/v1/cameras",
            json={"name": "Bad RTSP", "source_type": "rtsp", "source_ref": f"rtsp://admin:{secret_pw}@10.0.0.1/stream"},
        )
        assert r_rtsp.status_code == 422
        _assert_clean_error(r_rtsp, secret=secret_pw)

        # Out-of-range, NaN, Infinity, -Infinity in polygon_norm & inward_vector
        bad_geometries = [
            {"polygon_norm": [[-0.1, 0.5], [0.5, 0.5]], "inward_vector": [0.0, -1.0]},
            {"polygon_norm": [[0.1, 0.5], [1.2, 0.5]], "inward_vector": [0.0, -1.0]},
            {"polygon_norm": [[0.1, 0.5], [0.9, 0.5]], "inward_vector": [0.0, 0.0]},
            {"polygon_norm": [[0.1, 0.5], [0.9, 0.5]], "inward_vector": [1e309, 0.0]},
            {"polygon_norm": [[0.1, 0.5], [0.9, 0.5]], "inward_vector": [-1e309, 0.0]},
        ]
        for geom in bad_geometries:
            body = '{"camera_id":"%s","name":"Z","zone_type":"entrance_line","polygon_norm":%s,"inward_vector":%s}' % (
                fuzz_env["cam_id"],
                str(geom["polygon_norm"]),
                str(geom["inward_vector"]).replace("inf", "1e309"),
            )
            r_geo = c.post("/api/v1/zones", content=body, headers={"Content-Type": "application/json"})
            assert r_geo.status_code == 422, f"geom {geom} -> {r_geo.status_code} ({r_geo.text[:150]})"
            _assert_clean_error(r_geo)

        # SQL meta-characters & malformed/overflow date filters -> clean 200 or 422 (NEVER 500)
        for url in (
            "/api/v1/analytics/overview?from=' OR 1=1 --&to=2026-12-29",
            "/api/v1/analytics/overview?from=not-a-date",
            "/api/v1/analytics/overview?from=2026-12-01&to=9999-12-31",
            "/api/v1/alerts?status='; DROP TABLE store; --",
        ):
            r_sql = c.get(url)
            assert r_sql.status_code in (200, 422), f"{url} -> {r_sql.status_code} ({r_sql.text[:150]})"
            _assert_clean_error(r_sql)


def test_csv_formula_injection_is_neutralized() -> None:
    for raw in ("=1+1", "+CMD|' /C calc'!A0", "-2+3", "@SUM(1,1)", " =1+1", "\t=1+1"):
        escaped = escape_csv_cell(raw)
        assert escaped.startswith("'"), f"Formula not neutralized: {raw!r} -> {escaped!r}"
    assert escape_csv_cell("-12.50") == "-12.50"


def test_concurrent_duplicate_ingest_and_double_patch_races(fuzz_env: dict[str, str]) -> None:
    app = create_app()
    dup_event_id = str(uuid4())
    now_iso = datetime.now(tz=timezone.utc).isoformat().replace("+00:00", "Z")
    payload = {
        "schema_version": 1,
        "events": [
            {
                "event_id": dup_event_id,
                "schema_version": 1,
                "store_id": fuzz_env["store_id"],
                "camera_id": fuzz_env["cam_id"],
                "occurred_at_utc": now_iso,
                "source_clock_type": "video_pts",
                "type": "visit_event",
                "payload": {
                    "zone_id": fuzz_env["door_id"],
                    "direction": "inward",
                    "track_session_id": str(uuid4()),
                },
            }
        ],
    }
    headers = {"Authorization": f"Bearer {fuzz_env['ingest_key']}"}

    def _post_dup(_: int) -> int:
        with TestClient(app) as c:
            return c.post("/api/v1/ingest/events", headers=headers, json=payload).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(_post_dup, range(4)))
    assert codes == [200, 200, 200, 200]

    engine = create_engine(fuzz_env["url"], future=True)
    with sessionmaker(bind=engine)() as db:
        cnt = db.scalar(select(func.count(VisitEvent.id)).where(VisitEvent.event_id == dup_event_id))
        assert cnt == 1
    engine.dispose()

    # Concurrent double PATCH on alert (resolve) and promotion (approve) -> atomic {200, 409}
    def _patch(path: str, body: dict) -> int:
        with TestClient(app) as c:
            c.post("/api/v1/auth/login", json={"email": fuzz_env["email"], "password": fuzz_env["password"]}).raise_for_status()
            return c.patch(path, json=body).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        alert_codes = sorted(pool.map(lambda _: _patch(f"/api/v1/alerts/{fuzz_env['alert_id']}", {"action": "resolve"}), range(2)))
    assert alert_codes == [200, 409], f"Alert double-PATCH race returned {alert_codes}"

    with ThreadPoolExecutor(max_workers=2) as pool:
        promo_codes = sorted(pool.map(lambda _: _patch(f"/api/v1/promotions/suggestions/{fuzz_env['promo_id']}", {"action": "approve"}), range(2)))
    assert promo_codes == [200, 409], f"Promo double-PATCH race returned {promo_codes}"


def test_preview_frame_rejects_corrupt_and_oversized_jpeg_payloads(fuzz_env: dict[str, str]) -> None:
    from backend.services.live_preview import MAX_PREVIEW_BYTES, live_preview_store

    app = create_app()
    headers = {"Authorization": f"Bearer {fuzz_env['ingest_key']}"}
    url = f"/api/v1/ingest/cameras/{fuzz_env['cam_id']}/preview-frame"
    live_preview_store.clear()
    try:
        with TestClient(app) as c:
            for label, payload, expected in (
                ("empty", b"", 422),
                ("png_magic", b"\x89PNG\r\n\x1a\nfake", 422),
                ("truncated_soi", b"\xff\xd8abc", 422),
                ("oversized", b"\xff\xd8" + (b"x" * (MAX_PREVIEW_BYTES + 64)) + b"\xff\xd9", 413),
            ):
                r = c.post(url, headers=headers, files={"frame": (f"{label}.jpg", payload, "image/jpeg")})
                assert r.status_code == expected, f"{label}: expected {expected}, got {r.status_code}"
                _assert_clean_error(r)
    finally:
        live_preview_store.clear()
