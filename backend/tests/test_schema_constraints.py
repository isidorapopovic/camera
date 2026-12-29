from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from backend.db.models import (
    Alert,
    Camera,
    DwellEvent,
    SalesImportBatch,
    SalesLine,
    SalesTransaction,
    ShelfObservation,
    Store,
    VisitEvent,
    Zone,
)
from .conftest import make_alembic_config


EXPECTED_TABLES = {
    "store",
    "user",
    "user_session",
    "camera",
    "zone",
    "product",
    "zone_product",
    "shelf_reference",
    "visit_event",
    "dwell_event",
    "shelf_observation",
    "alert",
    "sales_import_batch",
    "sales_transaction",
    "sales_line",
    "promotion_suggestion",
    "hourly_store_metric",
    "hourly_zone_metric",
}


def _make_store_and_camera(db: Session) -> tuple[Store, Camera]:
    store = Store(
        id=uuid4(),
        name="Test Store",
        timezone="Europe/Belgrade",
        open_hours_json={"mon": [["08:00", "20:00"]], "closed_dates": []},
        is_demo=True,
    )
    camera = Camera(
        id=uuid4(),
        store_id=store.id,
        name="Entrance Cam",
        source_type="file",
        source_ref="local_clips/demo.mp4",
    )
    db.add(store)
    db.flush()
    db.add(camera)
    db.flush()
    return store, camera


def test_alembic_upgrade_and_downgrade_clean(test_db_url: str, db_engine) -> None:
    cfg = make_alembic_config(test_db_url)
    command.downgrade(cfg, "base")
    assert not (set(inspect(db_engine).get_table_names()) & EXPECTED_TABLES)
    command.upgrade(cfg, "head")
    actual = set(inspect(db_engine).get_table_names())
    assert EXPECTED_TABLES.issubset(actual)


def test_entrance_line_requires_inward_vector(clean_db: Session) -> None:
    store, camera = _make_store_and_camera(clean_db)
    bad = Zone(
        id=uuid4(),
        store_id=store.id,
        camera_id=camera.id,
        name="bad_entrance",
        zone_type="entrance_line",
        polygon_norm=[[0.1, 0.5], [0.9, 0.5]],
        inward_vector=None,
    )
    clean_db.add(bad)
    with pytest.raises((IntegrityError, ProgrammingError)):
        clean_db.flush()
    clean_db.rollback()


def test_aisle_zone_forbids_inward_vector(clean_db: Session) -> None:
    store, camera = _make_store_and_camera(clean_db)
    bad = Zone(
        id=uuid4(),
        store_id=store.id,
        camera_id=camera.id,
        name="bad_aisle",
        zone_type="aisle",
        polygon_norm=[[0.1, 0.1], [0.5, 0.1], [0.5, 0.5]],
        inward_vector=[0.0, 1.0],
    )
    clean_db.add(bad)
    with pytest.raises((IntegrityError, ProgrammingError)):
        clean_db.flush()
    clean_db.rollback()


def test_one_open_alert_per_shelf_enforced(clean_db: Session) -> None:
    store, camera = _make_store_and_camera(clean_db)
    shelf = Zone(
        id=uuid4(),
        store_id=store.id,
        camera_id=camera.id,
        name="shelf_1",
        zone_type="shelf",
        polygon_norm=[[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]],
    )
    clean_db.add(shelf)
    clean_db.flush()

    a1 = Alert(
        id=uuid4(),
        store_id=store.id,
        camera_id=camera.id,
        zone_id=shelf.id,
        alert_type="shelf_empty",
        severity="empty",
        status="open",
        is_demo=True,
    )
    clean_db.add(a1)
    clean_db.commit()

    # Duplicate open alert for same shelf MUST fail uq_one_open_shelf_alert
    a2 = Alert(
        id=uuid4(),
        store_id=store.id,
        camera_id=camera.id,
        zone_id=shelf.id,
        alert_type="shelf_low",
        severity="low",
        status="acknowledged",
        is_demo=True,
    )
    clean_db.add(a2)
    with pytest.raises(IntegrityError):
        clean_db.commit()
    clean_db.rollback()

    # Once first alert resolves, a new open alert IS allowed
    clean_db.get(Alert, a1.id).status = "resolved"
    clean_db.commit()
    a3 = Alert(
        id=uuid4(),
        store_id=store.id,
        camera_id=camera.id,
        zone_id=shelf.id,
        alert_type="shelf_empty",
        severity="empty",
        status="open",
        is_demo=True,
    )
    clean_db.add(a3)
    clean_db.commit()


def test_duplicate_event_id_rejected(clean_db: Session) -> None:
    store, camera = _make_store_and_camera(clean_db)
    ent = Zone(
        id=uuid4(),
        store_id=store.id,
        camera_id=camera.id,
        name="main_ent",
        zone_type="entrance_line",
        polygon_norm=[[0.1, 0.5], [0.9, 0.5]],
        inward_vector=[0.0, 1.0],
    )
    shelf = Zone(
        id=uuid4(),
        store_id=store.id,
        camera_id=camera.id,
        name="shelf_a",
        zone_type="shelf",
        polygon_norm=[[0.1, 0.1], [0.9, 0.1], [0.9, 0.9]],
    )
    clean_db.add_all([ent, shelf])
    clean_db.flush()

    now = datetime.now(tz=timezone.utc)
    eid = uuid4()
    clean_db.add(
        VisitEvent(
            id=uuid4(),
            event_id=eid,
            store_id=store.id,
            camera_id=camera.id,
            zone_id=ent.id,
            direction="inward",
            track_session_id=uuid4(),
            occurred_at_utc=now,
            source_clock_type="video_pts",
        )
    )
    clean_db.commit()
    clean_db.add(
        VisitEvent(
            id=uuid4(),
            event_id=eid,
            store_id=store.id,
            camera_id=camera.id,
            zone_id=ent.id,
            direction="inward",
            track_session_id=uuid4(),
            occurred_at_utc=now,
            source_clock_type="video_pts",
        )
    )
    with pytest.raises(IntegrityError):
        clean_db.commit()
    clean_db.rollback()

    eid_d = uuid4()
    clean_db.add(
        DwellEvent(
            id=uuid4(),
            event_id=eid_d,
            store_id=store.id,
            camera_id=camera.id,
            zone_id=shelf.id,
            track_session_id=uuid4(),
            entered_at_utc=now,
            exited_at_utc=now,
            duration_sec=Decimal("4.00"),
            is_stop=True,
            is_engaged=False,
        )
    )
    clean_db.commit()
    clean_db.add(
        DwellEvent(
            id=uuid4(),
            event_id=eid_d,
            store_id=store.id,
            camera_id=camera.id,
            zone_id=shelf.id,
            track_session_id=uuid4(),
            entered_at_utc=now,
            exited_at_utc=now,
            duration_sec=Decimal("4.00"),
            is_stop=True,
            is_engaged=False,
        )
    )
    with pytest.raises(IntegrityError):
        clean_db.commit()
    clean_db.rollback()

    eid_s = uuid4()
    clean_db.add(
        ShelfObservation(
            id=uuid4(),
            event_id=eid_s,
            store_id=store.id,
            camera_id=camera.id,
            zone_id=shelf.id,
            observed_at_utc=now,
            state="unknown",
            confidence_score=None,
            unknown_reason="occluded_by_person",
            method_version="ref_cmp_v1",
        )
    )
    clean_db.commit()
    clean_db.add(
        ShelfObservation(
            id=uuid4(),
            event_id=eid_s,
            store_id=store.id,
            camera_id=camera.id,
            zone_id=shelf.id,
            observed_at_utc=now,
            state="full",
            confidence_score=Decimal("0.9100"),
            unknown_reason=None,
            method_version="ref_cmp_v1",
        )
    )
    with pytest.raises(IntegrityError):
        clean_db.commit()
    clean_db.rollback()


def test_duplicate_sales_file_and_line_hash_rejected(clean_db: Session) -> None:
    store, _ = _make_store_and_camera(clean_db)
    now = datetime.now(tz=timezone.utc)
    b1 = SalesImportBatch(
        id=uuid4(),
        store_id=store.id,
        filename="sales.csv",
        file_sha256="abc123",
        row_count=1,
        imported_count=1,
        error_count=0,
        status="completed",
    )
    clean_db.add(b1)
    clean_db.commit()

    b2 = SalesImportBatch(
        id=uuid4(),
        store_id=store.id,
        filename="sales_copy.csv",
        file_sha256="abc123",
        row_count=1,
        imported_count=0,
        error_count=0,
        status="completed",
    )
    clean_db.add(b2)
    with pytest.raises(IntegrityError):
        clean_db.commit()
    clean_db.rollback()

    tx = SalesTransaction(
        id=uuid4(),
        store_id=store.id,
        external_transaction_id="TX-001",
        occurred_at_utc=now,
        import_batch_id=b1.id,
    )
    clean_db.add(tx)
    clean_db.flush()

    clean_db.add(
        SalesLine(
            id=uuid4(),
            store_id=store.id,
            transaction_id=tx.id,
            sku="SKU-1",
            product_name="Water",
            category="Beverages",
            quantity=Decimal("2.000"),
            unit_price=Decimal("1.50"),
            discount=Decimal("0.00"),
            net_amount=Decimal("3.00"),
            line_dedup_hash="hash_line_1",
            occurred_at_utc=now,
        )
    )
    clean_db.commit()

    clean_db.add(
        SalesLine(
            id=uuid4(),
            store_id=store.id,
            transaction_id=tx.id,
            sku="SKU-1",
            product_name="Water",
            category="Beverages",
            quantity=Decimal("2.000"),
            unit_price=Decimal("1.50"),
            discount=Decimal("0.00"),
            net_amount=Decimal("3.00"),
            line_dedup_hash="hash_line_1",
            occurred_at_utc=now,
        )
    )
    with pytest.raises(IntegrityError):
        clean_db.commit()
    clean_db.rollback()
