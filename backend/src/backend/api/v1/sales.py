from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from sqlalchemy.orm import Session

from backend.auth.dependencies import get_current_user, require_role
from backend.db.models import Store, User
from backend.db.session import get_db
from backend.schemas.sales import SalesDryRunOut, SalesImportBatchOut
from backend.services.sales_import import list_sales_import_batches, process_sales_csv_import

router = APIRouter(prefix="/sales", tags=["sales"])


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
    raw_bytes = await file.read()
    result = process_sales_csv_import(
        db,
        store=store,
        user_id=user.id,
        filename=file.filename,
        raw_bytes=raw_bytes,
        dry_run=dry_run,
    )
    response.status_code = status.HTTP_200_OK if dry_run else status.HTTP_201_CREATED
    return result
