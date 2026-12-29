from __future__ import annotations

import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend.config import get_settings
from backend.db.session import get_engine
from backend.main import create_app
from backend.services.demo_seed import seed_demo_store

REPO_ROOT = Path(__file__).resolve().parents[2]


def _setup_clean_db() -> str:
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
                "shelf_hysteresis_state, shelf_reference, zone_product, product, zone, camera, "
                'hourly_zone_metric, hourly_store_metric, "user", store RESTART IDENTITY CASCADE'
            )
        )
    engine.dispose()
    return url


def test_demo_seed_triggers_all_3_explainable_promo_rules_and_owner_decisions() -> None:
    url = _setup_clean_db()
    engine = create_engine(url, future=True)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    try:
        with SessionLocal() as db:
            info = seed_demo_store(db, days=60, seed=42)

        client = TestClient(create_app())
        login = client.post(
            "/api/v1/auth/login",
            json={"email": info["owner_email"], "password": info["owner_password"]},
        )
        assert login.status_code == 200

        gen = client.post("/api/v1/promotions/suggestions/generate")
        assert gen.status_code == 200, gen.text
        data = gen.json()
        assert data["status"] == "ok", data["reasons"]
        suggestions = data["suggestions"]
        rule_codes = {s["rule_code"] for s in suggestions}
        assert "FREQUENT_STOCKOUT_NO_PROMO" in rule_codes
        assert "HIGH_DWELL_LOW_SALES" in rule_codes
        assert "QUIET_HOURS_OFFER" in rule_codes

        r1 = [s for s in suggestions if s["rule_code"] == "FREQUENT_STOCKOUT_NO_PROMO"]
        r2 = [s for s in suggestions if s["rule_code"] == "HIGH_DWELL_LOW_SALES"]
        r3 = [s for s in suggestions if s["rule_code"] == "QUIET_HOURS_OFFER"]

        assert any(s["zone_name"] == "Party Snacks Shelf" for s in r1)
        # Rule 1 MUST suppress Rule 2 on Party Snacks Shelf
        assert all(s["zone_name"] != "Party Snacks Shelf" for s in r2)
        assert any(s["zone_name"] == "Premium Coffee Shelf" for s in r2)
        assert any("Tuesday" in s["title"] and "14:00" in s["title"] for s in r3)

        for s in suggestions:
            assert s["is_demo"] is True
            assert s["sample_size_json"]
            assert s["evidence_json"]
            assert "without a matched comparison period" in s["comparison_disclaimer"].lower()

        # Approve first, reject second, verify 409 on repeat decision
        s_approve = suggestions[0]["id"]
        s_reject = suggestions[1]["id"]
        a_res = client.patch(
            f"/api/v1/promotions/suggestions/{s_approve}",
            json={"action": "approve", "decision_note": "Testing next week"},
        )
        assert a_res.status_code == 200
        assert a_res.json()["status"] == "approved"
        assert a_res.json()["decision_note"] == "Testing next week"

        r_res = client.patch(
            f"/api/v1/promotions/suggestions/{s_reject}",
            json={"action": "reject", "decision_note": "Holding price"},
        )
        assert r_res.status_code == 200
        assert r_res.json()["status"] == "rejected"

        assert (
            client.patch(
                f"/api/v1/promotions/suggestions/{s_approve}",
                json={"action": "reject"},
            ).status_code
            == 409
        )
    finally:
        engine.dispose()
        get_settings.cache_clear()
        get_engine.cache_clear()
