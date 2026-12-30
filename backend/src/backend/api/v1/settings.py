from __future__ import annotations

from pathlib import Path
import re
from decimal import Decimal
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from backend.auth.dependencies import get_current_user, require_role
from backend.db.models import Store, User
from backend.db.session import get_db
from backend.services.audit import list_audit_logs, record_audit_event

router = APIRouter(prefix="/settings", tags=["settings"])

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

SHOPPER_NOTICE_BANNER = "TEMPLATE — LEGAL REVIEW REQUIRED BEFORE STORE USE"
_FALLBACK_NOTICE_MD = (
    f"# {SHOPPER_NOTICE_BANNER}\n\n"
    "## NOTICE: VIDEO ANALYTICS IN OPERATION\n\n"
    "This store uses cameras for operational analytics: counting anonymous foot traffic "
    "entering the store, measuring general aisle dwell times, and checking whether shelves "
    "need restocking.\n\n"
    "- Video is processed locally in this store and is NOT saved as recordings.\n"
    "- No facial recognition, identity tracking, or demographic analysis is used.\n"
    "- Only anonymous counts and time totals are retained. Any calibration image automatically blurs people.\n\n"
    "Data Controller: [STORE LEGAL ENTITY NAME]\n"
    "Contact / Privacy Inquiries: [EMAIL OR PHONE]\n"
)


class ShopperNoticeOut(BaseModel):
    title: str
    banner: str
    legal_review_required: bool
    notice_markdown: str


class SettingsOut(BaseModel):
    id: UUID
    name: str
    timezone: str
    event_retention_days: int
    dwell_stop_sec: Decimal
    dwell_engaged_sec: Decimal
    save_blurred_alert_snapshots: bool
    open_hours_json: dict[str, Any]
    promo_config_json: dict[str, Any]
    is_demo: bool


class SettingsUpdateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=120)
    timezone: str | None = Field(default=None, max_length=64)
    event_retention_days: int | None = Field(default=None, ge=1, le=365)
    dwell_stop_sec: Decimal | None = Field(default=None, gt=Decimal("0"))
    dwell_engaged_sec: Decimal | None = Field(default=None, gt=Decimal("0"))
    save_blurred_alert_snapshots: bool | None = None
    open_hours_json: dict[str, Any] | None = None
    promo_config_json: dict[str, Any] | None = None

    @field_validator("timezone")
    @classmethod
    def check_timezone(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        try:
            ZoneInfo(cleaned)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Invalid IANA timezone: {cleaned}") from exc
        return cleaned

    @field_validator("open_hours_json")
    @classmethod
    def check_open_hours(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        if v is None:
            return None
        closed = v.get("closed_dates")
        if closed is not None:
            if not isinstance(closed, list):
                raise ValueError("open_hours_json.closed_dates must be a list of YYYY-MM-DD strings")
            for item in closed:
                if not isinstance(item, str) or not _DATE_RE.match(item):
                    raise ValueError(f"Invalid closed_dates entry '{item}'; expected YYYY-MM-DD")
        return v


def _to_out(store: Store) -> SettingsOut:
    return SettingsOut(
        id=store.id,
        name=store.name,
        timezone=store.timezone,
        event_retention_days=store.event_retention_days,
        dwell_stop_sec=store.dwell_stop_sec,
        dwell_engaged_sec=store.dwell_engaged_sec,
        save_blurred_alert_snapshots=store.save_blurred_alert_snapshots,
        open_hours_json=store.open_hours_json,
        promo_config_json=store.promo_config_json,
        is_demo=store.is_demo,
    )


@router.get("", response_model=SettingsOut)
def get_settings_endpoint(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SettingsOut:
    store = db.get(Store, user.store_id)
    if store is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Store not found")
    return _to_out(store)


@router.patch("", response_model=SettingsOut)
def update_settings_endpoint(
    payload: SettingsUpdateIn,
    user: User = Depends(require_role("owner")),
    db: Session = Depends(get_db),
) -> SettingsOut:
    store = db.get(Store, user.store_id)
    if store is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Store not found")

    next_stop = payload.dwell_stop_sec if payload.dwell_stop_sec is not None else store.dwell_stop_sec
    next_engaged = (
        payload.dwell_engaged_sec if payload.dwell_engaged_sec is not None else store.dwell_engaged_sec
    )
    if next_engaged < next_stop:
        raise HTTPException(
            status_code=422,
            detail="dwell_engaged_sec must be greater than or equal to dwell_stop_sec",
        )

    changed = payload.model_dump(exclude_unset=True)
    for key, val in changed.items():
        if key == "name" and isinstance(val, str):
            val = val.strip()
        setattr(store, key, val)

    record_audit_event(
        db,
        event_type="settings.updated",
        store_id=user.store_id,
        actor_user_id=user.id,
        target_type="store",
        target_id=store.id,
        metadata={"fields": sorted(changed.keys())},
        commit=False,
    )
    db.commit()
    db.refresh(store)
    return _to_out(store)


@router.get("/audit-logs")
def get_audit_logs_endpoint(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    event_type: str | None = Query(default=None, max_length=64),
    user: User = Depends(require_role("owner")),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return list_audit_logs(
        db,
        store_id=user.store_id,
        limit=limit,
        offset=offset,
        event_type=event_type,
    )


@router.get("/shopper-notice", response_model=ShopperNoticeOut)
def get_shopper_notice_endpoint(
    _user: User = Depends(get_current_user),
) -> ShopperNoticeOut:
    # Look up canonical repo template if present (works both locally and in Docker).
    notice_md = _FALLBACK_NOTICE_MD
    for candidate in (
        Path("/app/deploy/shopper-notice-template.md"),
        Path(__file__).resolve().parents[5] / "deploy" / "shopper-notice-template.md",
    ):
        if candidate.is_file():
            notice_md = candidate.read_text(encoding="utf-8")
            break
    return ShopperNoticeOut(
        title="Template Shopper Privacy Notice",
        banner=SHOPPER_NOTICE_BANNER,
        legal_review_required=True,
        notice_markdown=notice_md,
    )
