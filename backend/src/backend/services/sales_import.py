from __future__ import annotations

import csv
import hashlib
import io
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy import desc, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from backend.db.models import Product, SalesImportBatch, SalesLine, SalesTransaction, Store
from backend.schemas.sales import SalesDryRunOut, SalesImportBatchOut, SalesRowErrorOut
from backend.services.aggregates import apply_sales_to_hourly

REQUIRED_COLUMNS = (
    "timestamp",
    "store_id",
    "transaction_id",
    "sku",
    "product_name",
    "category",
    "quantity",
    "unit_price",
    "discount",
)


@dataclass(frozen=True, slots=True)
class _ParsedLine:
    line_number: int
    occurred_at_utc: datetime
    transaction_id: str
    sku: str
    product_name: str
    category: str
    quantity: Decimal
    unit_price: Decimal
    discount: Decimal
    net_amount: Decimal
    line_dedup_hash: str


def _parse_timestamp_utc(raw: str, store_tz: ZoneInfo) -> datetime:
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError("empty timestamp")
    normalized = cleaned.replace("Z", "+00:00")
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=store_tz)
    return dt.astimezone(timezone.utc)


def _parse_decimal(raw: str) -> Decimal:
    val = Decimal(raw.strip())
    if not val.is_finite():
        raise InvalidOperation("non-finite decimal")
    return val


def _sanitize_filename(name: str | None) -> str:
    base = Path(name or "upload.csv").name.strip()
    return base[:180] if base else "upload.csv"


def _parse_and_validate_csv(
    raw_bytes: bytes,
    store: Store,
) -> tuple[list[_ParsedLine], list[SalesRowErrorOut], int]:
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=422, detail="CSV must be UTF-8 encoded") from exc

    reader = csv.DictReader(io.StringIO(text, newline=""))
    if not reader.fieldnames:
        return [], [SalesRowErrorOut(line_number=1, column="header", code="MISSING_HEADER", message="CSV header row is missing")], 0

    header_map = {h.strip(): h for h in reader.fieldnames if h is not None}
    missing = [col for col in REQUIRED_COLUMNS if col not in header_map]
    if missing:
        errs = [
            SalesRowErrorOut(
                line_number=1,
                column=col,
                code="MISSING_COLUMN",
                message=f"Required column '{col}' is missing",
            )
            for col in missing
        ]
        return [], errs, 0

    store_tz = ZoneInfo(store.timezone)
    store_id_str = str(store.id).lower()
    seen_occurrences: dict[str, int] = {}
    parsed: list[_ParsedLine] = []
    errors: list[SalesRowErrorOut] = []
    row_count = 0

    for line_no, raw_row in enumerate(reader, start=2):
        # Skip completely blank trailing lines
        if not any((v or "").strip() for v in raw_row.values()):
            continue
        row_count += 1
        row_has_error = False

        def get_col(col: str) -> str:
            return (raw_row.get(header_map[col]) or "").strip()

        def add_err(col: str, code: str, message: str) -> None:
            nonlocal row_has_error
            row_has_error = True
            errors.append(SalesRowErrorOut(line_number=line_no, column=col, code=code, message=message))

        raw_ts = get_col("timestamp")
        occurred_at_utc: datetime | None = None
        try:
            occurred_at_utc = _parse_timestamp_utc(raw_ts, store_tz)
        except ValueError:
            add_err("timestamp", "INVALID_TIMESTAMP", "Invalid ISO-8601 timestamp")

        raw_store = get_col("store_id")
        if raw_store.lower() != store_id_str:
            add_err("store_id", "STORE_MISMATCH", "store_id does not match the authenticated store")

        tx_id = get_col("transaction_id")
        if not tx_id or len(tx_id) > 128:
            add_err("transaction_id", "MISSING_TX_ID", "transaction_id is required (max 128 chars)")

        sku = get_col("sku")
        if not sku or len(sku) > 64:
            add_err("sku", "MISSING_SKU", "sku is required (max 64 chars)")

        product_name = get_col("product_name")
        if not product_name or len(product_name) > 256:
            add_err("product_name", "MISSING_PRODUCT_NAME", "product_name is required (max 256 chars)")

        category = get_col("category")
        if not category or len(category) > 128:
            add_err("category", "MISSING_CATEGORY", "category is required (max 128 chars)")

        qty: Decimal | None = None
        try:
            qty = _parse_decimal(get_col("quantity")).quantize(Decimal("0.001"))
            if qty == 0:
                add_err("quantity", "INVALID_QUANTITY", "quantity must be non-zero")
        except (InvalidOperation, ValueError):
            add_err("quantity", "INVALID_QUANTITY", "quantity must be a finite decimal (negatives allowed for returns)")

        unit_price: Decimal | None = None
        try:
            unit_price = _parse_decimal(get_col("unit_price")).quantize(Decimal("0.01"))
            if unit_price < 0:
                add_err("unit_price", "INVALID_PRICE", "unit_price must be >= 0")
        except (InvalidOperation, ValueError):
            add_err("unit_price", "INVALID_PRICE", "unit_price must be a finite decimal >= 0")

        raw_discount = get_col("discount")
        discount: Decimal | None = Decimal("0.00")
        if raw_discount:
            try:
                discount = _parse_decimal(raw_discount).quantize(Decimal("0.01"))
                if discount < 0:
                    add_err("discount", "INVALID_DISCOUNT", "discount must be >= 0")
            except (InvalidOperation, ValueError):
                add_err("discount", "INVALID_DISCOUNT", "discount must be a finite decimal >= 0")

        if row_has_error or occurred_at_utc is None or qty is None or unit_price is None or discount is None:
            continue

        base_key = f"{store.id}|{tx_id}|{sku}|{qty:.3f}|{unit_price:.2f}|{discount:.2f}"
        occ_idx = seen_occurrences.get(base_key, 0)
        seen_occurrences[base_key] = occ_idx + 1
        dedup_hash = hashlib.sha256(f"{base_key}|{occ_idx}".encode("utf-8")).hexdigest()
        net_amount = ((qty * unit_price) - discount).quantize(Decimal("0.01"))

        parsed.append(
            _ParsedLine(
                line_number=line_no,
                occurred_at_utc=occurred_at_utc,
                transaction_id=tx_id,
                sku=sku,
                product_name=product_name,
                category=category,
                quantity=qty,
                unit_price=unit_price,
                discount=discount,
                net_amount=net_amount,
                line_dedup_hash=dedup_hash,
            )
        )

    return parsed, errors, row_count


def _existing_dedup_hashes(db: Session, store_id: UUID, hashes: list[str]) -> set[str]:
    if not hashes:
        return set()
    rows = db.execute(
        select(SalesLine.line_dedup_hash).where(
            SalesLine.store_id == store_id,
            SalesLine.line_dedup_hash.in_(hashes),
        )
    ).scalars().all()
    return set(rows)


def process_sales_csv_import(
    db: Session,
    *,
    store: Store,
    user_id: UUID,
    filename: str | None,
    raw_bytes: bytes,
    dry_run: bool = False,
) -> SalesDryRunOut | SalesImportBatchOut:
    file_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    existing_batch = db.execute(
        select(SalesImportBatch).where(
            SalesImportBatch.store_id == store.id,
            SalesImportBatch.file_sha256 == file_sha256,
        )
    ).scalar_one_or_none()

    parsed, errors, row_count = _parse_and_validate_csv(raw_bytes, store)
    existing_hashes = _existing_dedup_hashes(db, store.id, [ln.line_dedup_hash for ln in parsed])
    dup_count = sum(1 for ln in parsed if ln.line_dedup_hash in existing_hashes)

    if dry_run:
        return SalesDryRunOut(
            row_count=row_count,
            valid_count=len(parsed),
            error_count=len(errors),
            duplicate_count=dup_count,
            is_duplicate_file=(existing_batch is not None),
            errors=errors,
        )

    if existing_batch is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "This exact CSV file was already imported.",
                "existing_batch_id": str(existing_batch.id),
                "imported_at_utc": existing_batch.imported_at_utc.isoformat().replace("+00:00", "Z"),
            },
        )

    if errors:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Sales CSV validation failed; batch rolled back atomically.",
                "row_count": row_count,
                "error_count": len(errors),
                "errors": [e.model_dump() for e in errors],
            },
        )

    batch = SalesImportBatch(
        store_id=store.id,
        uploaded_by_user_id=user_id,
        filename=_sanitize_filename(filename),
        file_sha256=file_sha256,
        row_count=row_count,
        imported_count=0,
        error_count=0,
        status="completed",
        is_demo=store.is_demo,
    )
    db.add(batch)
    db.flush()

    product_cache: dict[str, UUID] = {}
    tx_cache: dict[str, UUID] = {}
    new_tx_ids: set[UUID] = set()
    imported_count = 0
    actual_dup_count = 0

    for ln in parsed:
        # Upsert product by (store_id, sku)
        pid = product_cache.get(ln.sku)
        if pid is None:
            pid = db.execute(
                pg_insert(Product)
                .values(
                    store_id=store.id,
                    sku=ln.sku,
                    name=ln.product_name,
                    category=ln.category,
                    is_active=True,
                    is_demo=store.is_demo,
                )
                .on_conflict_do_nothing(constraint="uq_product_store_sku")
                .returning(Product.id)
            ).scalar_one_or_none()
            if pid is None:
                pid = db.execute(
                    select(Product.id).where(Product.store_id == store.id, Product.sku == ln.sku)
                ).scalar_one()
            product_cache[ln.sku] = pid

        # Upsert transaction by (store_id, external_transaction_id)
        tx_id = tx_cache.get(ln.transaction_id)
        if tx_id is None:
            inserted_tx = db.execute(
                pg_insert(SalesTransaction)
                .values(
                    store_id=store.id,
                    external_transaction_id=ln.transaction_id,
                    occurred_at_utc=ln.occurred_at_utc,
                    import_batch_id=batch.id,
                    is_demo=store.is_demo,
                )
                .on_conflict_do_nothing(constraint="uq_sales_tx_store_ext")
                .returning(SalesTransaction.id)
            ).scalar_one_or_none()
            if inserted_tx is not None:
                tx_id = inserted_tx
                new_tx_ids.add(tx_id)
            else:
                tx_id = db.execute(
                    select(SalesTransaction.id).where(
                        SalesTransaction.store_id == store.id,
                        SalesTransaction.external_transaction_id == ln.transaction_id,
                    )
                ).scalar_one()
            tx_cache[ln.transaction_id] = tx_id

        inserted_line = db.execute(
            pg_insert(SalesLine)
            .values(
                store_id=store.id,
                transaction_id=tx_id,
                product_id=pid,
                sku=ln.sku,
                product_name=ln.product_name,
                category=ln.category,
                quantity=ln.quantity,
                unit_price=ln.unit_price,
                discount=ln.discount,
                net_amount=ln.net_amount,
                line_dedup_hash=ln.line_dedup_hash,
                occurred_at_utc=ln.occurred_at_utc,
                is_demo=store.is_demo,
            )
            .on_conflict_do_nothing(constraint="uq_sales_line_dedup")
            .returning(SalesLine.id)
        ).scalar_one_or_none()

        if inserted_line is None:
            actual_dup_count += 1
        else:
            imported_count += 1
            tx_delta = 1 if tx_id in new_tx_ids else 0
            new_tx_ids.discard(tx_id)
            apply_sales_to_hourly(
                db,
                store_id=store.id,
                occurred_at_utc=ln.occurred_at_utc,
                units_delta=ln.quantity,
                net_amount_delta=ln.net_amount,
                tx_count_delta=tx_delta,
                is_demo=store.is_demo,
            )

    batch.imported_count = imported_count
    batch.error_count = 0
    db.commit()
    db.refresh(batch)

    return SalesImportBatchOut(
        id=batch.id,
        filename=batch.filename,
        file_sha256=batch.file_sha256,
        row_count=batch.row_count,
        imported_count=batch.imported_count,
        duplicate_count=actual_dup_count,
        error_count=batch.error_count,
        status=batch.status,
        imported_at_utc=batch.imported_at_utc,
    )


def list_sales_import_batches(db: Session, *, store_id: UUID, limit: int = 50) -> list[SalesImportBatchOut]:
    rows = db.execute(
        select(SalesImportBatch)
        .where(SalesImportBatch.store_id == store_id)
        .order_by(desc(SalesImportBatch.imported_at_utc))
        .limit(max(1, min(limit, 200)))
    ).scalars().all()
    return [
        SalesImportBatchOut(
            id=r.id,
            filename=r.filename,
            file_sha256=r.file_sha256,
            row_count=r.row_count,
            imported_count=r.imported_count,
            duplicate_count=max(0, r.row_count - r.imported_count - r.error_count),
            error_count=r.error_count,
            status=r.status,
            imported_at_utc=r.imported_at_utc,
        )
        for r in rows
    ]
