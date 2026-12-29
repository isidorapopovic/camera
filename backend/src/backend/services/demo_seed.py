from __future__ import annotations

import argparse
import hashlib
import random
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.auth.security import hash_password
from backend.config import get_settings
from backend.db.models import (
    Alert,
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
from backend.db.session import get_session_factory

_NS = UUID("8b7d4c0e-2b9a-4f3a-9e0d-4c8d1f2a3b4c")


def _det_uuid(key: str) -> UUID:
    return uuid5(_NS, key)


def seed_demo_store(db: Session, days: int = 60, seed: int = 42) -> dict[str, str]:
    """Deterministically seed an idempotent synthetic Demo Mode store (is_demo = True)."""
    settings = get_settings()
    if not settings.demo_seed_owner_password or not settings.demo_seed_staff_password:
        raise RuntimeError(
            "DEMO_SEED_OWNER_PASSWORD and DEMO_SEED_STAFF_PASSWORD must be set via environment variables."
        )
    existing_real = db.execute(select(Store).where(Store.is_demo.is_(False))).first()
    if existing_real is not None:
        raise RuntimeError("Refusing to run demo seeder when a non-demo store exists.")

    rng = random.Random(seed)
    store_id = _det_uuid("demo-store-01")
    store_tz = "Europe/Belgrade"
    tz = ZoneInfo(store_tz)

    if db.get(Store, store_id) is None:
        store = Store(
            id=store_id,
            name="ShelfSense Demo Market",
            timezone=store_tz,
            event_retention_days=30,
            dwell_stop_sec=Decimal("3.00"),
            dwell_engaged_sec=Decimal("15.00"),
            open_hours_json={
                "mon": [["08:00", "21:00"]],
                "tue": [["08:00", "21:00"]],
                "wed": [["08:00", "21:00"]],
                "thu": [["08:00", "21:00"]],
                "fri": [["08:00", "21:00"]],
                "sat": [["09:00", "20:00"]],
                "sun": [["09:00", "18:00"]],
                "closed_dates": ["2026-12-25", "2026-01-01"],
            },
            promo_config_json={},
            save_blurred_alert_snapshots=True,
            is_demo=True,
        )
        db.add(store)
        db.flush()

    owner_email = settings.demo_seed_owner_email.strip().lower()
    staff_email = settings.demo_seed_staff_email.strip().lower()
    owner_id = _det_uuid("demo-user-owner")
    staff_id = _det_uuid("demo-user-staff")

    if db.get(User, owner_id) is None:
        db.add(
            User(
                id=owner_id,
                store_id=store_id,
                email=owner_email,
                password_hash=hash_password(settings.demo_seed_owner_password),
                role="owner",
                is_active=True,
            )
        )
    if db.get(User, staff_id) is None:
        db.add(
            User(
                id=staff_id,
                store_id=store_id,
                email=staff_email,
                password_hash=hash_password(settings.demo_seed_staff_password),
                role="staff",
                is_active=True,
            )
        )

    cam_ent_id = _det_uuid("demo-cam-entrance")
    cam_aisle_id = _det_uuid("demo-cam-aisle")
    for cid, cname, ref in (
        (cam_ent_id, "Front Entrance (Demo)", "local_clips/demo_entrance.mp4"),
        (cam_aisle_id, "Center Aisle & Shelves (Demo)", "local_clips/demo_aisle.mp4"),
    ):
        if db.get(Camera, cid) is None:
            db.add(
                Camera(
                    id=cid,
                    store_id=store_id,
                    name=cname,
                    source_type="file",
                    source_ref=ref,
                    target_person_fps=Decimal("6.00"),
                    shelf_check_interval_sec=45,
                    status="online",
                    last_heartbeat_utc=datetime.now(tz=timezone.utc),
                    is_demo=True,
                )
            )
    db.flush()

    zones_spec = [
        ("demo-zone-ent", cam_ent_id, "Main Entrance Line", "entrance_line", [[0.15, 0.55], [0.85, 0.55]], [0.0, 1.0]),
        ("demo-zone-aisle-bev", cam_aisle_id, "Beverage Aisle", "aisle", [[0.08, 0.22], [0.42, 0.22], [0.42, 0.85], [0.08, 0.85]], None),
        ("demo-zone-aisle-coffee", cam_aisle_id, "Specialty Coffee Aisle", "aisle", [[0.45, 0.22], [0.72, 0.22], [0.72, 0.85], [0.45, 0.85]], None),
        ("demo-zone-aisle-snacks", cam_aisle_id, "Snacks Aisle", "aisle", [[0.74, 0.22], [0.95, 0.22], [0.95, 0.85], [0.74, 0.85]], None),
        ("demo-zone-shelf-water", cam_aisle_id, "Sparkling Water Shelf", "shelf", [[0.10, 0.25], [0.40, 0.25], [0.40, 0.52], [0.10, 0.52]], None),
        ("demo-zone-shelf-coffee", cam_aisle_id, "Premium Coffee Shelf", "shelf", [[0.47, 0.25], [0.70, 0.25], [0.70, 0.52], [0.47, 0.52]], None),
        ("demo-zone-shelf-chips", cam_aisle_id, "Party Snacks Shelf", "shelf", [[0.76, 0.25], [0.94, 0.25], [0.94, 0.52], [0.76, 0.52]], None),
    ]
    zone_ids: dict[str, UUID] = {}
    for zkey, cid, name, ztype, poly, vec in zones_spec:
        zid = _det_uuid(zkey)
        zone_ids[zkey] = zid
        if db.get(Zone, zid) is None:
            db.add(
                Zone(
                    id=zid,
                    store_id=store_id,
                    camera_id=cid,
                    name=name,
                    zone_type=ztype,
                    polygon_norm=poly,
                    inward_vector=vec,
                    is_active=True,
                    is_demo=True,
                )
            )

    products_spec = [
        ("SKU-WTR-1", "Alpine Sparkling Water 1L", "Beverages", "1.40", "demo-zone-shelf-water", True),
        ("SKU-WTR-2", "Citrus Soda 500ml", "Beverages", "1.80", "demo-zone-shelf-water", True),
        ("SKU-COF-1", "Single-Origin Espresso 500g", "Coffee", "11.90", "demo-zone-shelf-coffee", True),
        ("SKU-COF-2", "Decaf House Roast 250g", "Coffee", "7.50", "demo-zone-shelf-coffee", True),
        ("SKU-SNK-1", "Sea Salt Kettle Chips", "Snacks", "2.60", "demo-zone-shelf-chips", True),
        ("SKU-SNK-2", "Roasted Almonds 200g", "Snacks", "4.20", "demo-zone-shelf-chips", True),
        ("SKU-BRK-1", "Oat Granola Honey 450g", "Breakfast", "4.90", "demo-zone-shelf-coffee", False),
        ("SKU-JUI-1", "Fresh Orange Juice 1L", "Beverages", "3.10", "demo-zone-shelf-water", False),
    ]
    product_ids: dict[str, UUID] = {}
    for sku, pname, cat, _price, zkey, is_prim in products_spec:
        pid = _det_uuid(f"demo-prod-{sku}")
        product_ids[sku] = pid
        if db.get(Product, pid) is None:
            db.add(Product(id=pid, store_id=store_id, sku=sku, name=pname, category=cat, is_active=True, is_demo=True))
        if db.get(ZoneProduct, (zone_ids[zkey], pid)) is None:
            db.flush()
            db.add(ZoneProduct(zone_id=zone_ids[zkey], product_id=pid, is_primary=is_prim))

    db.flush()

    # Check if time-series demo batch already exists (strict idempotency)
    batch_id = _det_uuid(f"demo-batch-{days}-{seed}")
    if db.get(SalesImportBatch, batch_id) is None:
        now_utc = datetime.now(tz=timezone.utc).replace(minute=0, second=0, microsecond=0)
        batch = SalesImportBatch(
            id=batch_id,
            store_id=store_id,
            uploaded_by_user_id=owner_id,
            filename=f"demo_synthetic_{days}d_seed{seed}.csv",
            file_sha256=hashlib.sha256(f"demo-{days}-{seed}".encode()).hexdigest(),
            row_count=0,
            imported_count=0,
            error_count=0,
            status="completed",
            is_demo=True,
        )
        db.add(batch)
        db.flush()

        dwell_zone_keys = [
            "demo-zone-aisle-bev",
            "demo-zone-aisle-coffee",
            "demo-zone-aisle-snacks",
            "demo-zone-shelf-water",
            "demo-zone-shelf-coffee",
            "demo-zone-shelf-chips",
        ]
        line_count = 0
        for d in range(days, 0, -1):
            day_utc = now_utc - timedelta(days=d)
            for h_offset in range(8, 21):
                local_dt = day_utc.astimezone(tz).replace(hour=h_offset, minute=0, second=0, microsecond=0)
                bucket_utc = local_dt.astimezone(timezone.utc)
                is_quiet = local_dt.weekday() == 1 and local_dt.hour in (14, 15)  # Engineered quiet Tue 14:00-15:59
                visits_in = rng.randint(4, 9) if is_quiet else rng.randint(24, 52)
                visits_out = max(0, visits_in - rng.randint(0, 3))

                # Sales lines (only 1-2 representative txns per hour to keep seed fast & clean)
                tx_id = _det_uuid(f"demo-tx-{d}-{h_offset}")
                db.add(
                    SalesTransaction(
                        id=tx_id,
                        store_id=store_id,
                        external_transaction_id=f"DEMO-{d:03d}-{h_offset:02d}",
                        occurred_at_utc=bucket_utc,
                        import_batch_id=batch_id,
                        is_demo=True,
                    )
                )
                db.flush()

                hour_units = Decimal("0.000")
                hour_amount = Decimal("0.00")
                for sku, pname, cat, price_str, _zk, _ip in products_spec[:6]:
                    price = Decimal(price_str)
                    # Engineered high-dwell / low-sales on SKU-COF-1
                    if sku == "SKU-COF-1":
                        qty = Decimal(rng.choice([0, 0, 1]))
                    elif sku == "SKU-WTR-1":
                        qty = Decimal(rng.randint(3, 8))
                    else:
                        qty = Decimal(rng.randint(1, 5))
                    if qty <= 0:
                        continue
                    net = (qty * price).quantize(Decimal("0.01"))
                    hour_units += qty
                    hour_amount += net
                    line_key = f"{store_id}|DEMO-{d:03d}-{h_offset:02d}|{sku}|{qty}"
                    db.add(
                        SalesLine(
                            id=_det_uuid(f"demo-line-{d}-{h_offset}-{sku}"),
                            store_id=store_id,
                            transaction_id=tx_id,
                            product_id=product_ids[sku],
                            sku=sku,
                            product_name=pname,
                            category=cat,
                            quantity=qty,
                            unit_price=price,
                            discount=Decimal("0.00"),
                            net_amount=net,
                            line_dedup_hash=hashlib.sha256(line_key.encode()).hexdigest(),
                            occurred_at_utc=bucket_utc,
                            is_demo=True,
                        )
                    )
                    line_count += 1

                db.add(
                    HourlyStoreMetric(
                        id=_det_uuid(f"demo-hsm-{d}-{h_offset}"),
                        store_id=store_id,
                        bucket_start_utc=bucket_utc,
                        visits_inward=visits_in,
                        visits_outward=visits_out,
                        sales_units=hour_units,
                        sales_net_amount=hour_amount,
                        transaction_count=1,
                        valid_camera_minutes=60,
                        unknown_minutes=0,
                        is_demo=True,
                    )
                )

                for zkey in dwell_zone_keys:
                    # Engineered high dwell on Premium Coffee shelf/aisle
                    if "coffee" in zkey:
                        stops = rng.randint(14, 24)
                        engaged = rng.randint(6, 12)
                    elif "water" in zkey:
                        stops = rng.randint(6, 11)
                        engaged = rng.randint(1, 4)
                    else:
                        stops = rng.randint(4, 10)
                        engaged = rng.randint(1, 3)

                    is_shelf = "shelf" in zkey
                    empty_checks = 6 if (is_shelf and "chips" in zkey and d <= 14 and h_offset in (16, 17)) else 0
                    full_checks = (80 - empty_checks) if is_shelf else 0
                    db.add(
                        HourlyZoneMetric(
                            id=_det_uuid(f"demo-hzm-{zkey}-{d}-{h_offset}"),
                            store_id=store_id,
                            zone_id=zone_ids[zkey],
                            bucket_start_utc=bucket_utc,
                            stops_count=stops,
                            engaged_count=engaged,
                            total_dwell_sec=Decimal(stops * rng.randint(7, 14)),
                            shelf_checks_full=full_checks,
                            shelf_checks_low=0,
                            shelf_checks_empty=empty_checks,
                            shelf_checks_unknown=0,
                            valid_camera_minutes=60,
                            unknown_minutes=0,
                            is_demo=True,
                        )
                    )

        batch.row_count = line_count
        batch.imported_count = line_count

        # Engineered frequent-stockout alerts on Party Snacks Shelf (>=3 confirmed in last 14d)
        for idx, days_ago in enumerate((12, 8, 4, 1), start=1):
            opened = now_utc - timedelta(days=days_ago, hours=3)
            status = "open" if idx == 4 else "auto_resolved"
            resolved = None if status == "open" else opened + timedelta(hours=1)
            db.add(
                Alert(
                    id=_det_uuid(f"demo-alert-stockout-{idx}"),
                    store_id=store_id,
                    camera_id=cam_aisle_id,
                    zone_id=zone_ids["demo-zone-shelf-chips"],
                    alert_type="shelf_empty",
                    severity="empty",
                    status=status,
                    opened_at_utc=opened,
                    last_confirmed_at_utc=opened + timedelta(minutes=10),
                    resolved_at_utc=resolved,
                    is_demo=True,
                )
            )

    db.commit()
    return {
        "store_id": str(store_id),
        "owner_email": owner_email,
        "owner_password": settings.demo_seed_owner_password,
        "staff_email": staff_email,
        "staff_password": settings.demo_seed_staff_password,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed ShelfSense synthetic Demo Mode store")
    parser.add_argument("--days", type=int, default=60)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)

    SessionLocal = get_session_factory()
    with SessionLocal() as db:
        info = seed_demo_store(db, days=args.days, seed=args.seed)
    print(f"Seeded demo store {info['store_id']} ({args.days} days, seed={args.seed}).")
    print(f"Demo owner email: {info['owner_email']} (password from DEMO_SEED_OWNER_PASSWORD)")
    print(f"Demo staff email: {info['staff_email']} (password from DEMO_SEED_STAFF_PASSWORD)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
