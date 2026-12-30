from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import sessionmaker

from backend.auth.security import hash_password, hash_session_token
from backend.config import get_settings
from backend.db.models import (
    Alert,
    Camera,
    Product,
    PromotionSuggestion,
    Store,
    User,
    UserSession,
    Zone,
)
from backend.db.session import get_engine
from backend.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_env_defaults() -> None:
    env_file = REPO_ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


@pytest.fixture()
def sec_env(tmp_path: Path, monkeypatch):
    _load_env_defaults()
    user = os.environ.get("POSTGRES_USER", "shelfsense")
    pwd = os.environ.get("POSTGRES_PASSWORD", "ShelfSenseLocalDb2026")
    host = os.environ.get("POSTGRES_HOST", "127.0.0.1")
    port = os.environ.get("POSTGRES_PORT", "5432")
    admin_db = os.environ.get("POSTGRES_DB", "shelfsense")

    admin_engine = create_engine(
        f"postgresql+pg8000://{user}:{pwd}@{host}:{port}/{admin_db}",
        isolation_level="AUTOCOMMIT",
    )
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

    media_root = tmp_path / "media"
    media_root.mkdir()
    clips_dir = tmp_path / "clips"
    clips_dir.mkdir()
    (clips_dir / "valid.mp4").write_bytes(b"stub")

    monkeypatch.setenv("MEDIA_ROOT", str(media_root))
    monkeypatch.setenv("ALLOWED_VIDEO_DIR", str(clips_dir))
    monkeypatch.setenv("ALLOW_LOCAL_RTSP_HOSTS", "false")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173,https://localhost:8443")
    monkeypatch.setenv("LOGIN_RATE_LIMIT_MAX_ATTEMPTS", "4")
    monkeypatch.setenv("LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS", "12")
    monkeypatch.setenv("LOGIN_RATE_LIMIT_WINDOW_SEC", "60")
    monkeypatch.setenv("MAX_CSV_UPLOAD_BYTES", "2048")
    monkeypatch.setenv("MAX_IMAGE_UPLOAD_BYTES", "4096")
    get_settings.cache_clear()
    get_engine.cache_clear()

    # Reset limiter if module exists
    try:
        from backend.auth.rate_limit import login_rate_limiter

        login_rate_limiter.reset()
    except ImportError:
        pass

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
        st = Store(name="Sec Store", timezone="Europe/Belgrade", is_demo=True)
        db.add(st)
        db.flush()
        owner = User(
            store_id=st.id,
            email="sec-owner@store.local",
            password_hash=hash_password("SecOwner!2026"),
            role="owner",
        )
        cam = Camera(
            store_id=st.id,
            name="Sec Cam",
            source_type="file",
            source_ref="valid.mp4",
            is_demo=True,
        )
        db.add_all([owner, cam])
        db.flush()
        shelf = Zone(
            store_id=st.id,
            camera_id=cam.id,
            name="Sec Shelf",
            zone_type="shelf",
            polygon_norm=[[0.1, 0.1], [0.5, 0.1], [0.5, 0.5], [0.1, 0.5]],
            is_demo=True,
        )
        prod = Product(store_id=st.id, sku="SEC-SKU", name="Sec Item", category="Sec Cat", is_demo=True)
        db.add_all([shelf, prod])
        db.flush()
        promo = PromotionSuggestion(
            store_id=st.id,
            zone_id=shelf.id,
            product_id=prod.id,
            rule_code="HIGH_DWELL_LOW_SALES",
            status="pending",
            title="Sec Promo",
            recommendation_text="Check pricing",
            window_start_utc=now - timedelta(days=7),
            window_end_utc=now,
            sample_size_json={"stops_count": 50},
            evidence_json={"observed_metrics": {}, "thresholds": {}},
            comparison_disclaimer="Directional only",
            is_demo=True,
        )
        db.add(promo)
        db.commit()

        # Seed a blurred snapshot file so media headers can be tested
        snap_dir = media_root / "snapshots" / str(st.id)
        snap_dir.mkdir(parents=True, exist_ok=True)
        snap_name = f"{cam.id}_20261230T100000Z.png"
        ok, buf = cv2.imencode(".png", np.full((16, 16, 3), 120, dtype=np.uint8))
        assert ok
        (snap_dir / snap_name).write_bytes(buf.tobytes())

        yield {
            "url": url,
            "store_id": str(st.id),
            "cam_id": str(cam.id),
            "shelf_id": str(shelf.id),
            "prod_id": str(prod.id),
            "promo_id": str(promo.id),
            "snap_url": f"/api/v1/media/snapshots/{snap_name}",
            "email": owner.email,
            "password": "SecOwner!2026",
            "clips_dir": clips_dir,
            "tmp_path": tmp_path,
            "cookie_name": get_settings().session_cookie_name,
            "ingest_key": get_settings().ingest_api_key,
        }
    engine.dispose()
    try:
        from backend.auth.rate_limit import login_rate_limiter

        login_rate_limiter.reset()
    except ImportError:
        pass
    get_settings.cache_clear()


def test_login_rate_limiting_and_uniform_401_errors(sec_env: dict) -> None:
    app = create_app()
    with TestClient(app) as c:
        r_unknown = c.post(
            "/api/v1/auth/login",
            json={"email": "nobody@store.local", "password": "wrong"},
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        r_wrong_pw = c.post(
            "/api/v1/auth/login",
            json={"email": sec_env["email"], "password": "wrong"},
            headers={"X-Forwarded-For": "203.0.113.11"},
        )
        assert r_unknown.status_code == 401
        assert r_wrong_pw.status_code == 401
        assert r_unknown.json() == r_wrong_pw.json()

        # Exhaust per-account limit (max=4 in fixture)
        for _ in range(3):
            r = c.post(
                "/api/v1/auth/login",
                json={"email": sec_env["email"], "password": "wrong"},
                headers={"X-Forwarded-For": "203.0.113.11"},
            )
            assert r.status_code == 401

        r_blocked = c.post(
            "/api/v1/auth/login",
            json={"email": sec_env["email"], "password": sec_env["password"]},
            headers={"X-Forwarded-For": "203.0.113.11"},
        )
        assert r_blocked.status_code == 429
        assert "Retry-After" in r_blocked.headers
        assert int(r_blocked.headers["Retry-After"]) >= 1

        # Distinct account from same clean IP still works until IP bucket fills
        from backend.auth.rate_limit import login_rate_limiter

        login_rate_limiter.reset()
        r_ok = c.post(
            "/api/v1/auth/login",
            json={"email": sec_env["email"], "password": sec_env["password"]},
            headers={"X-Forwarded-For": "203.0.113.20"},
        )
        assert r_ok.status_code == 200
        # Cookie flags over HTTP vs HTTPS (X-Forwarded-Proto: https)
        set_cookie = r_ok.headers.get("set-cookie", "").lower()
        assert "httponly" in set_cookie
        assert "samesite=lax" in set_cookie

        r_https = c.post(
            "/api/v1/auth/login",
            json={"email": sec_env["email"], "password": sec_env["password"]},
            headers={"X-Forwarded-For": "203.0.113.21", "X-Forwarded-Proto": "https"},
        )
        assert r_https.status_code == 200
        assert "secure" in r_https.headers.get("set-cookie", "").lower()


def test_login_ip_spray_triggers_429(sec_env: dict) -> None:
    app = create_app()
    with TestClient(app) as c:
        for i in range(12):
            r = c.post(
                "/api/v1/auth/login",
                json={"email": f"spray-{i}@store.local", "password": "wrong"},
                headers={"X-Forwarded-For": "198.51.100.77"},
            )
            assert r.status_code == 401
        r_blocked = c.post(
            "/api/v1/auth/login",
            json={"email": sec_env["email"], "password": sec_env["password"]},
            headers={"X-Forwarded-For": "198.51.100.77"},
        )
        assert r_blocked.status_code == 429
        assert "Retry-After" in r_blocked.headers


def test_camera_source_ref_path_jail_and_ssrf_allowlist(sec_env: dict) -> None:
    app = create_app()
    outside = sec_env["tmp_path"] / "outside_secret.mp4"
    outside.write_bytes(b"secret")
    escape_link = sec_env["clips_dir"] / "escape.mp4"
    symlink_created = False
    try:
        os.symlink(outside, escape_link)
        symlink_created = True
    except OSError:
        symlink_created = False

    with TestClient(app) as c:
        c.post("/api/v1/auth/login", json={"email": sec_env["email"], "password": sec_env["password"]}).raise_for_status()

        bad_file_refs = [
            "/etc/passwd",
            "/app/.env",
            "../../etc/passwd",
            "..\\..\\windows\\win.ini",
            "C:/Windows/win.ini",
            ".env",
            "file:///etc/passwd",
            "http://example.com/cam.mp4",
            str(outside),
        ]
        if symlink_created:
            bad_file_refs.append("escape.mp4")

        for ref in bad_file_refs:
            r = c.post("/api/v1/cameras", json={"name": "Bad File", "source_type": "file", "source_ref": ref})
            assert r.status_code == 422, f"Expected 422 for file source_ref={ref!r}, got {r.status_code}"
            r_patch = c.patch(f"/api/v1/cameras/{sec_env['cam_id']}", json={"source_ref": ref})
            assert r_patch.status_code == 422, f"Expected 422 on PATCH for file source_ref={ref!r}, got {r_patch.status_code}"

        # Valid file inside ALLOWED_VIDEO_DIR succeeds
        r_good_file = c.post("/api/v1/cameras", json={"name": "Good File", "source_type": "file", "source_ref": "valid.mp4"})
        assert r_good_file.status_code == 201

        bad_rtsp_refs = [
            "file:///etc/passwd",
            "http://192.168.1.20/stream",
            "https://192.168.1.20/stream",
            "gopher://127.0.0.1:6379/_INFO",
            "rtsp://169.254.169.254/latest/meta-data/",
            "rtsp://metadata.google.internal/computeMetadata/v1/",
            "rtsp://127.0.0.1:8000/api/v1/health",
            "rtsp://localhost:5432/stream",
            "rtsp://[::1]:554/stream",
            "rtsp://0.0.0.0:554/stream",
            "rtsp://postgres:5432/stream",
            "rtsp://backend:8000/api/v1/health",
            "rtsp://frontend:5173/stream",
            "rtsp://user:SuperSecretPass@192.168.1.20:554/stream",
        ]
        for ref in bad_rtsp_refs:
            r = c.post("/api/v1/cameras", json={"name": "Bad RTSP", "source_type": "rtsp", "source_ref": ref})
            assert r.status_code == 422, f"Expected 422 for rtsp source_ref={ref!r}, got {r.status_code}"
            assert "SuperSecretPass" not in r.text

        # Valid RFC1918 LAN RTSP/RTSPS succeeds
        for ref in ("rtsp://192.168.1.20:554/stream1", "rtsps://10.0.0.15:322/live"):
            r_ok = c.post(
                "/api/v1/cameras",
                json={"name": "LAN Cam", "source_type": "rtsp", "source_ref": ref, "credentials_env_key": "CAM_LAN_CREDS"},
            )
            assert r_ok.status_code == 201, f"Expected 201 for {ref!r}, got {r_ok.status_code}: {r_ok.text}"


def test_csrf_origin_and_referer_blocked_on_mutating_routes(sec_env: dict) -> None:
    app = create_app()
    with TestClient(app) as c:
        login = c.post("/api/v1/auth/login", json={"email": sec_env["email"], "password": sec_env["password"]})
        assert login.status_code == 200

        for method, path, body in (
            ("PATCH", "/api/v1/settings", {"name": "Hijacked Store"}),
            ("PATCH", f"/api/v1/promotions/suggestions/{sec_env['promo_id']}", {"action": "approve"}),
            ("POST", "/api/v1/auth/logout", None),
        ):
            r_origin = c.request(method, path, json=body, headers={"Origin": "https://attacker.invalid"})
            assert r_origin.status_code == 403, f"Expected 403 for CSRF Origin on {method} {path}, got {r_origin.status_code}"

            r_null = c.request(method, path, json=body, headers={"Origin": "null"})
            assert r_null.status_code == 403, f"Expected 403 for Origin: null on {method} {path}, got {r_null.status_code}"

            r_ref = c.request(method, path, json=body, headers={"Referer": "https://attacker.invalid/evil.html"})
            assert r_ref.status_code == 403, f"Expected 403 for CSRF Referer on {method} {path}, got {r_ref.status_code}"

        # Legitimate same-origin succeeds
        r_same = c.patch("/api/v1/settings", json={"name": "Sec Store Updated"}, headers={"Origin": "http://localhost:5173"})
        assert r_same.status_code == 200
        assert c.get("/api/v1/auth/me").status_code == 200


def test_security_response_headers_and_caddyfile(sec_env: dict) -> None:
    app = create_app()
    with TestClient(app) as c:
        r_health = c.get("/api/v1/health")
        assert r_health.headers.get("x-content-type-options") == "nosniff"
        assert r_health.headers.get("x-frame-options") == "DENY"
        assert r_health.headers.get("referrer-policy") == "no-referrer"

        r_login = c.post("/api/v1/auth/login", json={"email": sec_env["email"], "password": sec_env["password"]})
        assert r_login.status_code == 200
        assert "no-store" in r_login.headers.get("cache-control", "").lower()

        r_me = c.get("/api/v1/auth/me")
        assert "no-store" in r_me.headers.get("cache-control", "").lower()

        r_media = c.get(sec_env["snap_url"])
        assert r_media.status_code == 200
        assert "no-store" in r_media.headers.get("cache-control", "").lower()
        assert r_media.headers.get("x-content-type-options") == "nosniff"

    caddy = (REPO_ROOT / "deploy" / "Caddyfile").read_text(encoding="utf-8")
    assert 'X-Content-Type-Options "nosniff"' in caddy
    assert 'X-Frame-Options "DENY"' in caddy
    assert 'Referrer-Policy "no-referrer"' in caddy


def test_mass_assignment_rejected_and_zero_secret_echo(sec_env: dict) -> None:
    app = create_app()
    with TestClient(app) as c:
        r_login = c.post("/api/v1/auth/login", json={"email": sec_env["email"], "password": sec_env["password"]})
        assert r_login.status_code == 200
        assert "password_hash" not in r_login.json()

        r_me = c.get("/api/v1/auth/me")
        assert "password_hash" not in r_me.json()

        # Extra forbidden privilege fields on write schemas -> 422
        assert (
            c.post(
                "/api/v1/cameras",
                json={
                    "name": "Sneaky Cam",
                    "source_type": "file",
                    "source_ref": "valid.mp4",
                    "store_id": str(uuid4()),
                    "is_demo": False,
                },
            ).status_code
            == 422
        )
        assert (
            c.patch(
                "/api/v1/settings",
                json={"name": "OK", "is_demo": False, "id": str(uuid4())},
            ).status_code
            == 422
        )
        assert (
            c.post(
                "/api/v1/products",
                json={"sku": "S-MA", "name": "P", "category": "C", "store_id": str(uuid4())},
            ).status_code
            == 422
        )
        assert (
            c.patch(
                f"/api/v1/promotions/suggestions/{sec_env['promo_id']}",
                json={"action": "approve", "status": "applied", "decided_by_user_id": str(uuid4())},
            ).status_code
            == 422
        )
        assert (
            c.post(
                "/api/v1/auth/login",
                json={"email": sec_env["email"], "password": sec_env["password"], "role": "owner"},
            ).status_code
            == 422
        )


def test_upload_size_caps_return_413_and_logout_revokes_session(sec_env: dict) -> None:
    app = create_app()
    with TestClient(app) as c:
        c.post("/api/v1/auth/login", json={"email": sec_env["email"], "password": sec_env["password"]}).raise_for_status()
        old_token = c.cookies.get(sec_env["cookie_name"])
        assert old_token

        # Oversized CSV -> 413
        big_csv = b"timestamp,store_id,transaction_id,sku,product_name,category,quantity,unit_price,discount\n" + (b"x" * 3000)
        r_csv = c.post("/api/v1/sales/imports", files={"file": ("big.csv", big_csv, "text/csv")})
        assert r_csv.status_code == 413

        # Oversized snapshot image -> 413
        r_snap = c.post(
            f"/api/v1/cameras/{sec_env['cam_id']}/snapshot",
            files={"file": ("big.png", b"\x89PNG" + b"0" * 5000, "image/png")},
        )
        assert r_snap.status_code == 413

        # Oversized shelf reference image -> 413
        r_ref = c.post(
            f"/api/v1/zones/{sec_env['shelf_id']}/references",
            data={"reference_type": "full"},
            files={"file": ("big.png", b"\x89PNG" + b"0" * 5000, "image/png")},
        )
        assert r_ref.status_code == 413

        # Logout deletes DB user_session row and rejects subsequent requests with old cookie
        r_out = c.post("/api/v1/auth/logout")
        assert r_out.status_code == 200

        engine = create_engine(sec_env["url"], future=True)
        with sessionmaker(bind=engine)() as db:
            cnt = db.scalar(
                select(func.count(UserSession.id)).where(UserSession.token_hash == hash_session_token(old_token))
            )
            assert cnt == 0
        engine.dispose()

        with TestClient(app) as stale:
            stale.cookies.set(sec_env["cookie_name"], old_token)
            assert stale.get("/api/v1/auth/me").status_code == 401
            assert stale.get(sec_env["snap_url"]).status_code == 401
            assert stale.get("/api/v1/alerts/stream").status_code == 401
            assert stale.get(f"/api/v1/cameras/{sec_env['cam_id']}/preview.jpg").status_code == 401
            assert stale.get(f"/api/v1/cameras/{sec_env['cam_id']}/live.mjpeg").status_code == 401
