from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field


class SalesRowErrorOut(BaseModel):
    line_number: int
    column: str
    code: str
    message: str


class SalesDryRunOut(BaseModel):
    row_count: int
    valid_count: int
    error_count: int
    duplicate_count: int
    is_duplicate_file: bool = False
    errors: list[SalesRowErrorOut] = Field(default_factory=list)


class SalesImportBatchOut(BaseModel):
    id: UUID
    filename: str
    file_sha256: str
    row_count: int
    imported_count: int
    duplicate_count: int
    error_count: int
    status: str
    imported_at_utc: datetime


class SalesComparisonRowOut(BaseModel):
    zone_id: UUID
    zone_name: str
    zone_type: str
    stops_count: int
    engaged_count: int
    units_sold: Decimal
    net_amount: Decimal
    units_per_100_stops: float | None
    is_unknown: bool
    shared_sku_count: int = 0
    secondary_sku_count: int = 0
    shared_badge: str | None = None


class SalesComparisonOut(BaseModel):
    from_date: str
    to_date: str
    store_timezone: str
    store_total_units: Decimal
    store_total_net_amount: Decimal
    disclaimer: str
    rows: list[SalesComparisonRowOut] = Field(default_factory=list)
