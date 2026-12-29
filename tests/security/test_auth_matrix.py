from __future__ import annotations

import hashlib
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np
import pytest
from alembic import command
from alembic.config import Config
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend.auth.security import hash_password, hash_session_token
from backend.config import get_settings
from backend.db.models import (
    Alert,
    Camera,
    Product,
    PromotionSuggestion,
    ShelfReference,
    Store,
    User,
    UserSession,
    Zone,
)
from backend.db.session import get_engine
from backend.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
PUBLIC_ROUTES = {
    ("GET", "/api/v1/health"),
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/logout"),
}
INGEST_ROUTES = {
    ("POST", "/api/v1/ingest/ping"),
    ("POST", "/api/v1/ingest/events"),
    ("POST", "/api/v1/ingest/heartbeat"),
    ("GET", "/api/v1/cameras/{camera_id}/config"),
    ("GET", "/api/v1/cameras/{camera_id}/references/{reference_id}/image"),
    ("POST", "/api/v1/ingest/cameras/{camera_id}/preview-frame"),
}
OWNER_ONLY_ROUTES = {
    ("GET", "/api/v1/stores/current/owner-check"),
    ("POST", "/api/v1/cameras"),
    ("PATCH", "/api/v1/cameras/{camera_id}"),
    ("DELETE", "/api/v1/cameras/{camera_id}"),
    ("POST", "/api/v1/cameras/{camera_id}/snapshot"),
    ("POST", "/api/v1/zones"),
    ("PATCH", "/api/v1/zones/{zone_id}"),
    ("DELETE", "/api/v1/zones/{zone_id}"),
    ("PUT", "/api/v1/zones/{zone_id}/products"),
    ("POST", "/api/v1/zones/{zone_id}/references"),
    ("POST", "/api/v1/products"),
    ("PATCH", "/api/v1/products/{product_id}"),
    ("DELETE", "/api/v1/products/{product_id}"),
    ("POST", "/api/v1/sales/imports"),
    ("PATCH", "/api/v1/settings"),
    ("POST", "/api/v1/promotions/suggestions/generate"),
    ("PATCH", "/api/v1/promotions/suggestions/{suggestion_id}"),
}
COOKIE_SHARED_ROUTES = {
    ("GET", "/api/v1/auth/me"),
    ("GET", "/api/v1/health/details"),
    ("GET", "/api/v1/stores/current"),
    ("GET", "/api/v1/cameras"),
    ("GET", "/api/v1/cameras/live-status"),
    ("GET", "/api/v1/cameras/{camera_id}"),
    ("GET", "/api/v1/cameras/{camera_id}/preview.jpg"),
    ("GET", "/api/v1/cameras/{camera_id}/live.mjpeg"),
    ("GET", "/api/v1/zones"),
    ("GET", "/api/v1/zones/{zone_id}/references"),
    ("GET", "/api/v1/products"),
    ("GET", "/api/v1/media/{bucket}/{filename}"),
    ("GET", "/api/v1/alerts"),
    ("GET", "/api/v1/alerts/shelves"),
    ("GET", "/api/v1/alerts/stream"),
    ("PATCH", "/api/v1/alerts/{alert_id}"),
    ("GET", "/api/v1/analytics/overview"),
    ("GET", "/api/v1/analytics/zones"),
    ("GET", "/api/v1/analytics/heatmap"),
    ("GET", "/api/v1/analytics/export.csv"),
    ("GET", "/api/v1/sales/comparison"),
    ("GET", "/api/v1/sales/imports"),
    ("GET", "/api/v1/settings"),
    ("GET", "/api/v1/settings/shopper-notice"),
    ("GET", "/api/v1/promotions/suggestions"),
}


def _iter_v1_routes(routes, prefix: str = "") -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for r in routes:
        if isinstance(r, APIRoute):
            full = prefix + r.path
            if full.startswith("/api/v1"):
                for m in sorted(r.methods):
                    if m not in ("HEAD", "OPTIONS"):
                        out.append((m, full))
        elif hasattr(r, "original_router"):
            ctx_prefix = getattr(getattr(r, "include_context", None), "prefix", "") or ""
            out.extend(_iter_v1_routes(r.original_router.routes, prefix + ctx_prefix))
    return out


def _load_env_defaults() -> None:
    env_file = REPO_ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def _setup_test_db() -> str:
    _load_env_defaults()
    user = os.environ.get("POSTGRES_USER", "shelfsense")
    pwd = os.environ.get("POSTGRES_PASSWORD", "ShelfSenseLocalDb2026")
    host = os.environ.get("POSTGRES_HOST", "127.0.0.1")
    port = os.environ.get("POSTGRES_PORT", "5432")
    admin_db = os.environ.get("POSTGRES_DB", "shelfsense")

    admin_engine = create_engine(f"postgresql+pg8000://{user}:{pwd}@{host}:{port}/{admin_db}", isolation_level="AUTOCOMMIT")
    try:
        with admin_engine.connect() as conn:
            exists = conn.execute(text("SELECT 1 FROM pg_database WHERE datname = 'shelfsense_test'")).scalar()
            if not exists:
                conn.execute(text('CREATE DATABASE "shelfsense_test"'))
    finally:
        admin_engine.dispose()

    url = f"postgresql+pg8000://{user}:{pwd}@{host}:{port}/shelfsense_test"
    os.environ["DATABASE_URL"] = url
    os.environ["ASYNC_DATABASE_URL"] = f"postgresql+asyncpg://{user}:{pwd}@{host}:{port}/shelfsense_test"
    get_settings.cache_clear()
    get_engine.cache_clear()

    cfg = Config(str(REPO_ROOT / "backend" / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "backend" / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")
    return url


def _png_bytes() -> bytes:
    img = np.full((32, 32, 3), 180, dtype=np.uint8)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


@pytest.fixture()
def matrix_env(tmp_path: Path, monkeypatch):
    url = _setup_test_db()
    media_root = tmp_path / "media"
    media_root.mkdir()
    monkeypatch.setenv("MEDIA_ROOT", str(media_root))
    get_settings.cache_clear()

    engine = create_engine(url, future=True)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    now = datetime.now(tz=timezone.utc)
    raw_expired_token = f"expired-token-{uuid4().hex}"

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

        sa = Store(name="Matrix Store A", timezone="Europe/Belgrade", is_demo=False)
        sb = Store(name="Matrix Store B", timezone="Europe/Belgrade", is_demo=False)
        db.add_all([sa, sb])
        db.flush()

        pw_hash = hash_password("MatrixPass!2026")
        owner_a = User(store_id=sa.id, email="owner-a@matrix.local", password_hash=pw_hash, role="owner")
        staff_a = User(store_id=sa.id, email="staff-a@matrix.local", password_hash=pw_hash, role="staff")
        owner_b = User(store_id=sb.id, email="owner-b@matrix.local", password_hash=pw_hash, role="owner")
        db.add_all([owner_a, staff_a, owner_b])
        db.flush()

        db.add(
            UserSession(
                user_id=owner_a.id,
                token_hash=hash_session_token(raw_expired_token),
                expires_at_utc=now - timedelta(hours=1),
            )
        )

        cam_a = Camera(store_id=sa.id, name="Cam A Secret", source_type="file", source_ref="local_clips/a.mp4")
        cam_b = Camera(store_id=sb.id, name="Cam B Own", source_type="file", source_ref="local_clips/b.mp4")
        db.add_all([cam_a, cam_b])
        db.flush()

        zone_a = Zone(
            store_id=sa.id,
            camera_id=cam_a.id,
            name="Shelf A Secret",
            zone_type="shelf",
            polygon_norm=[[0.1, 0.1], [0.4, 0.1], [0.4, 0.4], [0.1, 0.4]],
        )
        prod_a = Product(store_id=sa.id, sku="SKU-A-SECRET", name="Secret SKU A", category="Cat A")
        db.add_all([zone_a, prod_a])
        db.flush()

        png = _png_bytes()
        snap_dir = media_root / "snapshots" / str(sa.id)
        snap_dir.mkdir(parents=True, exist_ok=True)
        snap_file = f"{cam_a.id}_20261229T120000Z.png"
        (snap_dir / snap_file).write_bytes(png)

        ref_dir = media_root / "references" / str(sa.id)
        ref_dir.mkdir(parents=True, exist_ok=True)
        ref_path = ref_dir / f"{zone_a.id}_full.png"
        ref_path.write_bytes(png)
        ref_a = ShelfReference(
            zone_id=zone_a.id,
            reference_type="full",
            image_path=str(ref_path),
            checksum_sha256=hashlib.sha256(png).hexdigest(),
            captured_at_utc=now,
            is_active=True,
        )
        alert_a = Alert(
            store_id=sa.id,
            camera_id=cam_a.id,
            zone_id=zone_a.id,
            alert_type="shelf_empty",
            severity="empty",
            status="open",
            opened_at_utc=now,
            last_confirmed_at_utc=now,
        )
        promo_a = PromotionSuggestion(
            store_id=sa.id,
            zone_id=zone_a.id,
            product_id=prod_a.id,
            rule_code="HIGH_DWELL_LOW_SALES",
            status="pending",
            title="Promo A Secret",
            recommendation_text="Test recommendation",
            window_start_utc=now - timedelta(days=14),
            window_end_utc=now,
            sample_size_json={"stops_count": 60},
            evidence_json={"observed_metrics": {}, "thresholds": {}},
            comparison_disclaimer="Directional only",
        )
        db.add_all([ref_a, alert_a, promo_a])
        db.commit()

        data = {
            "store_a": str(sa.id),
            "store_b": str(sb.id),
            "cam_a": str(cam_a.id),
            "cam_b": str(cam_b.id),
            "zone_a": str(zone_a.id),
            "prod_a": str(prod_a.id),
            "ref_a": str(ref_a.id),
            "alert_a": str(alert_a.id),
            "promo_a": str(promo_a.id),
            "snap_file": snap_file,
            "expired_token": raw_expired_token,
            "owner_a": owner_a.email,
            "staff_a": staff_a.email,
            "owner_b": owner_b.email,
            "password": "MatrixPass!2026",
            "ingest_key": get_settings().ingest_api_key,
            "cookie_name": get_settings().session_cookie_name,
        }
    engine.dispose()
    return data


def _materialize_path(tmpl: str, data: dict[str, str]) -> str:
    return (
        tmpl.replace("{camera_id}", data["cam_a"])
        .replace("{zone_id}", data["zone_a"])
        .replace("{product_id}", data["prod_a"])
        .replace("{reference_id}", data["ref_a"])
        .replace("{alert_id}", data["alert_a"])
        .replace("{suggestion_id}", data["promo_a"])
        .replace("{bucket}", "snapshots")
        .replace("{filename}", data["snap_file"])
    )


def _sample_body(method: str, tmpl: str, data: dict[str, str]) -> dict:
    if method == "POST" and tmpl == "/api/v1/cameras":
        return {"name": "New Cam", "source_type": "file", "source_ref": "local_clips/x.mp4"}
    if method == "PATCH" and tmpl == "/api/v1/cameras/{camera_id}":
        return {"name": "Renamed Cam"}
    if method == "POST" and tmpl == "/api/v1/zones":
        return {
            "camera_id": data["cam_a"],
            "name": "New Zone",
            "zone_type": "aisle",
            "polygon_norm": [[0.1, 0.1], [0.5, 0.1], [0.5, 0.5], [0.1, 0.5]],
        }
    if method == "PATCH" and tmpl == "/api/v1/zones/{zone_id}":
        return {"name": "Renamed Zone"}
    if method == "PUT" and tmpl == "/api/v1/zones/{zone_id}/products":
        return [{"product_id": data["prod_a"], "is_primary": True}]
    if method == "POST" and tmpl == "/api/v1/products":
        return {"sku": f"SKU-{uuid4().hex[:6]}", "name": "Prod", "category": "Cat"}
    if method == "PATCH" and tmpl == "/api/v1/products/{product_id}":
        return {"name": "Updated Prod"}
    if method == "PATCH" and tmpl == "/api/v1/alerts/{alert_id}":
        return {"action": "acknowledge"}
    if method == "PATCH" and tmpl == "/api/v1/settings":
        return {"event_retention_days": 30}
    if method == "PATCH" and tmpl == "/api/v1/promotions/suggestions/{suggestion_id}":
        return {"action": "approve"}
    if method == "POST" and tmpl == "/api/v1/ingest/events":
        return {"schema_version": 1, "events": []}
    if method == "POST" and tmpl == "/api/v1/ingest/heartbeat":
        return {"camera_id": data["cam_a"], "status": "online", "processing_fps": 5.0}
    return {}


def test_auth_matrix_covers_100_percent_of_api_v1_routes() -> None:
    app = create_app()
    discovered = set(_iter_v1_routes(app.routes))
    covered = PUBLIC_ROUTES | INGEST_ROUTES | OWNER_ONLY_ROUTES | COOKIE_SHARED_ROUTES
    missing = sorted(discovered - covered)
    assert missing == [], f"Uncovered /api/v1 routes in auth matrix: {missing}"


def test_full_nxn_credential_rbac_and_tenant_isolation_matrix(matrix_env: dict[str, str]) -> None:
    app = create_app()
    discovered = sorted(_iter_v1_routes(app.routes))
    non_public = [(m, p) for (m, p) in discovered if (m, p) not in PUBLIC_ROUTES]
    ingest_routes = [(m, p) for (m, p) in non_public if (m, p) in INGEST_ROUTES]
    cookie_routes = [(m, p) for (m, p) in non_public if (m, p) not in INGEST_ROUTES]

    cookie_name = matrix_env["cookie_name"]
    ingest_headers = {"Authorization": f"Bearer {matrix_env['ingest_key']}"}
    bad_cookie = {cookie_name: "invalid-forged-session-token"}
    expired_cookie = {cookie_name: matrix_env["expired_token"]}

    # 1. Anonymous -> 401 on EVERY non-public route
    with TestClient(app) as anon:
        for method, tmpl in non_public:
            url = _materialize_path(tmpl, matrix_env)
            r = anon.request(method, url)
            assert r.status_code == 401, f"anon {method} {tmpl} -> {r.status_code} ({r.text[:120]})"

    # 2. Invalid cookie -> 401 on EVERY cookie route
    with TestClient(app) as bad:
        bad.cookies.update(bad_cookie)
        for method, tmpl in cookie_routes:
            url = _materialize_path(tmpl, matrix_env)
            r = bad.request(method, url)
            assert r.status_code == 401, f"invalid_cookie {method} {tmpl} -> {r.status_code}"

    # 3. Expired DB session cookie -> 401 on EVERY cookie route
    with TestClient(app) as exp:
        exp.cookies.update(expired_cookie)
        for method, tmpl in cookie_routes:
            url = _materialize_path(tmpl, matrix_env)
            r = exp.request(method, url)
            assert r.status_code == 401, f"expired_cookie {method} {tmpl} -> {r.status_code}"

    # 4. INGEST_API_KEY only -> 401 on EVERY cookie route; allowed (!= 401/403/500) on ingest routes
    with TestClient(app) as worker:
        for method, tmpl in cookie_routes:
            url = _materialize_path(tmpl, matrix_env)
            r = worker.request(method, url, headers=ingest_headers)
            assert r.status_code == 401, f"ingest_key_on_cookie {method} {tmpl} -> {r.status_code}"
        for method, tmpl in ingest_routes:
            url = _materialize_path(tmpl, matrix_env)
            if tmpl == "/api/v1/ingest/cameras/{camera_id}/preview-frame":
                r = worker.post(url, headers=ingest_headers, files={"frame": ("a.jpg", b"bad", "image/jpeg")})
            elif method in ("POST", "PATCH", "PUT"):
                r = worker.request(method, url, headers=ingest_headers, json=_sample_body(method, tmpl, matrix_env))
            else:
                r = worker.request(method, url, headers=ingest_headers)
            assert r.status_code not in (401, 403, 500), f"ingest_key {method} {tmpl} -> {r.status_code}"

    # 5. Valid owner_a cookie WITHOUT INGEST_API_KEY -> 401 on ALL ingest routes
    with TestClient(app) as owner_a:
        owner_a.post("/api/v1/auth/login", json={"email": matrix_env["owner_a"], "password": matrix_env["password"]}).raise_for_status()
        for method, tmpl in ingest_routes:
            url = _materialize_path(tmpl, matrix_env)
            r = owner_a.request(method, url)
            assert r.status_code == 401, f"cookie_on_ingest {method} {tmpl} -> {r.status_code}"

    # 6. staff_store_a -> 403 on ALL owner-only routes; allowed on read routes & alert triage
    with TestClient(app) as staff_a:
        staff_a.post("/api/v1/auth/login", json={"email": matrix_env["staff_a"], "password": matrix_env["password"]}).raise_for_status()
        for method, tmpl in non_public:
            if (method, tmpl) not in OWNER_ONLY_ROUTES:
                continue
            url = _materialize_path(tmpl, matrix_env)
            r = staff_a.request(method, url)
            assert r.status_code == 403, f"staff_a {method} {tmpl} -> {r.status_code} ({r.text[:120]})"
        assert staff_a.get("/api/v1/cameras").status_code == 200
        assert staff_a.get("/api/v1/alerts").status_code == 200
        assert staff_a.get("/api/v1/settings").status_code == 200
        assert staff_a.patch(f"/api/v1/alerts/{matrix_env['alert_a']}", json={"action": "acknowledge"}).status_code == 200

    # 7. owner_store_b -> 404 on ALL Store A resource IDs + path traversal + zero ID leakage on lists
    with TestClient(app) as owner_b:
        owner_b.post("/api/v1/auth/login", json={"email": matrix_env["owner_b"], "password": matrix_env["password"]}).raise_for_status()
        cross_store_probes = [
            ("GET", f"/api/v1/cameras/{matrix_env['cam_a']}", None),
            ("PATCH", f"/api/v1/cameras/{matrix_env['cam_a']}", {"name": "Hijack"}),
            ("DELETE", f"/api/v1/cameras/{matrix_env['cam_a']}", None),
            ("POST", f"/api/v1/cameras/{matrix_env['cam_a']}/snapshot", None),
            ("PATCH", f"/api/v1/zones/{matrix_env['zone_a']}", {"name": "Hijack"}),
            ("DELETE", f"/api/v1/zones/{matrix_env['zone_a']}", None),
            ("PUT", f"/api/v1/zones/{matrix_env['zone_a']}/products", []),
            ("GET", f"/api/v1/zones/{matrix_env['zone_a']}/references", None),
            ("PATCH", f"/api/v1/products/{matrix_env['prod_a']}", {"name": "Hijack"}),
            ("DELETE", f"/api/v1/products/{matrix_env['prod_a']}", None),
            ("PATCH", f"/api/v1/alerts/{matrix_env['alert_a']}", {"action": "resolve"}),
            ("PATCH", f"/api/v1/promotions/suggestions/{matrix_env['promo_a']}", {"action": "approve"}),
            ("GET", f"/api/v1/media/snapshots/{matrix_env['snap_file']}", None),
            ("GET", f"/api/v1/media/snapshots/..%2F{matrix_env['store_a']}%2F{matrix_env['snap_file']}", None),
        ]
        for method, url, body in cross_store_probes:
            r = owner_b.request(method, url, json=body) if body is not None else owner_b.request(method, url)
            assert r.status_code == 404, f"cross_store owner_b {method} {url} -> {r.status_code} ({r.text[:120]})"

        # Verify Store A IDs never leak in Store B collection or health responses
        for list_url in (
            "/api/v1/cameras",
            "/api/v1/zones",
            "/api/v1/products",
            "/api/v1/alerts",
            "/api/v1/alerts/shelves",
            "/api/v1/promotions/suggestions",
            "/api/v1/health/details",
            "/api/v1/sales/imports",
        ):
            r = owner_b.get(list_url)
            assert r.status_code == 200, f"owner_b GET {list_url} -> {r.status_code}"
            txt = r.text
            for secret_id in (matrix_env["cam_a"], matrix_env["zone_a"], matrix_env["prod_a"], matrix_env["alert_a"], matrix_env["promo_a"]):
                assert secret_id not in txt, f"Tenant leak! Store A id {secret_id} leaked in {list_url}"
