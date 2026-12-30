from __future__ import annotations

import os
import struct
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend.auth.security import hash_password
from backend.config import get_settings
from backend.db.models import Camera, Product, PromotionSuggestion, Store, User, Zone
from backend.db.session import get_engine
from backend.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
STRONG_SESSION = "s3cure_rand0m_s3ssi0n_k3y_with_48_chars_9876543210"
STRONG_INGEST = "w0rk3r_1ng3st_b3ar3r_t0k3n_with_48_chars_1234567890"


def _load_env_defaults() -> None:
    env_file = REPO_ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def _fake_png_header(width: int, height: int) -> bytes:
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I", len(ihdr_data)) + b"IHDR" + ihdr_data + b"\x00\x00\x00\x00"


def _fake_jpeg_sof(width: int, height: int) -> bytes:
    # SOI + SOF0 segment declaring width x height + EOI
    sof0_payload = struct.pack(">BHHB", 8, height, width, 3) + b"\x01\x11\x00\x02\x11\x00\x03\x11\x00"
    seg = b"\xff\xc0" + struct.pack(">H", len(sof0_payload) + 2) + sof0_payload
    return b"\xff\xd8" + seg + b"\xff\xd9"


@pytest.fixture()
def did_env(tmp_path: Path, monkeypatch):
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
    clips_dir = tmp_path / "clips"
    clips_dir.mkdir()
    (clips_dir / "valid.mp4").write_bytes(b"stub")

    monkeypatch.setenv("MEDIA_ROOT", str(media_root))
    monkeypatch.setenv("ALLOWED_VIDEO_DIR", str(clips_dir))
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("ENABLE_API_DOCS", "false")
    get_settings.cache_clear()
    get_engine.cache_clear()

    from backend.auth.rate_limit import login_rate_limiter, session_revocation_registry

    login_rate_limiter.reset()
    session_revocation_registry.reset()

    cfg = Config(str(REPO_ROOT / "backend" / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "backend" / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "head")

    engine = create_engine(url, future=True)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    now = datetime.now(tz=timezone.utc)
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
        # Ignore missing table during RED phase before migration 0003 exists
        existing = {
            r[0]
            for r in db.execute(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            ).all()
        }
        to_trunc = [t for t in table_names if t.strip('"') in existing]
        db.execute(text(f"TRUNCATE TABLE {', '.join(to_trunc)} RESTART IDENTITY CASCADE"))

        sa = Store(name="DID Store A", timezone="Europe/Belgrade", is_demo=True)
        sb = Store(name="DID Store B", timezone="Europe/Belgrade", is_demo=True)
        db.add_all([sa, sb])
        db.flush()
        pw_hash = hash_password("DidPass!2026")
        owner_a = User(store_id=sa.id, email="did-owner-a@store.local", password_hash=pw_hash, role="owner")
        staff_a = User(store_id=sa.id, email="did-staff-a@store.local", password_hash=pw_hash, role="staff")
        owner_b = User(store_id=sb.id, email="did-owner-b@store.local", password_hash=pw_hash, role="owner")
        cam_a = Camera(store_id=sa.id, name="DID Cam A", source_type="file", source_ref="valid.mp4", is_demo=True)
        db.add_all([owner_a, staff_a, owner_b, cam_a])
        db.flush()
        shelf_a = Zone(
            store_id=sa.id,
            camera_id=cam_a.id,
            name="DID Shelf A",
            zone_type="shelf",
            polygon_norm=[[0.1, 0.1], [0.4, 0.1], [0.4, 0.4], [0.1, 0.4]],
            is_demo=True,
        )
        prod_a = Product(store_id=sa.id, sku="DID-1", name="Item", category="Cat", is_demo=True)
        db.add_all([shelf_a, prod_a])
        db.flush()
        promo_a = PromotionSuggestion(
            store_id=sa.id,
            zone_id=shelf_a.id,
            product_id=prod_a.id,
            rule_code="HIGH_DWELL_LOW_SALES",
            status="pending",
            title="DID Promo",
            recommendation_text="Check price",
            window_start_utc=now - timedelta(days=7),
            window_end_utc=now,
            sample_size_json={},
            evidence_json={"observed_metrics": {}, "thresholds": {}},
            comparison_disclaimer="Directional only",
            is_demo=True,
        )
        db.add(promo_a)
        db.commit()
        yield {
            "store_a": str(sa.id),
            "store_b": str(sb.id),
            "cam_a": str(cam_a.id),
            "shelf_a": str(shelf_a.id),
            "promo_a": str(promo_a.id),
            "owner_a": owner_a.email,
            "staff_a": staff_a.email,
            "owner_b": owner_b.email,
            "password": "DidPass!2026",
            "ingest_key": get_settings().ingest_api_key,
        }
    engine.dispose()
    get_settings.cache_clear()


def test_openapi_docs_hidden_by_default_and_opt_in(monkeypatch) -> None:
    monkeypatch.setenv("ENABLE_API_DOCS", "false")
    get_settings.cache_clear()
    with TestClient(create_app()) as c:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert c.get(path).status_code == 404, f"Expected 404 for {path} when ENABLE_API_DOCS=false"

    monkeypatch.setenv("ENABLE_API_DOCS", "true")
    get_settings.cache_clear()
    with TestClient(create_app()) as c:
        assert c.get("/openapi.json").status_code == 200
        assert c.get("/docs").status_code == 200
    get_settings.cache_clear()


def test_fail_closed_weak_secret_validator_in_production_and_pilot(monkeypatch) -> None:
    for env_name in ("production", "pilot"):
        monkeypatch.setenv("APP_ENV", env_name)
        for bad_session, bad_ingest in (
            ("short", STRONG_INGEST),
            ("CHANGE_ME_32_CHAR_RANDOM_SESSION_SECRET", STRONG_INGEST),
            (STRONG_SESSION, "dev-only-ingest-key-long-enough-123456"),
            (STRONG_SESSION, "super-secret-ingest-key-long-enough-1234"),
            (STRONG_SESSION, "short"),
        ):
            monkeypatch.setenv("SESSION_SECRET", bad_session)
            monkeypatch.setenv("INGEST_API_KEY", bad_ingest)
            get_settings.cache_clear()
            with pytest.raises(RuntimeError) as exc_info:
                create_app()
            # Never leak the rejected secret value inside the error message
            if len(bad_session) >= 8:
                assert bad_session not in str(exc_info.value)
            if len(bad_ingest) >= 8:
                assert bad_ingest not in str(exc_info.value)

        # Strong 32+ char secrets without placeholder words succeed
        monkeypatch.setenv("SESSION_SECRET", STRONG_SESSION)
        monkeypatch.setenv("INGEST_API_KEY", STRONG_INGEST)
        get_settings.cache_clear()
        app = create_app()
        assert app is not None
    get_settings.cache_clear()


def test_strict_csp_and_permissions_policy_headers_and_caddyfile() -> None:
    expected_csp = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; connect-src 'self'; font-src 'self'; "
        "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
    )
    expected_perm = "camera=(), microphone=(), geolocation=(), payment=()"

    with TestClient(create_app()) as c:
        r = c.get("/api/v1/health")
        assert r.headers.get("content-security-policy") == expected_csp
        assert r.headers.get("permissions-policy") == expected_perm

    caddy = (REPO_ROOT / "deploy" / "Caddyfile").read_text(encoding="utf-8")
    assert f'Content-Security-Policy "{expected_csp}"' in caddy
    assert f'Permissions-Policy "{expected_perm}"' in caddy
    assert "Strict-Transport-Security" in caddy
    assert "defer" in caddy


def test_image_bomb_and_magic_byte_guards_block_before_cv2(did_env: dict[str, str]) -> None:
    app = create_app()
    ingest_headers = {"Authorization": f"Bearer {did_env['ingest_key']}"}
    with TestClient(app) as c:
        c.post("/api/v1/auth/login", json={"email": did_env["owner_a"], "password": did_env["password"]}).raise_for_status()

        for label, payload in (
            ("gif_magic", b"GIF89a\x01\x00\x01\x00\x00\x00\x00;"),
            ("html_magic", b"<html><body>not an image</body></html>"),
            ("png_100mp_bomb", _fake_png_header(10000, 10000)),
            ("png_wide_5000px", _fake_png_header(5000, 100)),
            ("jpeg_64mp_bomb", _fake_jpeg_sof(8000, 8000)),
        ):
            r_snap = c.post(
                f"/api/v1/cameras/{did_env['cam_a']}/snapshot",
                files={"file": (f"{label}.png", payload, "image/png")},
            )
            assert r_snap.status_code == 422, f"snapshot {label}: got {r_snap.status_code}"
            r_ref = c.post(
                f"/api/v1/zones/{did_env['shelf_a']}/references",
                data={"reference_type": "full"},
                files={"file": (f"{label}.png", payload, "image/png")},
            )
            assert r_ref.status_code == 422, f"reference {label}: got {r_ref.status_code}"

        # Preview frame JPEG bomb rejected with 422
        r_prev = c.post(
            f"/api/v1/ingest/cameras/{did_env['cam_a']}/preview-frame",
            headers=ingest_headers,
            files={"frame": ("bomb.jpg", _fake_jpeg_sof(8000, 8000), "image/jpeg")},
        )
        assert r_prev.status_code == 422

        # Tiny valid JPEG still passes
        ok, valid_jpg = cv2.imencode(".jpg", np.full((32, 32, 3), 120, dtype=np.uint8))
        assert ok
        r_ok = c.post(
            f"/api/v1/ingest/cameras/{did_env['cam_a']}/preview-frame",
            headers=ingest_headers,
            files={"frame": ("ok.jpg", valid_jpg.tobytes(), "image/jpeg")},
        )
        assert r_ok.status_code == 200


def test_bounded_pydantic_string_lengths_return_422(did_env: dict[str, str]) -> None:
    app = create_app()
    ingest_headers = {"Authorization": f"Bearer {did_env['ingest_key']}"}
    with TestClient(app) as c:
        assert c.post("/api/v1/auth/login", json={"email": "a" * 300 + "@x.local", "password": "x"}).status_code == 422
        assert c.post("/api/v1/auth/login", json={"email": did_env["owner_a"], "password": "p" * 300}).status_code == 422
        assert (
            c.post(
                "/api/v1/ingest/heartbeat",
                headers=ingest_headers,
                json={
                    "camera_id": did_env["cam_a"],
                    "status": "online",
                    "processing_fps": 5.0,
                    "inference_ms_p50": 10.0,
                    "inference_ms_p95": 15.0,
                    "execution_provider": "x" * 100,
                },
            ).status_code
            == 422
        )
        c.post("/api/v1/auth/login", json={"email": did_env["owner_a"], "password": did_env["password"]}).raise_for_status()
        assert c.patch("/api/v1/settings", json={"timezone": "Europe/" + "A" * 100}).status_code == 422


def test_security_audit_log_records_events_and_enforces_rbac_and_tenant_scope(did_env: dict[str, str]) -> None:
    app = create_app()
    with TestClient(app) as c:
        # Failed login for unknown email + known email
        assert c.post("/api/v1/auth/login", json={"email": "ghost@store.local", "password": "WrongSecretPassword!"}).status_code == 401
        assert c.post("/api/v1/auth/login", json={"email": did_env["owner_a"], "password": "WrongOwnerPassword!"}).status_code == 401

        # Successful login + camera create/update/delete + settings update + promo decide
        assert c.post("/api/v1/auth/login", json={"email": did_env["owner_a"], "password": did_env["password"]}).status_code == 200
        cam_id = c.post(
            "/api/v1/cameras",
            json={"name": "Audit Cam", "source_type": "file", "source_ref": "valid.mp4"},
        ).json()["id"]
        assert c.patch(f"/api/v1/cameras/{cam_id}", json={"name": "Audit Cam 2"}).status_code == 200
        assert c.delete(f"/api/v1/cameras/{cam_id}").status_code == 204
        assert c.patch("/api/v1/settings", json={"name": "DID Store A Renamed"}).status_code == 200
        assert (
            c.patch(
                f"/api/v1/promotions/suggestions/{did_env['promo_a']}",
                json={"action": "approve", "decision_note": "Approved in audit test"},
            ).status_code
            == 200
        )

        # Owner reads audit logs
        r_logs = c.get("/api/v1/settings/audit-logs?limit=50")
        assert r_logs.status_code == 200
        body = r_logs.json()
        event_types = {e["event_type"] for e in body["items"]}
        for expected in (
            "auth.login_success",
            "auth.login_failed",
            "camera.created",
            "camera.updated",
            "camera.deleted",
            "settings.updated",
            "promotion.decided",
        ):
            assert expected in event_types, f"Missing audit event {expected} in {event_types}"
        assert "WrongOwnerPassword!" not in r_logs.text
        assert did_env["password"] not in r_logs.text

        # Staff gets 403
        with TestClient(app) as st:
            st.post("/api/v1/auth/login", json={"email": did_env["staff_a"], "password": did_env["password"]}).raise_for_status()
            assert st.get("/api/v1/settings/audit-logs").status_code == 403

        # Store B owner sees ZERO Store A audit events
        with TestClient(app) as ob:
            ob.post("/api/v1/auth/login", json={"email": did_env["owner_b"], "password": did_env["password"]}).raise_for_status()
            rb = ob.get("/api/v1/settings/audit-logs?limit=50")
            assert rb.status_code == 200
            for item in rb.json()["items"]:
                assert item["store_id"] == did_env["store_b"]
                assert item["target_id"] != cam_id
