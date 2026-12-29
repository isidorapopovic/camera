from __future__ import annotations

import json
import logging
from io import StringIO
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.auth.security import hash_password
from backend.config import get_settings
from backend.db.models import Store, User
from backend.logging import JsonLogFormatter, SecretRedactingFilter
from backend.main import create_app


def test_health_endpoint_ok_and_exposes_no_secrets(clean_db: Session) -> None:
    settings = get_settings()
    client = TestClient(create_app())
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    text = resp.text
    data = resp.json()
    assert data["status"] == "ok"
    assert data["db_ok"] is True
    assert "cameras" in data
    assert "version" in data
    for secret in (settings.postgres_password, settings.session_secret, settings.ingest_api_key):
        if secret:
            assert secret not in text


def test_store_current_requires_auth(clean_db: Session) -> None:
    store = Store(
        id=uuid4(),
        name="Ops Store",
        timezone="Europe/Belgrade",
        open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []},
        is_demo=True,
    )
    owner = User(
        id=uuid4(),
        store_id=store.id,
        email="owner2@test.local",
        password_hash=hash_password("Pass!12345"),
        role="owner",
        is_active=True,
    )
    clean_db.add(store)
    clean_db.flush()
    clean_db.add(owner)
    clean_db.commit()

    client = TestClient(create_app())
    assert client.get("/api/v1/stores/current").status_code == 401
    assert client.post("/api/v1/auth/login", json={"email": "owner2@test.local", "password": "Pass!12345"}).status_code == 200
    resp = client.get("/api/v1/stores/current")
    assert resp.status_code == 200
    body = resp.json()
    assert body["timezone"] == "Europe/Belgrade"
    assert body["is_demo"] is True


def test_secret_redacting_filter_scrubs_secrets_and_rtsp_passwords() -> None:
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonLogFormatter())
    handler.addFilter(
        SecretRedactingFilter(
            secrets=["super-db-pass", "super-session-secret", "super-ingest-key"]
        )
    )
    logger = logging.getLogger("shelfsense.test.redact")
    logger.handlers = [handler]
    logger.setLevel(logging.INFO)
    logger.propagate = False

    logger.info(
        "connecting db=super-db-pass key=super-ingest-key sess=super-session-secret cam=rtsp://admin:camsecret@10.0.0.5:554/stream1"
    )
    raw = stream.getvalue()
    parsed = json.loads(raw)
    msg = parsed["message"]
    assert "super-db-pass" not in raw
    assert "super-ingest-key" not in raw
    assert "super-session-secret" not in raw
    assert "camsecret" not in raw
    assert "rtsp://***:***@10.0.0.5:554/stream1" in msg
