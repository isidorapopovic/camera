from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from backend.db.models import (
    Alert,
    HourlyStoreMetric,
    HourlyZoneMetric,
    Product,
    PromotionSuggestion,
    SalesLine,
    Store,
    Zone,
    ZoneProduct,
)

RULE_VERSION = "promo_rules_v1"
PROMO_COMPARISON_DISCLAIMER = (
    "Directional zone-level evidence only, not an individual conversion rate. "
    "Do not claim a promotion worked without a matched comparison period."
)

_WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

DEFAULT_CONFIG: dict[str, float | int] = {
    "min_days": 14,
    "quiet_min_days": 28,
    "min_uptime_pct": 70.0,
    "stockout_alert_min": 3,
    "stockout_empty_ratio_min": 0.15,
    "stockout_min_valid_hours": 10.0,
    "min_stops": 50,
    "dwell_ratio_min": 1.5,
    "sales_ratio_max": 0.5,
    "min_baseline_units": 10.0,
    "quiet_min_weekday_obs": 4,
    "quiet_visit_ratio_max": 0.5,
    "quiet_bucket_uptime_min": 70.0,
}


@dataclass(slots=True)
class PromoGenerationResult:
    status: str
    reasons: list[str] = field(default_factory=list)
    created: list[PromotionSuggestion] = field(default_factory=list)
    expired_count: int = 0


def _cfg(store: Store) -> dict[str, float | int]:
    merged = dict(DEFAULT_CONFIG)
    for k, v in (store.promo_config_json or {}).items():
        if k in merged and isinstance(v, (int, float)):
            merged[k] = v
    return merged


def _closed_dates_set(store: Store) -> set[str]:
    raw = (store.open_hours_json or {}).get("closed_dates")
    if not isinstance(raw, list):
        return set()
    return {str(d).strip() for d in raw if isinstance(d, str)}


def _open_hours_for_weekday(store: Store, weekday: int) -> list[tuple[int, int]] | None:
    """Return list of (start_hour, end_hour_exclusive) tuples, or None if unconfigured."""
    oh = store.open_hours_json or {}
    has_any_day = any(k in oh for k in _WEEKDAY_KEYS)
    if not has_any_day:
        return None
    windows = oh.get(_WEEKDAY_KEYS[weekday])
    if not isinstance(windows, list):
        return []
    parsed: list[tuple[int, int]] = []
    for win in windows:
        if not isinstance(win, (list, tuple)) or len(win) != 2:
            continue
        try:
            sh = int(str(win[0]).split(":")[0])
            eh = int(str(win[1]).split(":")[0])
            if eh > sh:
                parsed.append((sh, eh))
        except ValueError:
            continue
    return parsed


def _is_open_hour(local_dt: datetime, store: Store, closed_dates: set[str]) -> bool:
    if local_dt.strftime("%Y-%m-%d") in closed_dates:
        return False
    windows = _open_hours_for_weekday(store, local_dt.weekday())
    if windows is None:
        return True
    return any(sh <= local_dt.hour < eh for sh, eh in windows)


def _scheduled_open_minutes_in_window(
    start_utc: datetime,
    end_utc: datetime,
    store: Store,
    tz: ZoneInfo,
    closed_dates: set[str],
) -> int:
    total = 0
    cursor = start_utc.astimezone(tz).replace(minute=0, second=0, microsecond=0)
    end_local = end_utc.astimezone(tz)
    while cursor < end_local:
        if _is_open_hour(cursor, store, closed_dates):
            total += 60
        cursor += timedelta(hours=1)
    return total


def _serialize_suggestion(db: Session, row: PromotionSuggestion) -> dict[str, Any]:
    zone = db.get(Zone, row.zone_id) if row.zone_id is not None else None
    prod = db.get(Product, row.product_id) if row.product_id is not None else None
    return {
        "id": row.id,
        "store_id": row.store_id,
        "zone_id": row.zone_id,
        "zone_name": zone.name if zone else None,
        "product_id": row.product_id,
        "product_name": prod.name if prod else None,
        "product_sku": prod.sku if prod else None,
        "rule_code": row.rule_code,
        "status": row.status,
        "title": row.title,
        "recommendation_text": row.recommendation_text,
        "window_start_utc": row.window_start_utc,
        "window_end_utc": row.window_end_utc,
        "sample_size_json": row.sample_size_json,
        "evidence_json": row.evidence_json,
        "comparison_disclaimer": row.comparison_disclaimer,
        "decided_at_utc": row.decided_at_utc,
        "decision_note": row.decision_note,
        "created_at_utc": row.created_at_utc,
        "is_demo": row.is_demo,
    }


def list_suggestions(
    db: Session,
    *,
    store_id: UUID,
    status_filter: str | None = None,
) -> list[dict[str, Any]]:
    stmt = select(PromotionSuggestion).where(PromotionSuggestion.store_id == store_id)
    if status_filter and status_filter != "all":
        stmt = stmt.where(PromotionSuggestion.status == status_filter)
    stmt = stmt.order_by(PromotionSuggestion.created_at_utc.desc())
    rows = db.execute(stmt).scalars().all()
    return [_serialize_suggestion(db, r) for r in rows]


def generate_suggestions(
    db: Session,
    *,
    store_id: UUID,
    as_of_utc: datetime | None = None,
) -> PromoGenerationResult:
    """Evaluate all 3 explainable promotion rules in plain Python code."""
    store = db.get(Store, store_id)
    if store is None:
        return PromoGenerationResult(status="insufficient_data", reasons=["Store not found."])

    cfg = _cfg(store)
    tz = ZoneInfo(store.timezone)
    closed_dates = _closed_dates_set(store)

    window_end = (as_of_utc or datetime.now(tz=timezone.utc)).astimezone(timezone.utc)
    local_today_start = window_end.astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    window_start_14d = (local_today_start - timedelta(days=14)).astimezone(timezone.utc)
    window_start_60d = (local_today_start - timedelta(days=60)).astimezone(timezone.utc)

    # Fetch 60d store hourly metrics once for global guards & Rule 3
    all_store_metrics = db.execute(
        select(HourlyStoreMetric)
        .where(
            HourlyStoreMetric.store_id == store.id,
            HourlyStoreMetric.bucket_start_utc >= window_start_60d,
            HourlyStoreMetric.bucket_start_utc <= window_end,
        )
        .order_by(HourlyStoreMetric.bucket_start_utc)
    ).scalars().all()

    open_14d = [
        m
        for m in all_store_metrics
        if m.bucket_start_utc >= window_start_14d and _is_open_hour(m.bucket_start_utc.astimezone(tz), store, closed_dates)
    ]
    open_60d = [
        m for m in all_store_metrics if _is_open_hour(m.bucket_start_utc.astimezone(tz), store, closed_dates)
    ]

    valid_days_14d = {
        m.bucket_start_utc.astimezone(tz).strftime("%Y-%m-%d")
        for m in open_14d
        if m.valid_camera_minutes > 0
    }
    valid_days_60d = {
        m.bucket_start_utc.astimezone(tz).strftime("%Y-%m-%d")
        for m in open_60d
        if m.valid_camera_minutes > 0
    }

    valid_min_14d = sum(m.valid_camera_minutes for m in open_14d)
    unknown_min_14d = sum(m.unknown_minutes for m in open_14d)
    denom_min_14d = max(valid_min_14d + unknown_min_14d, 1)
    # Also respect scheduled hours only when we have at least 14d of recorded data
    if len(open_14d) > 0:
        uptime_pct_14d = min(100.0, (valid_min_14d / denom_min_14d) * 100.0)
    else:
        uptime_pct_14d = 0.0

    # Exclude closed holiday dates from the 14-day minimum open-day requirement
    closed_in_14d = 0
    cursor_d = window_start_14d.astimezone(tz).date()
    end_d = local_today_start.date()
    while cursor_d < end_d:
        if cursor_d.isoformat() in closed_dates:
            closed_in_14d += 1
        cursor_d += timedelta(days=1)
    effective_min_days = max(1, int(cfg["min_days"]) - closed_in_14d)

    reasons: list[str] = []
    if len(valid_days_14d) < effective_min_days:
        reasons.append(
            f"Need at least {int(cfg['min_days'])} valid open days in the last 14 days (found {len(valid_days_14d)}, excluding {closed_in_14d} closed holiday(s))."
        )
    if uptime_pct_14d < float(cfg["min_uptime_pct"]):
        reasons.append(
            f"Need at least {float(cfg['min_uptime_pct']):.0f}% valid camera uptime during open hours (found {uptime_pct_14d:.1f}%)."
        )
    if reasons:
        return PromoGenerationResult(status="insufficient_data", reasons=reasons)

    # Expire prior unactioned pending suggestions before creating the fresh batch
    expired_res = db.execute(
        update(PromotionSuggestion)
        .where(
            PromotionSuggestion.store_id == store.id,
            PromotionSuggestion.status == "pending",
        )
        .values(status="expired")
    )
    expired_count = int(expired_res.rowcount or 0)

    zones = db.execute(
        select(Zone).where(
            Zone.store_id == store.id,
            Zone.is_active.is_(True),
            Zone.zone_type.in_(("aisle", "shelf")),
        )
    ).scalars().all()
    zone_map = {z.id: z for z in zones}

    # Primary ZoneProduct links
    zp_rows = db.execute(
        select(ZoneProduct.zone_id, ZoneProduct.product_id)
        .join(Zone, Zone.id == ZoneProduct.zone_id)
        .where(
            Zone.store_id == store.id,
            Zone.is_active.is_(True),
            ZoneProduct.is_primary.is_(True),
        )
    ).all()
    primary_pids_by_zone: dict[UUID, list[UUID]] = defaultdict(list)
    for zid, pid in zp_rows:
        primary_pids_by_zone[zid].append(pid)

    # 14d zone metrics (open non-closed hours)
    zone_metrics_14d = db.execute(
        select(HourlyZoneMetric).where(
            HourlyZoneMetric.store_id == store.id,
            HourlyZoneMetric.bucket_start_utc >= window_start_14d,
            HourlyZoneMetric.bucket_start_utc <= window_end,
        )
    ).scalars().all()

    zm_agg: dict[UUID, dict[str, int]] = defaultdict(
        lambda: {"stops": 0, "engaged": 0, "full": 0, "low": 0, "empty": 0, "valid_min": 0}
    )
    for zm in zone_metrics_14d:
        if not _is_open_hour(zm.bucket_start_utc.astimezone(tz), store, closed_dates):
            continue
        acc = zm_agg[zm.zone_id]
        acc["stops"] += zm.stops_count
        acc["engaged"] += zm.engaged_count
        acc["full"] += zm.shelf_checks_full
        acc["low"] += zm.shelf_checks_low
        acc["empty"] += zm.shelf_checks_empty
        acc["valid_min"] += zm.valid_camera_minutes

    # Confirmed shelf_empty alerts (excluding false_alarm) in 14d window
    alert_rows = db.execute(
        select(Alert.zone_id, func.count(Alert.id))
        .where(
            Alert.store_id == store.id,
            Alert.alert_type == "shelf_empty",
            Alert.status != "false_alarm",
            Alert.zone_id.is_not(None),
            Alert.opened_at_utc >= window_start_14d,
            Alert.opened_at_utc <= window_end,
        )
        .group_by(Alert.zone_id)
    ).all()
    empty_alerts_by_zone: dict[UUID, int] = {r[0]: int(r[1]) for r in alert_rows}

    created: list[PromotionSuggestion] = []
    suppressed_zone_ids: set[UUID] = set()

    # ── Rule 1: FREQUENT_STOCKOUT_NO_PROMO (highest precedence) ──────────────
    for z in zones:
        if z.zone_type != "shelf":
            continue
        acc = zm_agg[z.id]
        valid_hours = acc["valid_min"] / 60.0
        total_shelf_checks = acc["full"] + acc["low"] + acc["empty"]
        empty_ratio = (acc["empty"] / total_shelf_checks) if total_shelf_checks > 0 else 0.0
        confirmed_alerts = empty_alerts_by_zone.get(z.id, 0)

        hits_alerts = confirmed_alerts >= int(cfg["stockout_alert_min"])
        hits_ratio = valid_hours >= float(cfg["stockout_min_valid_hours"]) and empty_ratio >= float(cfg["stockout_empty_ratio_min"])
        if hits_alerts or hits_ratio:
            suppressed_zone_ids.add(z.id)
            pids = primary_pids_by_zone.get(z.id, [])
            sample = {
                "confirmed_empty_alerts_14d": confirmed_alerts,
                "valid_open_hours": round(valid_hours, 1),
                "total_shelf_checks": total_shelf_checks,
                "empty_checks": acc["empty"],
                "uptime_pct": round(uptime_pct_14d, 1),
            }
            evidence = {
                "rule_code": "FREQUENT_STOCKOUT_NO_PROMO",
                "rule_version": RULE_VERSION,
                "window_start_utc": window_start_14d.isoformat().replace("+00:00", "Z"),
                "window_end_utc": window_end.isoformat().replace("+00:00", "Z"),
                "store_timezone": store.timezone,
                "sample_size": sample,
                "observed_metrics": {
                    "confirmed_empty_alerts_14d": confirmed_alerts,
                    "empty_check_ratio": round(empty_ratio, 4),
                    "valid_open_hours": round(valid_hours, 1),
                },
                "thresholds": {
                    "stockout_alert_min": int(cfg["stockout_alert_min"]),
                    "stockout_empty_ratio_min": float(cfg["stockout_empty_ratio_min"]),
                    "stockout_min_valid_hours": float(cfg["stockout_min_valid_hours"]),
                },
                "explanation": (
                    f"{z.name} recorded {confirmed_alerts} confirmed empty-shelf alerts "
                    f"and {empty_ratio * 100:.1f}% empty checks over the last 14 days. "
                    f"Restock earlier instead of promoting."
                ),
                "comparison_disclaimer": PROMO_COMPARISON_DISCLAIMER,
            }
            s = PromotionSuggestion(
                store_id=store.id,
                zone_id=z.id,
                product_id=pids[0] if pids else None,
                rule_code="FREQUENT_STOCKOUT_NO_PROMO",
                status="pending",
                title=f"Restock earlier: {z.name}",
                recommendation_text=(
                    f"Increase shelf facing or restock {z.name} earlier — do not run a promotion on a shelf that frequently runs out."
                ),
                window_start_utc=window_start_14d,
                window_end_utc=window_end,
                sample_size_json=sample,
                evidence_json=evidence,
                comparison_disclaimer=PROMO_COMPARISON_DISCLAIMER,
                is_demo=store.is_demo,
            )
            db.add(s)
            created.append(s)

    # ── Rule 2: HIGH_DWELL_LOW_SALES (suppressed by Rule 1) ──────────────────
    sales_rows_14d = db.execute(
        select(
            SalesLine.product_id,
            func.coalesce(func.sum(SalesLine.quantity), Decimal("0")),
        )
        .where(
            SalesLine.store_id == store.id,
            SalesLine.product_id.is_not(None),
            SalesLine.occurred_at_utc >= window_start_14d,
            SalesLine.occurred_at_utc <= window_end,
        )
        .group_by(SalesLine.product_id)
    ).all()
    units_by_product: dict[UUID, float] = {r[0]: float(r[1]) for r in sales_rows_14d}

    stops_all_zones = [zm_agg[z.id]["stops"] for z in zones if zm_agg[z.id]["valid_min"] > 0]
    store_median_stops = float(statistics.median(stops_all_zones)) if stops_all_zones else 0.0

    linked_zone_rates: list[float] = []
    linked_total_units = 0.0
    units_by_zone: dict[UUID, float] = {}
    for z in zones:
        pids = primary_pids_by_zone.get(z.id, [])
        if not pids:
            continue
        z_units = sum(units_by_product.get(pid, 0.0) for pid in pids)
        units_by_zone[z.id] = z_units
        linked_total_units += z_units
        z_stops = zm_agg[z.id]["stops"]
        if z_stops > 0:
            linked_zone_rates.append((z_units / z_stops) * 100.0)

    baseline_median_u100 = float(statistics.median(linked_zone_rates)) if linked_zone_rates else 0.0

    for z in zones:
        if z.id in suppressed_zone_ids:
            continue
        pids = primary_pids_by_zone.get(z.id, [])
        if not pids:
            continue
        acc = zm_agg[z.id]
        z_stops = acc["stops"]
        z_units = units_by_zone.get(z.id, 0.0)
        if z_stops < int(cfg["min_stops"]) or store_median_stops <= 0 or baseline_median_u100 <= 0:
            continue
        if linked_total_units < float(cfg["min_baseline_units"]):
            continue
        z_u100 = (z_units / z_stops) * 100.0
        high_dwell = z_stops >= float(cfg["dwell_ratio_min"]) * store_median_stops
        low_sales = z_u100 <= float(cfg["sales_ratio_max"]) * baseline_median_u100
        if high_dwell and low_sales:
            lowest_pid = min(pids, key=lambda pid: units_by_product.get(pid, 0.0))
            sample = {
                "stops_count": z_stops,
                "engaged_count": acc["engaged"],
                "units_sold": round(z_units, 1),
                "baseline_total_units": round(linked_total_units, 1),
                "valid_open_hours": round(acc["valid_min"] / 60.0, 1),
                "uptime_pct": round(uptime_pct_14d, 1),
            }
            evidence = {
                "rule_code": "HIGH_DWELL_LOW_SALES",
                "rule_version": RULE_VERSION,
                "window_start_utc": window_start_14d.isoformat().replace("+00:00", "Z"),
                "window_end_utc": window_end.isoformat().replace("+00:00", "Z"),
                "store_timezone": store.timezone,
                "sample_size": sample,
                "observed_metrics": {
                    "zone_stops_14d": z_stops,
                    "store_median_stops_14d": round(store_median_stops, 1),
                    "units_per_100_stops": round(z_u100, 2),
                    "baseline_median_units_per_100_stops": round(baseline_median_u100, 2),
                },
                "thresholds": {
                    "min_stops": int(cfg["min_stops"]),
                    "dwell_ratio_min": float(cfg["dwell_ratio_min"]),
                    "sales_ratio_max": float(cfg["sales_ratio_max"]),
                    "min_baseline_units": float(cfg["min_baseline_units"]),
                },
                "explanation": (
                    f"{z.name} recorded {z_stops} stops ({z_stops / store_median_stops:.2f}x store median of {store_median_stops:.1f}) "
                    f"while linked primary SKUs averaged {z_u100:.2f} units per 100 stops "
                    f"({z_u100 / baseline_median_u100:.2f}x baseline median of {baseline_median_u100:.2f})."
                ),
                "comparison_disclaimer": PROMO_COMPARISON_DISCLAIMER,
            }
            s = PromotionSuggestion(
                store_id=store.id,
                zone_id=z.id,
                product_id=lowest_pid,
                rule_code="HIGH_DWELL_LOW_SALES",
                status="pending",
                title=f"Review price or test promo: {z.name}",
                recommendation_text=(
                    f"Shoppers stop frequently at {z.name} but buy relatively few linked units. "
                    f"Review pricing, signage, or trial a time-limited promotion."
                ),
                window_start_utc=window_start_14d,
                window_end_utc=window_end,
                sample_size_json=sample,
                evidence_json=evidence,
                comparison_disclaimer=PROMO_COMPARISON_DISCLAIMER,
                is_demo=store.is_demo,
            )
            db.add(s)
            created.append(s)

    # ── Rule 3: QUIET_HOURS_OFFER (requires >= 28 days) ──────────────────────
    if len(valid_days_60d) >= int(cfg["quiet_min_days"]) and open_60d:
        valid_open_60d = [m for m in open_60d if m.valid_camera_minutes > 0]
        overall_mean_visits = (
            sum(m.visits_inward for m in valid_open_60d) / len(valid_open_60d)
            if valid_open_60d
            else 0.0
        )
        buckets: dict[tuple[int, int], list[HourlyStoreMetric]] = defaultdict(list)
        for m in open_60d:
            ldt = m.bucket_start_utc.astimezone(tz)
            buckets[(ldt.weekday(), ldt.hour)].append(m)

        qualifying_by_day: dict[int, list[tuple[int, float, int, float]]] = defaultdict(list)
        for (wd, hr), rows in sorted(buckets.items()):
            valid_rows = [r for r in rows if r.valid_camera_minutes > 0]
            if len(valid_rows) < int(cfg["quiet_min_weekday_obs"]):
                continue
            v_min = sum(r.valid_camera_minutes for r in rows)
            u_min = sum(r.unknown_minutes for r in rows)
            b_uptime = (v_min / max(v_min + u_min, 1)) * 100.0
            if b_uptime < float(cfg["quiet_bucket_uptime_min"]):
                continue
            mean_v = sum(r.visits_inward for r in valid_rows) / len(valid_rows)
            if overall_mean_visits > 0 and mean_v <= float(cfg["quiet_visit_ratio_max"]) * overall_mean_visits:
                qualifying_by_day[wd].append((hr, mean_v, len(valid_rows), b_uptime))

        for wd, hour_items in sorted(qualifying_by_day.items()):
            # Merge consecutive hours into one clean window suggestion
            groups: list[list[tuple[int, float, int, float]]] = []
            for item in sorted(hour_items, key=lambda x: x[0]):
                if groups and item[0] == groups[-1][-1][0] + 1:
                    groups[-1].append(item)
                else:
                    groups.append([item])
            for grp in groups:
                start_hr = grp[0][0]
                end_hr = grp[-1][0] + 1
                avg_v = sum(x[1] for x in grp) / len(grp)
                min_obs = min(x[2] for x in grp)
                avg_up = sum(x[3] for x in grp) / len(grp)
                sample = {
                    "days_analyzed": len(valid_days_60d),
                    "matching_weekdays": min_obs,
                    "hours_in_window": [x[0] for x in grp],
                    "uptime_pct": round(avg_up, 1),
                }
                evidence = {
                    "rule_code": "QUIET_HOURS_OFFER",
                    "rule_version": RULE_VERSION,
                    "window_start_utc": window_start_60d.isoformat().replace("+00:00", "Z"),
                    "window_end_utc": window_end.isoformat().replace("+00:00", "Z"),
                    "store_timezone": store.timezone,
                    "sample_size": sample,
                    "observed_metrics": {
                        "window_mean_visits_per_hour": round(avg_v, 2),
                        "overall_open_mean_visits_per_hour": round(overall_mean_visits, 2),
                        "ratio_to_store_mean": round(avg_v / max(overall_mean_visits, 1e-6), 2),
                        "hours": [x[0] for x in grp],
                    },
                    "thresholds": {
                        "quiet_min_days": int(cfg["quiet_min_days"]),
                        "quiet_min_weekday_obs": int(cfg["quiet_min_weekday_obs"]),
                        "quiet_visit_ratio_max": float(cfg["quiet_visit_ratio_max"]),
                        "quiet_bucket_uptime_min": float(cfg["quiet_bucket_uptime_min"]),
                    },
                    "explanation": (
                        f"{_WEEKDAY_NAMES[wd]} {start_hr:02d}:00–{end_hr:02d}:00 averaged {avg_v:.1f} visitors/hr "
                        f"vs. {overall_mean_visits:.1f} visitors/hr overall across {min_obs}+ matching weekdays."
                    ),
                    "comparison_disclaimer": PROMO_COMPARISON_DISCLAIMER,
                }
                s = PromotionSuggestion(
                    store_id=store.id,
                    zone_id=None,
                    product_id=None,
                    rule_code="QUIET_HOURS_OFFER",
                    status="pending",
                    title=f"Quiet hours offer: {_WEEKDAY_NAMES[wd]} {start_hr:02d}:00–{end_hr:02d}:00",
                    recommendation_text=(
                        f"Test a time-limited offer during {_WEEKDAY_NAMES[wd]} {start_hr:02d}:00–{end_hr:02d}:00 "
                        f"({store.timezone}) to lift traffic during a recurring quiet window."
                    ),
                    window_start_utc=window_start_60d,
                    window_end_utc=window_end,
                    sample_size_json=sample,
                    evidence_json=evidence,
                    comparison_disclaimer=PROMO_COMPARISON_DISCLAIMER,
                    is_demo=store.is_demo,
                )
                db.add(s)
                created.append(s)

    db.commit()
    for s in created:
        db.refresh(s)

    return PromoGenerationResult(
        status="ok",
        reasons=[],
        created=created,
        expired_count=expired_count,
    )
