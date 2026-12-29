from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.db.models import (
    Alert,
    Camera,
    HourlyStoreMetric,
    HourlyZoneMetric,
    Product,
    SalesLine,
    Store,
    User,
    Zone,
    ZoneProduct,
)
from backend.main import create_app
from backend.services.demo_seed import seed_demo_store


def _table_counts(db: Session) -> dict[str, int]:
    return {
        "store": db.execute(select(func.count()).select_from(Store)).scalar_one(),
        "user": db.execute(select(func.count()).select_from(User)).scalar_one(),
        "camera": db.execute(select(func.count()).select_from(Camera)).scalar_one(),
        "zone": db.execute(select(func.count()).select_from(Zone)).scalar_one(),
        "product": db.execute(select(func.count()).select_from(Product)).scalar_one(),
        "zone_product": db.execute(select(func.count()).select_from(ZoneProduct)).scalar_one(),
        "hourly_store": db.execute(select(func.count()).select_from(HourlyStoreMetric)).scalar_one(),
        "hourly_zone": db.execute(select(func.count()).select_from(HourlyZoneMetric)).scalar_one(),
        "sales_line": db.execute(select(func.count()).select_from(SalesLine)).scalar_one(),
        "alert": db.execute(select(func.count()).select_from(Alert)).scalar_one(),
    }


def test_demo_seed_is_idempotent_and_flags_is_demo(clean_db: Session) -> None:
    seed_demo_store(clean_db, days=60, seed=42)
    counts_first = _table_counts(clean_db)
    assert counts_first["store"] == 1
    assert counts_first["user"] == 2
    assert counts_first["camera"] == 2
    assert counts_first["zone"] == 7  # 1 entrance_line + 3 aisle + 3 shelf
    assert counts_first["product"] == 8
    assert counts_first["hourly_store"] > 500
    assert counts_first["sales_line"] > 500

    # Re-running with same parameters must produce identical counts
    seed_demo_store(clean_db, days=60, seed=42)
    assert _table_counts(clean_db) == counts_first

    store = clean_db.execute(select(Store)).scalar_one()
    assert store.is_demo is True
    assert store.timezone == "Europe/Belgrade"
    assert "closed_dates" in store.open_hours_json

    # Engineered frequent-stockout pattern: >= 3 shelf_empty alerts in last 14 days
    cutoff = datetime.now(tz=timezone.utc) - timedelta(days=14)
    recent_empty = clean_db.execute(
        select(func.count())
        .select_from(Alert)
        .where(Alert.alert_type == "shelf_empty", Alert.opened_at_utc >= cutoff, Alert.status != "false_alarm")
    ).scalar_one()
    assert recent_empty >= 3


def test_demo_seed_users_can_log_in(clean_db: Session) -> None:
    result = seed_demo_store(clean_db, days=14, seed=7)
    client = TestClient(create_app())
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": result["owner_email"], "password": result["owner_password"]},
    )
    assert resp.status_code == 200
    assert resp.json()["role"] == "owner"

    client2 = TestClient(create_app())
    resp2 = client2.post(
        "/api/v1/auth/login",
        json={"email": result["staff_email"], "password": result["staff_password"]},
    )
    assert resp2.status_code == 200
    assert resp2.json()["role"] == "staff"


def test_demo_seed_refuses_to_overwrite_non_demo_store(clean_db: Session) -> None:
    real_store = Store(
        id=uuid4(),
        name="Real Store",
        timezone="Europe/Belgrade",
        open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []},
        is_demo=False,
    )
    clean_db.add(real_store)
    clean_db.commit()
    with pytest.raises(RuntimeError, match="non-demo"):
        seed_demo_store(clean_db, days=14, seed=42)
