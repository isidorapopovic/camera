from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from backend.auth.dependencies import get_current_user
from backend.config import get_settings
from backend.db.models import Store, User
from backend.db.session import get_db
from backend.schemas.analytics import HeatmapOut, OverviewOut, ZoneSummaryRow
from backend.services.analytics_queries import (
    export_analytics_csv,
    query_heatmap,
    query_overview,
    query_sales_comparison,
    query_zones_summary,
)

router = APIRouter(prefix="/analytics", tags=["analytics"])


def _get_store(db: Session, user: User) -> Store:
    store = db.get(Store, user.store_id)
    if store is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Store not found")
    return store


@router.get("/overview", response_model=OverviewOut)
def get_overview(
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
    granularity: Literal["hour", "day", "month"] = Query(default="day"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OverviewOut:
    return query_overview(
        db,
        store=_get_store(db, user),
        from_str=from_date,
        to_str=to_date,
        granularity=granularity,
    )


@router.get("/zones", response_model=list[ZoneSummaryRow])
def get_zones_summary(
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ZoneSummaryRow]:
    return query_zones_summary(
        db,
        store=_get_store(db, user),
        from_str=from_date,
        to_str=to_date,
    )


@router.get("/heatmap", response_model=HeatmapOut)
def get_heatmap(
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> HeatmapOut:
    settings = get_settings()
    return query_heatmap(
        db,
        store=_get_store(db, user),
        media_root=settings.media_root,
        from_str=from_date,
        to_str=to_date,
    )


@router.get("/export.csv")
def export_csv(
    dataset: Literal["overview", "zones", "sales_comparison"] = Query(default="overview"),
    from_date: str | None = Query(default=None, alias="from"),
    to_date: str | None = Query(default=None, alias="to"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    csv_text = export_analytics_csv(
        db,
        store=_get_store(db, user),
        dataset=dataset,
        from_str=from_date,
        to_str=to_date,
    )
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="shelfsense_{dataset}.csv"'},
    )
