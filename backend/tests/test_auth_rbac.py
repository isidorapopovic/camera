from __future__ import annotations

from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.auth.security import hash_password, hash_session_token, verify_ingest_bearer
from backend.config import get_settings
from backend.db.models import Store, User, UserSession
from backend.main import create_app


def _seed_users(db: Session) -> tuple[Store, User, User]:
    store = Store(
        id=uuid4(),
        name="Auth Test Store",
        timezone="Europe/Belgrade",
        open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []},
        is_demo=True,
    )
    owner = User(
        id=uuid4(),
        store_id=store.id,
        email="owner@test.local",
        password_hash=hash_password("OwnerPass!123"),
        role="owner",
        is_active=True,
    )
    staff = User(
        id=uuid4(),
        store_id=store.id,
        email="staff@test.local",
        password_hash=hash_password("StaffPass!123"),
        role="staff",
        is_active=True,
    )
    db.add(store)
    db.flush()
    db.add_all([owner, staff])
    db.commit()
    return store, owner, staff


def test_login_sets_httponly_samesite_lax_cookie_and_hashes_token_in_db(clean_db: Session) -> None:
    _seed_users(clean_db)
    app = create_app()
    client = TestClient(app)

    resp = client.post("/api/v1/auth/login", json={"email": "OWNER@test.local", "password": "OwnerPass!123"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["role"] == "owner"
    assert "password_hash" not in body

    set_cookie = resp.headers.get("set-cookie", "").lower()
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie

    raw_token = resp.cookies.get("shelfsense_session")
    assert raw_token
    sess_row = clean_db.execute(select(UserSession)).scalar_one()
    assert sess_row.token_hash != raw_token
    assert sess_row.token_hash == hash_session_token(raw_token)


def test_wrong_password_returns_401(clean_db: Session) -> None:
    _seed_users(clean_db)
    client = TestClient(create_app())
    resp = client.post("/api/v1/auth/login", json={"email": "owner@test.local", "password": "WrongPassword"})
    assert resp.status_code == 401


def test_logout_revokes_session_row(clean_db: Session) -> None:
    _seed_users(clean_db)
    client = TestClient(create_app())
    assert client.post("/api/v1/auth/login", json={"email": "owner@test.local", "password": "OwnerPass!123"}).status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 200

    out = client.post("/api/v1/auth/logout")
    assert out.status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401
    assert clean_db.execute(select(UserSession)).all() == []


def test_staff_blocked_from_owner_route_with_403(clean_db: Session) -> None:
    _seed_users(clean_db)
    client = TestClient(create_app())
    assert client.post("/api/v1/auth/login", json={"email": "staff@test.local", "password": "StaffPass!123"}).status_code == 200
    assert client.get("/api/v1/stores/current").status_code == 200
    assert client.get("/api/v1/stores/current/owner-check").status_code == 403


def test_ingest_key_rejected_on_human_route_and_cookie_rejected_on_ingest_route(clean_db: Session) -> None:
    _seed_users(clean_db)
    settings = get_settings()
    client = TestClient(create_app())

    # Bearer INGEST_API_KEY MUST fail on human route
    human_resp = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {settings.ingest_api_key}"},
    )
    assert human_resp.status_code == 401

    # Human cookie MUST fail on ingest route
    assert client.post("/api/v1/auth/login", json={"email": "owner@test.local", "password": "OwnerPass!123"}).status_code == 200
    assert client.post("/api/v1/ingest/ping").status_code == 401

    # Valid INGEST_API_KEY succeeds on ingest route
    ok = client.post(
        "/api/v1/ingest/ping",
        headers={"Authorization": f"Bearer {settings.ingest_api_key}"},
    )
    assert ok.status_code == 200
    assert ok.json() == {"ok": True}


def test_empty_ingest_api_key_is_rejected(clean_db: Session, monkeypatch) -> None:
    assert verify_ingest_bearer("", "") is False
    assert verify_ingest_bearer("anything", "") is False
    monkeypatch.setenv("INGEST_API_KEY", "")
    get_settings.cache_clear()
    try:
        client = TestClient(create_app())
        resp = client.post("/api/v1/ingest/ping", headers={"Authorization": "Bearer "})
        assert resp.status_code == 401
    finally:
        get_settings.cache_clear()
