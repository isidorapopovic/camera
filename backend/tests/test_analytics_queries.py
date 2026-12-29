from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.auth.security import hash_password
from backend.db.models import (
    Camera,
    HourlyStoreMetric,
    HourlyZoneMetric,
    Product,
    SalesImportBatch,
    SalesLine,
    SalesTransaction,
    Store,
    User,
    Zone,
    ZoneProduct,
)
from backend.main import create_app


def _seed(db: Session) -> tuple[Store, User, Camera, Zone, Zone]:
    store = Store(
        id=uuid4(),
        name="Analytics Store",
        timezone="Europe/Belgrade",
        open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []},
        is_demo=False,
    )
    db.add(store)
    db.flush()
    owner = User(
        id=uuid4(),
        store_id=store.id,
        email="an-owner@test.local",
        password_hash=hash_password("OwnerPass!2026"),
        role="owner",
        is_active=True,
    )
    cam = Camera(
        id=uuid4(),
        store_id=store.id,
        name="Main Cam",
        source_type="file",
        source_ref="main.mp4",
        status="online",
    )
    db.add_all([owner, cam])
    db.flush()
    zone_a = Zone(
        id=uuid4(),
        store_id=store.id,
        camera_id=cam.id,
        name="=CMD() Primary Shelf",
        zone_type="shelf",
        polygon_norm=[[0.1, 0.2], [0.4, 0.2], [0.4, 0.6], [0.1, 0.6]],
    )
    zone_b = Zone(
        id=uuid4(),
        store_id=store.id,
        camera_id=cam.id,
        name="+SUM(1,2) Secondary Shelf",
        zone_type="shelf",
        polygon_norm=[[0.5, 0.2], [0.8, 0.2], [0.8, 0.6], [0.5, 0.6]],
    )
    db.add_all([zone_a, zone_b])
    db.commit()
    return store, owner, cam, zone_a, zone_b


def _login(client: TestClient) -> None:
    assert client.post("/api/v1/auth/login", json={"email": "an-owner@test.local", "password": "OwnerPass!2026"}).status_code == 200


def test_overview_groups_by_store_timezone_day_not_utc(clean_db: Session) -> None:
    store, _owner, _cam, _za, _zb = _seed(clean_db)
    # 2026-12-28T23:00:00Z is 2026-12-29T00:00:00+01:00 in Europe/Belgrade!
    clean_db.add(
        HourlyStoreMetric(
            store_id=store.id,
            bucket_start_utc=datetime(2026, 12, 28, 23, 0, tzinfo=timezone.utc),
            visits_inward=14,
            visits_outward=12,
            valid_camera_minutes=60,
            unknown_minutes=0,
        )
    )
    clean_db.commit()

    client = TestClient(create_app())
    _login(client)
    resp = client.get("/api/v1/analytics/overview?from=2026-12-29&to=2026-12-29&granularity=day")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["store_timezone"] == "Europe/Belgrade"
    assert len(data["series"]) == 1
    assert data["series"][0]["bucket"] == "2026-12-29"
    assert data["series"][0]["visits_inward"] == 14
    assert data["series"][0]["is_unknown"] is False


def test_zero_valid_minutes_returns_is_unknown_true_not_zero(clean_db: Session) -> None:
    store, _owner, _cam, zone_a, _zb = _seed(clean_db)
    clean_db.add(
        HourlyStoreMetric(
            store_id=store.id,
            bucket_start_utc=datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc),
            visits_inward=0,
            valid_camera_minutes=0,
            unknown_minutes=60,
        )
    )
    clean_db.add(
        HourlyZoneMetric(
            store_id=store.id,
            zone_id=zone_a.id,
            bucket_start_utc=datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc),
            stops_count=0,
            valid_camera_minutes=0,
            unknown_minutes=60,
        )
    )
    clean_db.commit()

    client = TestClient(create_app())
    _login(client)
    ov = client.get("/api/v1/analytics/overview?from=2026-12-29&to=2026-12-29&granularity=hour").json()
    assert len(ov["series"]) == 1
    assert ov["series"][0]["is_unknown"] is True
    assert ov["series"][0]["visits_inward"] is None

    zs = client.get("/api/v1/analytics/zones?from=2026-12-29&to=2026-12-29").json()
    za_row = next(r for r in zs if r["zone_id"] == str(zone_a.id))
    assert za_row["is_unknown"] is True


def test_multi_zone_sku_never_inflates_store_total_and_flags_shared_badge(clean_db: Session) -> None:
    store, owner, _cam, zone_a, zone_b = _seed(clean_db)
    prod = Product(id=uuid4(), store_id=store.id, sku="SKU-SHARED", name="Shared Coffee", category="Coffee")
    batch = SalesImportBatch(
        id=uuid4(),
        store_id=store.id,
        uploaded_by_user_id=owner.id,
        filename="s.csv",
        file_sha256="abc",
        row_count=1,
        imported_count=1,
        error_count=0,
        status="completed",
    )
    tx = SalesTransaction(
        id=uuid4(),
        store_id=store.id,
        external_transaction_id="TX-SH-1",
        occurred_at_utc=datetime(2026, 12, 29, 11, 0, tzinfo=timezone.utc),
        import_batch_id=batch.id,
    )
    clean_db.add_all([prod, batch, tx])
    clean_db.flush()
    clean_db.add_all([
        ZoneProduct(zone_id=zone_a.id, product_id=prod.id, is_primary=True),
        ZoneProduct(zone_id=zone_b.id, product_id=prod.id, is_primary=False),
        SalesLine(
            store_id=store.id,
            transaction_id=tx.id,
            product_id=prod.id,
            sku="SKU-SHARED",
            product_name="Shared Coffee",
            category="Coffee",
            quantity=Decimal("10.000"),
            unit_price=Decimal("5.00"),
            discount=Decimal("0.00"),
            net_amount=Decimal("50.00"),
            line_dedup_hash="h-shared-1",
            occurred_at_utc=datetime(2026, 12, 29, 11, 0, tzinfo=timezone.utc),
        ),
        HourlyZoneMetric(
            store_id=store.id,
            zone_id=zone_a.id,
            bucket_start_utc=datetime(2026, 12, 29, 11, 0, tzinfo=timezone.utc),
            stops_count=50,
            engaged_count=10,
            total_dwell_sec=Decimal("400.00"),
            valid_camera_minutes=60,
        ),
        HourlyZoneMetric(
            store_id=store.id,
            zone_id=zone_b.id,
            bucket_start_utc=datetime(2026, 12, 29, 11, 0, tzinfo=timezone.utc),
            stops_count=20,
            engaged_count=5,
            total_dwell_sec=Decimal("120.00"),
            valid_camera_minutes=60,
        ),
    ])
    clean_db.commit()

    client = TestClient(create_app())
    _login(client)
    resp = client.get("/api/v1/sales/comparison?from=2026-12-29&to=2026-12-29")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # Store total counts ONCE (10 units, 50.00), never 20 units / 100.00!
    assert Decimal(str(body["store_total_units"])) == Decimal("10.000")
    assert Decimal(str(body["store_total_net_amount"])) == Decimal("50.00")
    assert "not an individual conversion rate" in body["disclaimer"].lower()

    row_a = next(r for r in body["rows"] if r["zone_id"] == str(zone_a.id))
    row_b = next(r for r in body["rows"] if r["zone_id"] == str(zone_b.id))
    assert Decimal(str(row_a["units_sold"])) == Decimal("10.000")
    assert row_a["units_per_100_stops"] == 20.0
    assert row_a["shared_sku_count"] == 1
    assert row_a["shared_badge"] is not None

    assert Decimal(str(row_b["units_sold"])) == Decimal("0")
    assert row_b["secondary_sku_count"] == 1
    assert row_b["shared_badge"] is not None


def test_csv_export_escapes_formula_prefixes_and_includes_disclaimer(clean_db: Session) -> None:
    store, _owner, _cam, zone_a, zone_b = _seed(clean_db)
    clean_db.add(
        HourlyZoneMetric(
            store_id=store.id,
            zone_id=zone_a.id,
            bucket_start_utc=datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc),
            stops_count=5,
            valid_camera_minutes=60,
        )
    )
    clean_db.commit()

    client = TestClient(create_app())
    _login(client)
    resp = client.get("/api/v1/analytics/export.csv?dataset=sales_comparison&from=2026-12-29&to=2026-12-29")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
    text = resp.text
    assert "'=CMD() Primary Shelf" in text
    assert "'+SUM(1,2) Secondary Shelf" in text
    assert "not an individual conversion rate" in text.lower()
