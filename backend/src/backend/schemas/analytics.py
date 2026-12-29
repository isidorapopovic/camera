from __future__ import annotations

from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class OverviewSeriesPoint(BaseModel):
    bucket: str
    visits_inward: int | None
    visits_outward: int | None
    sales_units: Decimal
    sales_net_amount: Decimal
    transaction_count: int
    valid_camera_minutes: int
    unknown_minutes: int
    is_unknown: bool


class OverviewTotals(BaseModel):
    visits_inward: int
    visits_outward: int
    sales_units: Decimal
    sales_net_amount: Decimal
    transaction_count: int
    valid_camera_minutes: int
    unknown_minutes: int


class OverviewOut(BaseModel):
    from_date: str
    to_date: str
    granularity: Literal["hour", "day", "month"]
    store_timezone: str
    totals: OverviewTotals
    series: list[OverviewSeriesPoint] = Field(default_factory=list)


class ZoneSummaryRow(BaseModel):
    zone_id: UUID
    zone_name: str
    zone_type: str
    camera_id: UUID
    camera_name: str
    stops_count: int
    engaged_count: int
    total_dwell_sec: Decimal
    avg_dwell_sec: float | None
    valid_camera_minutes: int
    unknown_minutes: int
    is_unknown: bool


class HeatmapZoneOut(BaseModel):
    zone_id: UUID
    zone_name: str
    zone_type: str
    polygon_norm: list[list[float]]
    centroid_norm: list[float]
    stops_count: int
    engaged_count: int
    intensity: float
    is_unknown: bool


class HeatmapCameraOut(BaseModel):
    camera_id: UUID
    camera_name: str
    status: str
    snapshot_url: str | None
    zones: list[HeatmapZoneOut] = Field(default_factory=list)


class HeatmapOut(BaseModel):
    from_date: str
    to_date: str
    store_timezone: str
    max_stops: int
    cameras: list[HeatmapCameraOut] = Field(default_factory=list)
