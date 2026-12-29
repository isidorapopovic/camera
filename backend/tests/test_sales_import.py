from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.auth.security import hash_password
from backend.db.models import HourlyStoreMetric, SalesImportBatch, SalesLine, Store, User
from backend.main import create_app


def _seed(db: Session) -> tuple[Store, User, User]:
    store = Store(
        id=uuid4(),
        name="Sales Test Market",
        timezone="Europe/Belgrade",
        open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []},
        is_demo=False,
    )
    db.add(store)
    db.flush()
    owner = User(
        id=uuid4(),
        store_id=store.id,
        email="sales-owner@test.local",
        password_hash=hash_password("OwnerPass!2026"),
        role="owner",
        is_active=True,
    )
    staff = User(
        id=uuid4(),
        store_id=store.id,
        email="sales-staff@test.local",
        password_hash=hash_password("StaffPass!2026"),
        role="staff",
        is_active=True,
    )
    db.add_all([owner, staff])
    db.commit()
    return store, owner, staff


def _login(client: TestClient, email: str, password: str) -> None:
    assert client.post("/api/v1/auth/login", json={"email": email, "password": password}).status_code == 200


def test_valid_csv_with_bom_imports_and_updates_hourly_sales(clean_db: Session) -> None:
    store, _owner, _staff = _seed(clean_db)
    csv_text = (
        "\ufefftimestamp,store_id,transaction_id,sku,product_name,category,quantity,unit_price,discount\n"
        f"2026-12-29T10:15:00Z,{store.id},TX-1,SKU-A,Coffee 500g,Coffee,2,10.00,1.00\n"
        f"2026-12-29T10:25:00Z,{store.id},TX-2,SKU-A,Coffee 500g,Coffee,-1,10.00,0.00\n"
    )
    client = TestClient(create_app())
    _login(client, "sales-owner@test.local", "OwnerPass!2026")

    resp = client.post(
        "/api/v1/sales/imports",
        files={"file": ("sales.csv", csv_text.encode("utf-8"), "text/csv")},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["row_count"] == 2
    assert body["imported_count"] == 2
    assert body["duplicate_count"] == 0
    assert body["error_count"] == 0

    clean_db.expire_all()
    sm = clean_db.execute(
        select(HourlyStoreMetric).where(HourlyStoreMetric.store_id == store.id)
    ).scalar_one()
    # Net units: 2 + (-1) = 1; net amount: (20 - 1) + (-10) = 9.00; 2 txns
    assert sm.sales_units == Decimal("1.000")
    assert sm.sales_net_amount == Decimal("9.00")
    assert sm.transaction_count == 2


def test_naive_timestamp_converted_using_store_timezone_including_dst(clean_db: Session) -> None:
    store, _owner, _staff = _seed(clean_db)
    csv_text = (
        "timestamp,store_id,transaction_id,sku,product_name,category,quantity,unit_price,discount\n"
        f"2026-07-15T12:00:00,{store.id},TX-SUM,SKU-1,Water,Bev,1,2.00,0.00\n"
        f"2026-12-15T12:00:00,{store.id},TX-WIN,SKU-1,Water,Bev,1,2.00,0.00\n"
    )
    client = TestClient(create_app())
    _login(client, "sales-owner@test.local", "OwnerPass!2026")
    resp = client.post(
        "/api/v1/sales/imports",
        files={"file": ("dst.csv", csv_text.encode("utf-8"), "text/csv")},
    )
    assert resp.status_code == 201, resp.text

    lines = clean_db.execute(select(SalesLine).order_by(SalesLine.occurred_at_utc)).scalars().all()
    assert len(lines) == 2
    # Belgrade summer CEST = UTC+2 -> 10:00Z; winter CET = UTC+1 -> 11:00Z
    assert lines[0].occurred_at_utc == datetime(2026, 7, 15, 10, 0, tzinfo=timezone.utc)
    assert lines[1].occurred_at_utc == datetime(2026, 12, 15, 11, 0, tzinfo=timezone.utc)


def test_dry_run_reports_row_errors_without_writing_db(clean_db: Session) -> None:
    store, _owner, _staff = _seed(clean_db)
    csv_text = (
        "timestamp,store_id,transaction_id,sku,product_name,category,quantity,unit_price,discount\n"
        f"not-a-date,{store.id},TX-1,SKU-1,Water,Bev,1,2.00,0.00\n"
        f"2026-12-29T10:00:00Z,{store.id},TX-2,SKU-1,Water,Bev,0,2.00,0.00\n"
    )
    client = TestClient(create_app())
    _login(client, "sales-owner@test.local", "OwnerPass!2026")
    resp = client.post(
        "/api/v1/sales/imports?dry_run=true",
        files={"file": ("bad.csv", csv_text.encode("utf-8"), "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["row_count"] == 2
    assert body["valid_count"] == 0
    assert body["error_count"] == 2
    codes = {e["code"] for e in body["errors"]}
    assert "INVALID_TIMESTAMP" in codes
    assert "INVALID_QUANTITY" in codes
    assert clean_db.scalar(select(func.count()).select_from(SalesImportBatch)) == 0
    assert clean_db.scalar(select(func.count()).select_from(SalesLine)) == 0


def test_atomic_rollback_on_single_invalid_row(clean_db: Session) -> None:
    store, _owner, _staff = _seed(clean_db)
    csv_text = (
        "timestamp,store_id,transaction_id,sku,product_name,category,quantity,unit_price,discount\n"
        f"2026-12-29T10:00:00Z,{store.id},TX-OK,SKU-1,Water,Bev,1,2.00,0.00\n"
        f"2026-12-29T10:05:00Z,{store.id},TX-BAD,SKU-2,Juice,Bev,1,-5.00,0.00\n"
    )
    client = TestClient(create_app())
    _login(client, "sales-owner@test.local", "OwnerPass!2026")
    resp = client.post(
        "/api/v1/sales/imports",
        files={"file": ("atomic.csv", csv_text.encode("utf-8"), "text/csv")},
    )
    assert resp.status_code == 422
    assert clean_db.scalar(select(func.count()).select_from(SalesImportBatch)) == 0
    assert clean_db.scalar(select(func.count()).select_from(SalesLine)) == 0


def test_identical_file_sha256_returns_409(clean_db: Session) -> None:
    store, _owner, _staff = _seed(clean_db)
    csv_bytes = (
        "timestamp,store_id,transaction_id,sku,product_name,category,quantity,unit_price,discount\n"
        f"2026-12-29T10:00:00Z,{store.id},TX-1,SKU-1,Water,Bev,1,2.00,0.00\n"
    ).encode("utf-8")
    client = TestClient(create_app())
    _login(client, "sales-owner@test.local", "OwnerPass!2026")
    assert client.post("/api/v1/sales/imports", files={"file": ("a.csv", csv_bytes, "text/csv")}).status_code == 201
    assert client.post("/api/v1/sales/imports", files={"file": ("a.csv", csv_bytes, "text/csv")}).status_code == 409


def test_reordered_duplicate_rows_skipped_while_repeat_pos_scan_preserved(clean_db: Session) -> None:
    store, _owner, _staff = _seed(clean_db)
    # Two identical scans in TX-DUP -> BOTH kept via occurrence_index 0 and 1.
    csv1 = (
        "timestamp,store_id,transaction_id,sku,product_name,category,quantity,unit_price,discount\n"
        f"2026-12-29T10:00:00Z,{store.id},TX-DUP,SKU-1,Water,Bev,1,2.00,0.00\n"
        f"2026-12-29T10:00:00Z,{store.id},TX-DUP,SKU-1,Water,Bev,1,2.00,0.00\n"
        f"2026-12-29T10:01:00Z,{store.id},TX-OTHER,SKU-2,Chips,Snacks,1,3.00,0.00\n"
    ).encode("utf-8")
    # Reordered rows -> different file_sha256, identical line_dedup_hashes -> 0 new rows.
    csv2 = (
        "timestamp,store_id,transaction_id,sku,product_name,category,quantity,unit_price,discount\n"
        f"2026-12-29T10:01:00Z,{store.id},TX-OTHER,SKU-2,Chips,Snacks,1,3.00,0.00\n"
        f"2026-12-29T10:00:00Z,{store.id},TX-DUP,SKU-1,Water,Bev,1,2.00,0.00\n"
        f"2026-12-29T10:00:00Z,{store.id},TX-DUP,SKU-1,Water,Bev,1,2.00,0.00\n"
    ).encode("utf-8")

    client = TestClient(create_app())
    _login(client, "sales-owner@test.local", "OwnerPass!2026")
    r1 = client.post("/api/v1/sales/imports", files={"file": ("c1.csv", csv1, "text/csv")})
    assert r1.status_code == 201
    assert r1.json()["imported_count"] == 3

    r2 = client.post("/api/v1/sales/imports", files={"file": ("c2.csv", csv2, "text/csv")})
    assert r2.status_code == 201
    assert r2.json()["imported_count"] == 0
    assert r2.json()["duplicate_count"] == 3
    assert clean_db.scalar(select(func.count()).select_from(SalesLine)) == 3


def test_mismatched_store_id_and_negative_price_rejected(clean_db: Session) -> None:
    store, _owner, _staff = _seed(clean_db)
    csv_text = (
        "timestamp,store_id,transaction_id,sku,product_name,category,quantity,unit_price,discount\n"
        f"2026-12-29T10:00:00Z,{uuid4()},TX-1,SKU-1,Water,Bev,1,2.00,0.00\n"
        f"2026-12-29T10:00:00Z,{store.id},TX-2,SKU-1,Water,Bev,1,-1.00,0.00\n"
    )
    client = TestClient(create_app())
    _login(client, "sales-owner@test.local", "OwnerPass!2026")
    resp = client.post(
        "/api/v1/sales/imports?dry_run=true",
        files={"file": ("err.csv", csv_text.encode("utf-8"), "text/csv")},
    )
    assert resp.status_code == 200
    codes = {e["code"] for e in resp.json()["errors"]}
    assert "STORE_MISMATCH" in codes
    assert "INVALID_PRICE" in codes


def test_staff_gets_403_uploading_csv(clean_db: Session) -> None:
    store, _owner, _staff = _seed(clean_db)
    csv_bytes = (
        "timestamp,store_id,transaction_id,sku,product_name,category,quantity,unit_price,discount\n"
        f"2026-12-29T10:00:00Z,{store.id},TX-1,SKU-1,Water,Bev,1,2.00,0.00\n"
    ).encode("utf-8")
    client = TestClient(create_app())
    _login(client, "sales-staff@test.local", "StaffPass!2026")
    assert client.post("/api/v1/sales/imports", files={"file": ("s.csv", csv_bytes, "text/csv")}).status_code == 403
