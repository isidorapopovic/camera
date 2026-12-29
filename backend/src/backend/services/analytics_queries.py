from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.db.models import (
    Camera,
    HourlyStoreMetric,
    HourlyZoneMetric,
    SalesLine,
    Store,
    Zone,
    ZoneProduct,
)
from backend.schemas.analytics import (
    HeatmapCameraOut,
    HeatmapOut,
    HeatmapZoneOut,
    OverviewOut,
    OverviewSeriesPoint,
    OverviewTotals,
    ZoneSummaryRow,
)
from backend.schemas.sales import SalesComparisonOut, SalesComparisonRowOut

COMPARISON_DISCLAIMER = (
    "Zone-level attention vs. units sold — directional comparison only, "
    "not an individual conversion rate."
)


def resolve_date_range_utc(
    store_tz_name: str,
    from_str: str | None,
    to_str: str | None,
) -> tuple[date, date, datetime, datetime]:
    tz = ZoneInfo(store_tz_name)
    today_local = datetime.now(tz=timezone.utc).astimezone(tz).date()
    try:
        to_d = date.fromisoformat(to_str) if to_str else today_local
        from_d = date.fromisoformat(from_str) if from_str else (to_d - timedelta(days=29))
        if from_d > to_d:
            from_d, to_d = to_d, from_d
        start_local = datetime.combine(from_d, time.min, tzinfo=tz)
        end_local = datetime.combine(to_d + timedelta(days=1), time.min, tzinfo=tz)
    except (ValueError, OverflowError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid date range; expected YYYY-MM-DD",
        ) from exc
    return from_d, to_d, start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


def _bucket_label(dt_utc: datetime, tz: ZoneInfo, granularity: Literal["hour", "day", "month"]) -> str:
    local = dt_utc.astimezone(tz)
    if granularity == "hour":
        return local.strftime("%Y-%m-%d %H:00")
    if granularity == "month":
        return local.strftime("%Y-%m")
    return local.strftime("%Y-%m-%d")


def query_overview(
    db: Session,
    *,
    store: Store,
    from_str: str | None = None,
    to_str: str | None = None,
    granularity: Literal["hour", "day", "month"] = "day",
) -> OverviewOut:
    from_d, to_d, start_utc, end_utc = resolve_date_range_utc(store.timezone, from_str, to_str)
    tz = ZoneInfo(store.timezone)

    rows = db.execute(
        select(HourlyStoreMetric)
        .where(
            HourlyStoreMetric.store_id == store.id,
            HourlyStoreMetric.bucket_start_utc >= start_utc,
            HourlyStoreMetric.bucket_start_utc < end_utc,
        )
        .order_by(HourlyStoreMetric.bucket_start_utc)
    ).scalars().all()

    grouped: dict[str, dict] = {}
    tot_in = 0
    tot_out = 0
    tot_units = Decimal("0.000")
    tot_net = Decimal("0.00")
    tot_tx = 0
    tot_valid_min = 0
    tot_unk_min = 0

    for row in rows:
        label = _bucket_label(row.bucket_start_utc, tz, granularity)
        acc = grouped.setdefault(
            label,
            {
                "visits_inward": 0,
                "visits_outward": 0,
                "sales_units": Decimal("0.000"),
                "sales_net_amount": Decimal("0.00"),
                "transaction_count": 0,
                "valid_camera_minutes": 0,
                "unknown_minutes": 0,
            },
        )
        acc["visits_inward"] += row.visits_inward
        acc["visits_outward"] += row.visits_outward
        acc["sales_units"] += row.sales_units
        acc["sales_net_amount"] += row.sales_net_amount
        acc["transaction_count"] += row.transaction_count
        acc["valid_camera_minutes"] += row.valid_camera_minutes
        acc["unknown_minutes"] += row.unknown_minutes

        tot_in += row.visits_inward
        tot_out += row.visits_outward
        tot_units += row.sales_units
        tot_net += row.sales_net_amount
        tot_tx += row.transaction_count
        tot_valid_min += row.valid_camera_minutes
        tot_unk_min += row.unknown_minutes

    series: list[OverviewSeriesPoint] = []
    for label in sorted(grouped.keys()):
        acc = grouped[label]
        is_unk = acc["valid_camera_minutes"] == 0
        series.append(
            OverviewSeriesPoint(
                bucket=label,
                visits_inward=None if is_unk else acc["visits_inward"],
                visits_outward=None if is_unk else acc["visits_outward"],
                sales_units=acc["sales_units"],
                sales_net_amount=acc["sales_net_amount"],
                transaction_count=acc["transaction_count"],
                valid_camera_minutes=acc["valid_camera_minutes"],
                unknown_minutes=acc["unknown_minutes"],
                is_unknown=is_unk,
            )
        )

    return OverviewOut(
        from_date=from_d.isoformat(),
        to_date=to_d.isoformat(),
        granularity=granularity,
        store_timezone=store.timezone,
        totals=OverviewTotals(
            visits_inward=tot_in,
            visits_outward=tot_out,
            sales_units=tot_units,
            sales_net_amount=tot_net,
            transaction_count=tot_tx,
            valid_camera_minutes=tot_valid_min,
            unknown_minutes=tot_unk_min,
        ),
        series=series,
    )


def query_zones_summary(
    db: Session,
    *,
    store: Store,
    from_str: str | None = None,
    to_str: str | None = None,
) -> list[ZoneSummaryRow]:
    _from_d, _to_d, start_utc, end_utc = resolve_date_range_utc(store.timezone, from_str, to_str)

    zones = db.execute(
        select(Zone)
        .where(
            Zone.store_id == store.id,
            Zone.is_active.is_(True),
            Zone.zone_type.in_(("aisle", "shelf")),
        )
        .order_by(Zone.name)
    ).scalars().all()
    if not zones:
        return []

    cam_map = {
        c.id: c
        for c in db.execute(select(Camera).where(Camera.store_id == store.id)).scalars().all()
    }
    agg_rows = db.execute(
        select(
            HourlyZoneMetric.zone_id,
            func.coalesce(func.sum(HourlyZoneMetric.stops_count), 0),
            func.coalesce(func.sum(HourlyZoneMetric.engaged_count), 0),
            func.coalesce(func.sum(HourlyZoneMetric.total_dwell_sec), Decimal("0.00")),
            func.coalesce(func.sum(HourlyZoneMetric.valid_camera_minutes), 0),
            func.coalesce(func.sum(HourlyZoneMetric.unknown_minutes), 0),
        )
        .where(
            HourlyZoneMetric.store_id == store.id,
            HourlyZoneMetric.bucket_start_utc >= start_utc,
            HourlyZoneMetric.bucket_start_utc < end_utc,
        )
        .group_by(HourlyZoneMetric.zone_id)
    ).all()
    agg_map = {r[0]: r for r in agg_rows}

    out: list[ZoneSummaryRow] = []
    for z in zones:
        cam = cam_map.get(z.camera_id)
        r = agg_map.get(z.id)
        stops = int(r[1]) if r else 0
        engaged = int(r[2]) if r else 0
        dwell = Decimal(r[3]) if r else Decimal("0.00")
        valid_m = int(r[4]) if r else 0
        unk_m = int(r[5]) if r else 0
        is_unk = valid_m == 0
        avg_dwell = round(float(dwell) / stops, 2) if (not is_unk and stops > 0) else None
        out.append(
            ZoneSummaryRow(
                zone_id=z.id,
                zone_name=z.name,
                zone_type=z.zone_type,
                camera_id=z.camera_id,
                camera_name=cam.name if cam else "Unknown camera",
                stops_count=stops,
                engaged_count=engaged,
                total_dwell_sec=dwell,
                avg_dwell_sec=avg_dwell,
                valid_camera_minutes=valid_m,
                unknown_minutes=unk_m,
                is_unknown=is_unk,
            )
        )
    return out


def _latest_camera_snapshot_url(media_root: str | Path, store_id: UUID, camera_id: UUID) -> str | None:
    store_dir = Path(media_root) / "snapshots" / str(store_id)
    if not store_dir.is_dir():
        return None
    matches = sorted(store_dir.glob(f"{camera_id}_*.png"), reverse=True)
    if not matches:
        return None
    return f"/api/v1/media/snapshots/{matches[0].name}"


def _centroid(poly: list[list[float]]) -> list[float]:
    if not poly:
        return [0.5, 0.5]
    cx = sum(p[0] for p in poly) / len(poly)
    cy = sum(p[1] for p in poly) / len(poly)
    return [round(cx, 4), round(cy, 4)]


def query_heatmap(
    db: Session,
    *,
    store: Store,
    media_root: str | Path,
    from_str: str | None = None,
    to_str: str | None = None,
) -> HeatmapOut:
    from_d, to_d, _start_utc, _end_utc = resolve_date_range_utc(store.timezone, from_str, to_str)
    summaries = {r.zone_id: r for r in query_zones_summary(db, store=store, from_str=from_str, to_str=to_str)}
    max_stops = max((r.stops_count for r in summaries.values() if not r.is_unknown), default=0)

    cams = db.execute(select(Camera).where(Camera.store_id == store.id).order_by(Camera.name)).scalars().all()
    zones = db.execute(
        select(Zone).where(
            Zone.store_id == store.id,
            Zone.is_active.is_(True),
            Zone.zone_type.in_(("aisle", "shelf")),
        )
    ).scalars().all()
    zones_by_cam: dict[UUID, list[Zone]] = defaultdict(list)
    for z in zones:
        zones_by_cam[z.camera_id].append(z)

    cam_out: list[HeatmapCameraOut] = []
    for cam in cams:
        hz: list[HeatmapZoneOut] = []
        for z in zones_by_cam.get(cam.id, ()):
            s = summaries.get(z.id)
            stops = s.stops_count if s else 0
            engaged = s.engaged_count if s else 0
            is_unk = s.is_unknown if s else True
            intensity = round(stops / max_stops, 3) if (not is_unk and max_stops > 0) else 0.0
            hz.append(
                HeatmapZoneOut(
                    zone_id=z.id,
                    zone_name=z.name,
                    zone_type=z.zone_type,
                    polygon_norm=z.polygon_norm,
                    centroid_norm=_centroid(z.polygon_norm),
                    stops_count=stops,
                    engaged_count=engaged,
                    intensity=intensity,
                    is_unknown=is_unk,
                )
            )
        cam_out.append(
            HeatmapCameraOut(
                camera_id=cam.id,
                camera_name=cam.name,
                status=cam.status,
                snapshot_url=_latest_camera_snapshot_url(media_root, store.id, cam.id),
                zones=hz,
            )
        )

    return HeatmapOut(
        from_date=from_d.isoformat(),
        to_date=to_d.isoformat(),
        store_timezone=store.timezone,
        max_stops=max_stops,
        cameras=cam_out,
    )


def query_sales_comparison(
    db: Session,
    *,
    store: Store,
    from_str: str | None = None,
    to_str: str | None = None,
    zone_id: UUID | None = None,
) -> SalesComparisonOut:
    from_d, to_d, start_utc, end_utc = resolve_date_range_utc(store.timezone, from_str, to_str)

    # Store totals sum sales_line DIRECTLY — never joined through zone_product.
    store_totals = db.execute(
        select(
            func.coalesce(func.sum(SalesLine.quantity), Decimal("0.000")),
            func.coalesce(func.sum(SalesLine.net_amount), Decimal("0.00")),
        ).where(
            SalesLine.store_id == store.id,
            SalesLine.occurred_at_utc >= start_utc,
            SalesLine.occurred_at_utc < end_utc,
        )
    ).one()
    store_total_units = Decimal(store_totals[0])
    store_total_net = Decimal(store_totals[1])

    zone_summaries = query_zones_summary(db, store=store, from_str=from_str, to_str=to_str)
    if zone_id is not None:
        zone_summaries = [zs for zs in zone_summaries if zs.zone_id == zone_id]

    # Map product_id -> all linked zone_ids for shared-SKU detection.
    zp_rows = db.execute(
        select(ZoneProduct.zone_id, ZoneProduct.product_id, ZoneProduct.is_primary)
        .join(Zone, Zone.id == ZoneProduct.zone_id)
        .where(Zone.store_id == store.id, Zone.is_active.is_(True))
    ).all()
    product_zone_counts: dict[UUID, int] = defaultdict(int)
    primary_products_by_zone: dict[UUID, set[UUID]] = defaultdict(set)
    all_products_by_zone: dict[UUID, set[UUID]] = defaultdict(set)
    secondary_products_by_zone: dict[UUID, set[UUID]] = defaultdict(set)

    for zid, pid, is_prim in zp_rows:
        product_zone_counts[pid] += 1
        all_products_by_zone[zid].add(pid)
        if is_prim:
            primary_products_by_zone[zid].add(pid)
        else:
            secondary_products_by_zone[zid].add(pid)

    sales_by_product = db.execute(
        select(
            SalesLine.product_id,
            func.coalesce(func.sum(SalesLine.quantity), Decimal("0.000")),
            func.coalesce(func.sum(SalesLine.net_amount), Decimal("0.00")),
        )
        .where(
            SalesLine.store_id == store.id,
            SalesLine.product_id.is_not(None),
            SalesLine.occurred_at_utc >= start_utc,
            SalesLine.occurred_at_utc < end_utc,
        )
        .group_by(SalesLine.product_id)
    ).all()
    prod_sales_map: dict[UUID, tuple[Decimal, Decimal]] = {
        r[0]: (Decimal(r[1]), Decimal(r[2])) for r in sales_by_product
    }

    rows: list[SalesComparisonRowOut] = []
    for zs in zone_summaries:
        prim_pids = primary_products_by_zone.get(zs.zone_id, set())
        all_pids = all_products_by_zone.get(zs.zone_id, set())
        sec_pids = secondary_products_by_zone.get(zs.zone_id, set())

        units = Decimal("0")
        net = Decimal("0")
        for pid in prim_pids:
            pu, pn = prod_sales_map.get(pid, (Decimal("0"), Decimal("0")))
            units += pu
            net += pn

        shared_count = sum(1 for pid in all_pids if product_zone_counts[pid] > 1)
        sec_count = len(sec_pids)
        badge: str | None = None
        if sec_count > 0:
            badge = f"Secondary placement ({sec_count} SKU(s)) — sales attributed to primary zone"
        elif shared_count > 0:
            max_others = max((product_zone_counts[pid] - 1 for pid in all_pids if product_zone_counts[pid] > 1), default=1)
            badge = f"Shared SKU — also linked to {max_others} other zone(s)"

        units_per_100: float | None = None
        if not zs.is_unknown and zs.stops_count > 0:
            units_per_100 = round(float(units) / zs.stops_count * 100.0, 2)

        rows.append(
            SalesComparisonRowOut(
                zone_id=zs.zone_id,
                zone_name=zs.zone_name,
                zone_type=zs.zone_type,
                stops_count=zs.stops_count,
                engaged_count=zs.engaged_count,
                units_sold=units,
                net_amount=net,
                units_per_100_stops=units_per_100,
                is_unknown=zs.is_unknown,
                shared_sku_count=shared_count,
                secondary_sku_count=sec_count,
                shared_badge=badge,
            )
        )

    return SalesComparisonOut(
        from_date=from_d.isoformat(),
        to_date=to_d.isoformat(),
        store_timezone=store.timezone,
        store_total_units=store_total_units,
        store_total_net_amount=store_total_net,
        disclaimer=COMPARISON_DISCLAIMER,
        rows=rows,
    )


def escape_csv_cell(value: object) -> str:
    """Neutralize spreadsheet formula injection on text cells (including leading whitespace)."""
    if value is None:
        return ""
    s = str(value)
    stripped = s.lstrip(" ")
    if stripped and stripped[0] in ("=", "+", "@", "\t", "\r"):
        return "'" + s
    if stripped.startswith("-"):
        try:
            Decimal(stripped)
            return s
        except Exception:
            return "'" + s
    return s


def export_analytics_csv(
    db: Session,
    *,
    store: Store,
    dataset: Literal["overview", "zones", "sales_comparison"],
    from_str: str | None = None,
    to_str: str | None = None,
) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)

    if dataset == "overview":
        ov = query_overview(db, store=store, from_str=from_str, to_str=to_str, granularity="day")
        writer.writerow([
            "bucket",
            "visits_inward",
            "visits_outward",
            "sales_units",
            "sales_net_amount",
            "transaction_count",
            "valid_camera_minutes",
            "unknown_minutes",
            "is_unknown",
        ])
        for pt in ov.series:
            writer.writerow([
                escape_csv_cell(pt.bucket),
                "unknown" if pt.is_unknown else pt.visits_inward,
                "unknown" if pt.is_unknown else pt.visits_outward,
                str(pt.sales_units),
                str(pt.sales_net_amount),
                pt.transaction_count,
                pt.valid_camera_minutes,
                pt.unknown_minutes,
                pt.is_unknown,
            ])
    elif dataset == "zones":
        rows = query_zones_summary(db, store=store, from_str=from_str, to_str=to_str)
        writer.writerow([
            "zone_name",
            "zone_type",
            "camera_name",
            "stops_count",
            "engaged_count",
            "total_dwell_sec",
            "avg_dwell_sec",
            "valid_camera_minutes",
            "unknown_minutes",
            "is_unknown",
        ])
        for r in rows:
            writer.writerow([
                escape_csv_cell(r.zone_name),
                escape_csv_cell(r.zone_type),
                escape_csv_cell(r.camera_name),
                r.stops_count,
                r.engaged_count,
                str(r.total_dwell_sec),
                "" if r.avg_dwell_sec is None else r.avg_dwell_sec,
                r.valid_camera_minutes,
                r.unknown_minutes,
                r.is_unknown,
            ])
    else:
        comp = query_sales_comparison(db, store=store, from_str=from_str, to_str=to_str)
        writer.writerow([
            "zone_name",
            "zone_type",
            "stops_count",
            "engaged_count",
            "units_sold",
            "net_amount",
            "units_per_100_stops",
            "is_unknown",
            "shared_badge",
        ])
        for r in comp.rows:
            writer.writerow([
                escape_csv_cell(r.zone_name),
                escape_csv_cell(r.zone_type),
                r.stops_count,
                r.engaged_count,
                str(r.units_sold),
                str(r.net_amount),
                "" if r.units_per_100_stops is None else r.units_per_100_stops,
                r.is_unknown,
                escape_csv_cell(r.shared_badge or ""),
            ])
        writer.writerow([])
        writer.writerow([escape_csv_cell(COMPARISON_DISCLAIMER)])

    return buf.getvalue()
