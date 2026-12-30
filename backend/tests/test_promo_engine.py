from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.models import (
    Alert,
    Camera,
    HourlyStoreMetric,
    HourlyZoneMetric,
    Product,
    PromotionSuggestion,
    SalesImportBatch,
    SalesLine,
    SalesTransaction,
    Store,
    Zone,
    ZoneProduct,
)
from backend.services.promo_engine import PROMO_COMPARISON_DISCLAIMER, generate_suggestions

_OPEN_HOURS = {
    "mon": [["08:00", "20:00"]],
    "tue": [["08:00", "20:00"]],
    "wed": [["08:00", "20:00"]],
    "thu": [["08:00", "20:00"]],
    "fri": [["08:00", "20:00"]],
    "sat": [["08:00", "20:00"]],
    "sun": [["08:00", "20:00"]],
    "closed_dates": ["2026-12-25"],
}


def _seed_base(db: Session) -> tuple[Store, Camera, Zone, Zone, Product, Product]:
    store = Store(
        id=uuid4(),
        name="Promo Test Market",
        timezone="Europe/Belgrade",
        open_hours_json=_OPEN_HOURS,
        promo_config_json={},
        is_demo=False,
    )
    db.add(store)
    db.flush()
    cam = Camera(
        id=uuid4(),
        store_id=store.id,
        name="Main Cam",
        source_type="file",
        source_ref="main.mp4",
        status="online",
    )
    db.add(cam)
    db.flush()
    z_stockout = Zone(
        id=uuid4(),
        store_id=store.id,
        camera_id=cam.id,
        name="Chips Shelf",
        zone_type="shelf",
        polygon_norm=[[0.1, 0.2], [0.4, 0.2], [0.4, 0.6], [0.1, 0.6]],
    )
    z_coffee = Zone(
        id=uuid4(),
        store_id=store.id,
        camera_id=cam.id,
        name="Coffee Shelf",
        zone_type="shelf",
        polygon_norm=[[0.5, 0.2], [0.8, 0.2], [0.8, 0.6], [0.5, 0.6]],
    )
    p_chips = Product(id=uuid4(), store_id=store.id, sku="SKU-CH", name="Chips", category="Snacks")
    p_coffee = Product(id=uuid4(), store_id=store.id, sku="SKU-CF", name="Coffee", category="Coffee")
    db.add_all([z_stockout, z_coffee, p_chips, p_coffee])
    db.flush()
    db.add_all([
        ZoneProduct(zone_id=z_stockout.id, product_id=p_chips.id, is_primary=True),
        ZoneProduct(zone_id=z_coffee.id, product_id=p_coffee.id, is_primary=True),
    ])
    db.commit()
    return store, cam, z_stockout, z_coffee, p_chips, p_coffee


def _add_days_metrics(
    db: Session,
    store: Store,
    z_stockout: Zone,
    z_coffee: Zone,
    p_chips: Product,
    p_coffee: Product,
    *,
    days: int,
    as_of: datetime,
    valid_min_per_hour: int = 60,
    quiet_tue_hour: int | None = None,
) -> None:
    tz = ZoneInfo(store.timezone)
    batch = SalesImportBatch(
        id=uuid4(),
        store_id=store.id,
        filename="seed.csv",
        file_sha256=uuid4().hex,
        row_count=0,
        imported_count=0,
        error_count=0,
        status="completed",
    )
    db.add(batch)
    db.flush()

    for d in range(days, 0, -1):
        day_base = (as_of - timedelta(days=d)).astimezone(tz)
        if day_base.strftime("%Y-%m-%d") == "2026-12-25":
            continue
        for hr in range(8, 20):
            local_dt = day_base.replace(hour=hr, minute=0, second=0, microsecond=0)
            utc_dt = local_dt.astimezone(timezone.utc)
            visits = 5 if (quiet_tue_hour is not None and local_dt.weekday() == 1 and hr == quiet_tue_hour) else 40
            db.add(
                HourlyStoreMetric(
                    store_id=store.id,
                    bucket_start_utc=utc_dt,
                    visits_inward=visits,
                    visits_outward=visits,
                    valid_camera_minutes=valid_min_per_hour,
                    unknown_minutes=60 - valid_min_per_hour,
                )
            )
            # Chips: high stops, low sales (would trigger Rule 2 unless suppressed by Rule 1!)
            # Coffee: high stops, low sales
            db.add(
                HourlyZoneMetric(
                    store_id=store.id,
                    zone_id=z_stockout.id,
                    bucket_start_utc=utc_dt,
                    stops_count=20,
                    engaged_count=8,
                    total_dwell_sec=Decimal("200"),
                    shelf_checks_full=10,
                    valid_camera_minutes=valid_min_per_hour,
                )
            )
            db.add(
                HourlyZoneMetric(
                    store_id=store.id,
                    zone_id=z_coffee.id,
                    bucket_start_utc=utc_dt,
                    stops_count=20,
                    engaged_count=8,
                    total_dwell_sec=Decimal("200"),
                    shelf_checks_full=10,
                    valid_camera_minutes=valid_min_per_hour,
                )
            )
        # Daily sales: add a baseline zone (Water) or give Chips/Coffee contrasting sales
        tx = SalesTransaction(
            id=uuid4(),
            store_id=store.id,
            external_transaction_id=f"TX-{d}-{uuid4().hex[:6]}",
            occurred_at_utc=day_base.replace(hour=12, minute=0).astimezone(timezone.utc),
            import_batch_id=batch.id,
        )
        db.add(tx)
        db.flush()
        db.add(
            SalesLine(
                store_id=store.id,
                transaction_id=tx.id,
                product_id=p_coffee.id,
                sku=p_coffee.sku,
                product_name=p_coffee.name,
                category=p_coffee.category,
                quantity=Decimal("1"),
                unit_price=Decimal("10.00"),
                discount=Decimal("0.00"),
                net_amount=Decimal("10.00"),
                line_dedup_hash=uuid4().hex,
                occurred_at_utc=tx.occurred_at_utc,
            )
        )
    db.commit()


def test_returns_insufficient_data_under_14_days(clean_db: Session) -> None:
    store, _cam, z_s, z_c, p_s, p_c = _seed_base(clean_db)
    as_of = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
    _add_days_metrics(clean_db, store, z_s, z_c, p_s, p_c, days=10, as_of=as_of)

    res = generate_suggestions(clean_db, store_id=store.id, as_of_utc=as_of)
    assert res.status == "insufficient_data"
    assert res.created == []
    assert any("14" in r for r in res.reasons)


def test_returns_insufficient_data_under_70pct_uptime(clean_db: Session) -> None:
    store, _cam, z_s, z_c, p_s, p_c = _seed_base(clean_db)
    as_of = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
    _add_days_metrics(clean_db, store, z_s, z_c, p_s, p_c, days=15, as_of=as_of, valid_min_per_hour=30)

    res = generate_suggestions(clean_db, store_id=store.id, as_of_utc=as_of)
    assert res.status == "insufficient_data"
    assert res.created == []
    assert any("70" in r or "uptime" in r.lower() for r in res.reasons)


def test_rule1_frequent_stockout_excludes_false_alarms_and_suppresses_rule2(clean_db: Session) -> None:
    store, cam, z_s, z_c, p_s, p_c = _seed_base(clean_db)
    as_of = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
    _add_days_metrics(clean_db, store, z_s, z_c, p_s, p_c, days=16, as_of=as_of)

    # Add a third high-sales zone so baseline median units_per_100 is clearly above Chips/Coffee
    z_water = Zone(
        id=uuid4(),
        store_id=store.id,
        camera_id=cam.id,
        name="Water Shelf",
        zone_type="shelf",
        polygon_norm=[[0.1, 0.7], [0.4, 0.7], [0.4, 0.9], [0.1, 0.9]],
    )
    p_water = Product(id=uuid4(), store_id=store.id, sku="SKU-W", name="Water", category="Bev")
    clean_db.add_all([z_water, p_water])
    clean_db.flush()
    clean_db.add(ZoneProduct(zone_id=z_water.id, product_id=p_water.id, is_primary=True))
    batch = clean_db.execute(select(SalesImportBatch)).scalar_one()
    for d in range(1, 15):
        ts = as_of - timedelta(days=d, hours=2)
        clean_db.add(HourlyZoneMetric(store_id=store.id, zone_id=z_water.id, bucket_start_utc=ts, stops_count=5, engaged_count=1, total_dwell_sec=Decimal("40"), valid_camera_minutes=60))
        tx = SalesTransaction(id=uuid4(), store_id=store.id, external_transaction_id=f"WTX-{d}", occurred_at_utc=ts, import_batch_id=batch.id)
        clean_db.add(tx)
        clean_db.flush()
        clean_db.add(SalesLine(store_id=store.id, transaction_id=tx.id, product_id=p_water.id, sku="SKU-W", product_name="Water", category="Bev", quantity=Decimal("20"), unit_price=Decimal("2.00"), discount=Decimal("0.00"), net_amount=Decimal("40.00"), line_dedup_hash=uuid4().hex, occurred_at_utc=ts))

    # Add 3 confirmed shelf_empty alerts on Chips Shelf + 1 false_alarm on Coffee Shelf
    for days_ago in (10, 6, 2):
        clean_db.add(
            Alert(
                store_id=store.id,
                camera_id=cam.id,
                zone_id=z_s.id,
                alert_type="shelf_empty",
                severity="empty",
                status="auto_resolved",
                opened_at_utc=as_of - timedelta(days=days_ago),
                last_confirmed_at_utc=as_of - timedelta(days=days_ago),
            )
        )
    for days_ago in (11, 7, 3):
        clean_db.add(
            Alert(
                store_id=store.id,
                camera_id=cam.id,
                zone_id=z_c.id,
                alert_type="shelf_empty",
                severity="empty",
                status="false_alarm",
                opened_at_utc=as_of - timedelta(days=days_ago),
                last_confirmed_at_utc=as_of - timedelta(days=days_ago),
            )
        )
    clean_db.commit()

    res = generate_suggestions(clean_db, store_id=store.id, as_of_utc=as_of)
    assert res.status == "ok"

    r1 = [s for s in res.created if s.rule_code == "FREQUENT_STOCKOUT_NO_PROMO"]
    r2 = [s for s in res.created if s.rule_code == "HIGH_DWELL_LOW_SALES"]
    assert len(r1) == 1
    assert r1[0].zone_id == z_s.id
    # Chips Shelf MUST be suppressed from Rule 2!
    assert all(s.zone_id != z_s.id for s in r2)
    # Coffee Shelf only had false_alarms, so it must NOT trigger Rule 1.
    assert all(s.zone_id != z_c.id for s in r1)


def test_rule2_high_dwell_low_sales_builds_complete_evidence_json(clean_db: Session) -> None:
    store, cam, z_s, z_c, p_s, p_c = _seed_base(clean_db)
    as_of = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
    _add_days_metrics(clean_db, store, z_s, z_c, p_s, p_c, days=16, as_of=as_of)

    # Add 3 low-dwell high-sales zones so median stops is small and baseline units/100 is high.
    batch = clean_db.execute(select(SalesImportBatch)).scalar_one()
    for i in range(3):
        zw = Zone(
            id=uuid4(),
            store_id=store.id,
            camera_id=cam.id,
            name=f"Fast Zone {i}",
            zone_type="shelf",
            polygon_norm=[[0.1, 0.7], [0.2, 0.7], [0.2, 0.9], [0.1, 0.9]],
        )
        pw = Product(id=uuid4(), store_id=store.id, sku=f"SKU-F-{i}", name=f"Fast {i}", category="Bev")
        clean_db.add_all([zw, pw])
        clean_db.flush()
        clean_db.add(ZoneProduct(zone_id=zw.id, product_id=pw.id, is_primary=True))
        for d in range(1, 15):
            ts = as_of - timedelta(days=d, hours=2)
            clean_db.add(HourlyZoneMetric(store_id=store.id, zone_id=zw.id, bucket_start_utc=ts, stops_count=5, engaged_count=1, total_dwell_sec=Decimal("25"), valid_camera_minutes=60))
            tx = SalesTransaction(id=uuid4(), store_id=store.id, external_transaction_id=f"FTX-{i}-{d}", occurred_at_utc=ts, import_batch_id=batch.id)
            clean_db.add(tx)
            clean_db.flush()
            clean_db.add(SalesLine(store_id=store.id, transaction_id=tx.id, product_id=pw.id, sku=pw.sku, product_name=pw.name, category="Bev", quantity=Decimal("10"), unit_price=Decimal("3.00"), discount=Decimal("0.00"), net_amount=Decimal("30.00"), line_dedup_hash=uuid4().hex, occurred_at_utc=ts))
    clean_db.commit()

    res = generate_suggestions(clean_db, store_id=store.id, as_of_utc=as_of)
    assert res.status == "ok"
    r2 = [s for s in res.created if s.rule_code == "HIGH_DWELL_LOW_SALES"]
    assert len(r2) >= 1
    ev = r2[0].evidence_json
    assert "observed_metrics" in ev
    assert "thresholds" in ev
    assert "explanation" in ev
    assert r2[0].sample_size_json["stops_count"] >= 50
    assert r2[0].comparison_disclaimer == PROMO_COMPARISON_DISCLAIMER


def test_rule3_quiet_hours_requires_28_days_and_ignores_closed_hours(clean_db: Session) -> None:
    store, _cam, z_s, z_c, p_s, p_c = _seed_base(clean_db)
    as_of = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)

    # 16 days (<28d): Rule 3 must NOT fire.
    _add_days_metrics(clean_db, store, z_s, z_c, p_s, p_c, days=16, as_of=as_of, quiet_tue_hour=14)
    res_short = generate_suggestions(clean_db, store_id=store.id, as_of_utc=as_of)
    assert [s for s in res_short.created if s.rule_code == "QUIET_HOURS_OFFER"] == []

    # Add earlier 20 days (total 36 days >= 28d) + a closed-hour low-visit record at 03:00 that must be ignored.
    tz = ZoneInfo(store.timezone)
    for d in range(17, 37):
        day_base = (as_of - timedelta(days=d)).astimezone(tz)
        for hr in range(8, 20):
            utc_dt = day_base.replace(hour=hr, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
            visits = 5 if (day_base.weekday() == 1 and hr == 14) else 40
            clean_db.add(HourlyStoreMetric(store_id=store.id, bucket_start_utc=utc_dt, visits_inward=visits, visits_outward=visits, valid_camera_minutes=60))
        # Closed hour 03:00 with 0 visits must be ignored by Rule 3
        clean_db.add(HourlyStoreMetric(store_id=store.id, bucket_start_utc=day_base.replace(hour=3, minute=0, second=0, microsecond=0).astimezone(timezone.utc), visits_inward=0, visits_outward=0, valid_camera_minutes=60))
    clean_db.commit()

    res_long = generate_suggestions(clean_db, store_id=store.id, as_of_utc=as_of)
    r3 = [s for s in res_long.created if s.rule_code == "QUIET_HOURS_OFFER"]
    assert len(r3) == 1
    assert "Tue" in r3[0].title or "Tuesday" in r3[0].title
    assert "14:00" in r3[0].title
    assert "03:00" not in r3[0].title
    assert r3[0].sample_size_json["matching_weekdays"] >= 4
    assert r3[0].comparison_disclaimer == PROMO_COMPARISON_DISCLAIMER
    # Earlier pending suggestions were expired when regenerated
    expired = clean_db.execute(select(PromotionSuggestion).where(PromotionSuggestion.status == "expired")).scalars().all()
    assert len(expired) == len(res_short.created)


def test_post_closing_local_time_still_counts_all_14_prior_open_days(clean_db: Session) -> None:
    store, _cam, z_s, z_c, p_s, p_c = _seed_base(clean_db)
    # 22:35 UTC = 23:35 CET (Europe/Belgrade), after 20:00 store closing time.
    as_of = datetime(2026, 12, 30, 22, 35, tzinfo=timezone.utc)
    _add_days_metrics(clean_db, store, z_s, z_c, p_s, p_c, days=14, as_of=as_of)

    res = generate_suggestions(clean_db, store_id=store.id, as_of_utc=as_of)
    assert res.status == "ok", res.reasons
