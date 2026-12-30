from __future__ import annotations

import asyncio
import hashlib
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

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
from backend.sse.hub import alert_sse_hub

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
    ("GET", "/api/v1/settings/audit-logs"),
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
    from backend.auth.rate_limit import login_rate_limiter, session_revocation_registry

    login_rate_limiter.reset()
    session_revocation_registry.reset()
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


def _jpeg_bytes(color_bgr: tuple[int, int, int]) -> bytes:
    img = np.full((48, 64, 3), color_bgr, dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
    assert ok
    return buf.tobytes()


@pytest.fixture()
def matrix_env(tmp_path: Path, monkeypatch):
    url = _setup_test_db()
    media_root = tmp_path / "media"
    media_root.mkdir()
    monkeypatch.setenv("MEDIA_ROOT", str(media_root))
    from backend.auth.rate_limit import login_rate_limiter, session_revocation_registry

    login_rate_limiter.reset()
    session_revocation_registry.reset()
    get_settings.cache_clear()

    engine = create_engine(url, future=True)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    now = datetime.now(tz=timezone.utc)
    raw_expired_token = f"expired-token-{uuid4().hex}"

    with SessionLocal() as db:
        table_names = [
            "security_audit_log",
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
        snap_file = f"{cam_a.id}_20261229T120000Z.png"
        ref_file = f"{zone_a.id}_full.png"
        alert_file = f"{zone_a.id}_alert.png"
        for bucket, fname in (("snapshots", snap_file), ("references", ref_file), ("alerts", alert_file)):
            bdir = media_root / bucket / str(sa.id)
            bdir.mkdir(parents=True, exist_ok=True)
            (bdir / fname).write_bytes(png)

        ref_a = ShelfReference(
            zone_id=zone_a.id,
            reference_type="full",
            image_path=str(media_root / "references" / str(sa.id) / ref_file),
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
            "ref_file": ref_file,
            "alert_file": alert_file,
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


def test_seven_actor_auth_rbac_and_tenant_isolation_matrix(matrix_env: dict[str, str]) -> None:
    app = create_app()
    discovered = sorted(_iter_v1_routes(app.routes))
    non_public = [(m, p) for (m, p) in discovered if (m, p) not in PUBLIC_ROUTES]
    ingest_routes = [(m, p) for (m, p) in non_public if (m, p) in INGEST_ROUTES]
    cookie_routes = [(m, p) for (m, p) in non_public if (m, p) not in INGEST_ROUTES]

    cookie_name = matrix_env["cookie_name"]
    ingest_headers = {"Authorization": f"Bearer {matrix_env['ingest_key']}"}
    bad_cookie = {cookie_name: "forged-invalid-token"}
    expired_cookie = {cookie_name: matrix_env["expired_token"]}

    # 1. anonymous -> 401 on EVERY non-public route
    with TestClient(app) as anon:
        for method, tmpl in non_public:
            r = anon.request(method, _materialize_path(tmpl, matrix_env))
            assert r.status_code == 401, f"anonymous {method} {tmpl} -> {r.status_code}"

    # 2. expired_or_tampered_cookie -> 401 on EVERY cookie route
    for label, jar in (("tampered", bad_cookie), ("expired", expired_cookie)):
        with TestClient(app) as bad:
            bad.cookies.update(jar)
            for method, tmpl in cookie_routes:
                r = bad.request(method, _materialize_path(tmpl, matrix_env))
                assert r.status_code == 401, f"{label} {method} {tmpl} -> {r.status_code}"

    # 3. ingest_key_only -> 401 on cookie routes; allowed on ingest routes
    with TestClient(app) as worker:
        for method, tmpl in cookie_routes:
            r = worker.request(method, _materialize_path(tmpl, matrix_env), headers=ingest_headers)
            assert r.status_code == 401, f"ingest_key_only {method} {tmpl} -> {r.status_code}"
        for method, tmpl in ingest_routes:
            url = _materialize_path(tmpl, matrix_env)
            if tmpl == "/api/v1/ingest/cameras/{camera_id}/preview-frame":
                r = worker.post(url, headers=ingest_headers, files={"frame": ("a.jpg", b"bad", "image/jpeg")})
            elif method in ("POST", "PATCH", "PUT"):
                r = worker.request(method, url, headers=ingest_headers, json=_sample_body(method, tmpl, matrix_env))
            else:
                r = worker.request(method, url, headers=ingest_headers)
            assert r.status_code not in (401, 403, 500), f"ingest_key_only {method} {tmpl} -> {r.status_code}"

    # 4. store_a_owner valid cookie + 5. cookie_on_ingest -> 401 on ingest routes
    with TestClient(app) as owner_a:
        owner_a.post("/api/v1/auth/login", json={"email": matrix_env["owner_a"], "password": matrix_env["password"]}).raise_for_status()
        for method, tmpl in ingest_routes:
            r = owner_a.request(method, _materialize_path(tmpl, matrix_env))
            assert r.status_code == 401, f"cookie_on_ingest {method} {tmpl} -> {r.status_code}"
        assert owner_a.get("/api/v1/stores/current/owner-check").status_code == 200
        assert owner_a.get(f"/api/v1/cameras/{matrix_env['cam_a']}").status_code == 200
        assert owner_a.get(f"/api/v1/media/snapshots/{matrix_env['snap_file']}").status_code == 200
        assert owner_a.get(f"/api/v1/media/references/{matrix_env['ref_file']}").status_code == 200
        assert owner_a.get(f"/api/v1/media/alerts/{matrix_env['alert_file']}").status_code == 200

    # 6. store_a_staff -> 403 on ALL owner-only routes; 200 on read & operational alert triage
    with TestClient(app) as staff_a:
        staff_a.post("/api/v1/auth/login", json={"email": matrix_env["staff_a"], "password": matrix_env["password"]}).raise_for_status()
        for method, tmpl in non_public:
            if (method, tmpl) in OWNER_ONLY_ROUTES:
                r = staff_a.request(method, _materialize_path(tmpl, matrix_env))
                assert r.status_code == 403, f"store_a_staff {method} {tmpl} -> {r.status_code}"
        assert staff_a.get("/api/v1/cameras").status_code == 200
        assert staff_a.get("/api/v1/alerts").status_code == 200
        assert staff_a.patch(f"/api/v1/alerts/{matrix_env['alert_a']}", json={"action": "acknowledge"}).status_code == 200

    # 7. store_b_owner -> 404 on ALL Store A resources + ALL 3 media buckets + zero list leakage
    with TestClient(app) as owner_b:
        owner_b.post("/api/v1/auth/login", json={"email": matrix_env["owner_b"], "password": matrix_env["password"]}).raise_for_status()
        for method, url, body in (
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
            ("GET", f"/api/v1/media/references/{matrix_env['ref_file']}", None),
            ("GET", f"/api/v1/media/alerts/{matrix_env['alert_file']}", None),
        ):
            r = owner_b.request(method, url, json=body) if body is not None else owner_b.request(method, url)
            assert r.status_code == 404, f"store_b_owner {method} {url} -> {r.status_code}"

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
            assert r.status_code == 200
            for secret_id in (matrix_env["cam_a"], matrix_env["zone_a"], matrix_env["prod_a"], matrix_env["alert_a"], matrix_env["promo_a"]):
                assert secret_id not in r.text, f"Tenant leak of {secret_id} in {list_url}"


def test_sse_hub_never_leaks_store_a_alert_to_store_b_subscriber() -> None:
    async def _run() -> tuple[list[dict], list[dict]]:
        sa = uuid4()
        sb = uuid4()
        qa = alert_sse_hub.subscribe(sa)
        qb = alert_sse_hub.subscribe(sb)
        try:
            alert_sse_hub.publish(sa, "alert_updated", {"id": "alert-a", "store_id": str(sa)})
            await asyncio.sleep(0)
            ev_a = [qa.get_nowait()] if not qa.empty() else []
            ev_b = [qb.get_nowait()] if not qb.empty() else []
            return ev_a, ev_b
        finally:
            alert_sse_hub.unsubscribe(sa, qa)
            alert_sse_hub.unsubscribe(sb, qb)

    ev_a, ev_b = asyncio.run(_run())
    assert len(ev_a) == 1 and ev_a[0]["data"]["id"] == "alert-a"
    assert ev_b == []


def test_live_preview_endpoints_enforce_store_isolation(matrix_env: dict[str, str]) -> None:
    from backend.services.live_preview import live_preview_store

    app = create_app()
    ingest_headers = {"Authorization": f"Bearer {matrix_env['ingest_key']}"}
    hud_jpg = _jpeg_bytes((20, 120, 220))
    clean_jpg = _jpeg_bytes((80, 80, 80))
    live_preview_store.clear()
    try:
        with TestClient(app) as worker:
            r_push = worker.post(
                f"/api/v1/ingest/cameras/{matrix_env['cam_a']}/preview-frame",
                headers=ingest_headers,
                files={
                    "frame": ("hud.jpg", hud_jpg, "image/jpeg"),
                    "clean_frame": ("clean.jpg", clean_jpg, "image/jpeg"),
                },
                data={"fps": "2.5", "active_tracks": "2", "status": "online"},
            )
            assert r_push.status_code == 200

        for email in (matrix_env["owner_a"], matrix_env["staff_a"]):
            with TestClient(app) as ua:
                ua.post("/api/v1/auth/login", json={"email": email, "password": matrix_env["password"]}).raise_for_status()
                r_hud = ua.get(f"/api/v1/cameras/{matrix_env['cam_a']}/preview.jpg?hud=true")
                assert r_hud.status_code == 200 and r_hud.headers["content-type"].startswith("image/jpeg")
                assert r_hud.content == hud_jpg
                r_clean = ua.get(f"/api/v1/cameras/{matrix_env['cam_a']}/preview.jpg?hud=false")
                assert r_clean.status_code == 200 and r_clean.content == clean_jpg
                ls = ua.get("/api/v1/cameras/live-status").json()
                entry = next(x for x in ls if x["camera_id"] == matrix_env["cam_a"])
                assert entry["is_live"] is True

        with TestClient(app) as ub:
            ub.post("/api/v1/auth/login", json={"email": matrix_env["owner_b"], "password": matrix_env["password"]}).raise_for_status()
            assert ub.get(f"/api/v1/cameras/{matrix_env['cam_a']}/preview.jpg").status_code == 404
            assert ub.get(f"/api/v1/cameras/{matrix_env['cam_a']}/live.mjpeg").status_code == 404
            ls_b = ub.get("/api/v1/cameras/live-status").json()
            assert all(x["camera_id"] != matrix_env["cam_a"] for x in ls_b)
    finally:
        live_preview_store.clear()
