from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from sqlalchemy.orm import Session

from backend.auth.dependencies import get_current_user, require_role
from backend.auth.security_middleware import read_upload_bounded
from backend.config import get_settings
from backend.db.models import Store, User
from backend.db.session import get_db
from backend.schemas.sales import SalesComparisonOut, SalesDryRunOut, SalesImportBatchOut
from backend.services.analytics_queries import query_sales_comparison
from backend.services.audit import record_audit_event
from backend.services.sales_import import list_sales_import_batches, process_sales_csv_import

router = APIRouter(prefix="/sales", tags=["sales"])


@router.get("/comparison", response_model=SalesComparisonOut)
def get_sales_comparison(
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
    zone_id: UUID | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SalesComparisonOut:
    store = db.get(Store, user.store_id)
    if store is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Store not found")
    return query_sales_comparison(
        db,
        store=store,
        from_str=from_date,
        to_str=to_date,
        zone_id=zone_id,
    )


@router.get("/imports", response_model=list[SalesImportBatchOut])
def get_sales_imports(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[SalesImportBatchOut]:
    return list_sales_import_batches(db, store_id=user.store_id)


@router.post("/imports")
async def upload_sales_csv(
    response: Response,
    file: UploadFile = File(...),
    dry_run: bool = Query(default=False),
    user: User = Depends(require_role("owner")),
    db: Session = Depends(get_db),
) -> SalesDryRunOut | SalesImportBatchOut:
    store = db.get(Store, user.store_id)
    if store is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Store not found")
    settings = get_settings()
    raw_bytes = await read_upload_bounded(file, settings.max_csv_upload_bytes, label="CSV")
    result = process_sales_csv_import(
        db,
        store=store,
        user_id=user.id,
        filename=file.filename,
        raw_bytes=raw_bytes,
        dry_run=dry_run,
    )
    if not dry_run:
        record_audit_event(
            db,
            event_type="sales.imported",
            store_id=user.store_id,
            actor_user_id=user.id,
            target_type="sales_import_batch",
            target_id=getattr(result, "id", None),
            metadata={"filename": file.filename or "upload.csv", "imported_count": getattr(result, "imported_count", 0)},
        )
    response.status_code = status.HTTP_200_OK if dry_run else status.HTTP_201_CREATED
    return result
