from __future__ import annotations

from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.db.models import Store, User
from backend.main import create_app
from backend.services.sandbox_bootstrap import (
    SANDBOX_OWNER_EMAIL,
    SANDBOX_STORE_NAME,
    ensure_pilot_sandbox_store,
)


def test_ensure_pilot_sandbox_store_is_non_demo_and_idempotent(clean_db: Session) -> None:
    demo_store = Store(
        id=uuid4(),
        name="ShelfSense Demo Market",
        timezone="Europe/Belgrade",
        open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []},
        is_demo=True,
    )
    clean_db.add(demo_store)
    clean_db.commit()

    store1, user1 = ensure_pilot_sandbox_store(clean_db, password="SandboxTest!2026")
    store2, user2 = ensure_pilot_sandbox_store(clean_db, password="SandboxTest!2026")

    assert store1.id == store2.id
    assert user1.id == user2.id
    assert store1.name == SANDBOX_STORE_NAME
    assert store1.is_demo is False
    assert store1.timezone == "Europe/Belgrade"
    assert user1.email == SANDBOX_OWNER_EMAIL
    assert user1.role == "owner"

    assert clean_db.scalar(select(func.count(Store.id)).where(Store.name == SANDBOX_STORE_NAME)) == 1
    assert clean_db.get(Store, demo_store.id).is_demo is True

    client = TestClient(create_app())
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": SANDBOX_OWNER_EMAIL, "password": "SandboxTest!2026"},
    )
    assert login_resp.status_code == 200
    assert login_resp.json()["role"] == "owner"
    assert login_resp.json()["store_id"] == str(store1.id)
