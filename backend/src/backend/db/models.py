from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utc_now() -> datetime:
    return datetime.now(tz=timezone.utc)


class Base(DeclarativeBase):
    pass


class Store(Base):
    __tablename__ = "store"
    __table_args__ = (CheckConstraint("event_retention_days >= 1", name="ck_store_retention_days"), CheckConstraint("dwell_stop_sec > 0", name="ck_store_dwell_stop"), CheckConstraint("dwell_engaged_sec >= dwell_stop_sec", name="ck_store_dwell_engaged"))

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    timezone: Mapped[str] = mapped_column(Text, nullable=False)
    event_retention_days: Mapped[int] = mapped_column(Integer, nullable=False, default=30, server_default="30")
    dwell_stop_sec: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False, default=Decimal("3.00"), server_default="3.00")
    dwell_engaged_sec: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False, default=Decimal("15.00"), server_default="15.00")
    open_hours_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    promo_config_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    save_blurred_alert_snapshots: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, server_default=text("now()"))


class User(Base):
    __tablename__ = "user"
    __table_args__ = (
        CheckConstraint("role IN ('owner', 'staff')", name="ck_user_role"),
        Index("ix_user_store_role", "store_id", "role"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    store_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("store.id", ondelete="CASCADE"), nullable=False)
    email: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, server_default=text("now()"))
    last_login_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class UserSession(Base):
    __tablename__ = "user_session"
    __table_args__ = (Index("ix_user_session_user_id", "user_id"),)

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, server_default=text("now()"))
    expires_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SecurityAuditLog(Base):
    __tablename__ = "security_audit_log"
    __table_args__ = (
        Index("ix_security_audit_store_time", "store_id", "created_at_utc"),
        Index("ix_security_audit_event_type", "event_type", "created_at_utc"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    store_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("store.id", ondelete="CASCADE"), nullable=True)
    actor_user_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("user.id", ondelete="SET NULL"), nullable=True)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    ip_address: Mapped[str | None] = mapped_column(Text, nullable=True)
    target_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    target_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, server_default=text("now()"))


class Camera(Base):
    __tablename__ = "camera"
    __table_args__ = (
        CheckConstraint("source_type IN ('file', 'rtsp')", name="ck_camera_source_type"),
        CheckConstraint("status IN ('online', 'degraded', 'offline', 'unknown')", name="ck_camera_status"),
        CheckConstraint("target_person_fps BETWEEN 1.0 AND 30.0", name="ck_camera_fps"),
        CheckConstraint("shelf_check_interval_sec BETWEEN 10 AND 300", name="ck_camera_shelf_interval"),
        Index("ix_camera_store_status", "store_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    store_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("store.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    source_type: Mapped[str] = mapped_column(Text, nullable=False)
    source_ref: Mapped[str] = mapped_column(Text, nullable=False)
    credentials_env_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    target_person_fps: Mapped[Decimal] = mapped_column(Numeric(4, 2), nullable=False, default=Decimal("6.00"), server_default="6.00")
    shelf_check_interval_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=45, server_default="45")
    status: Mapped[str] = mapped_column(Text, nullable=False, default="unknown", server_default="'unknown'")
    last_heartbeat_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, server_default=text("now()"))


class Zone(Base):
    __tablename__ = "zone"
    __table_args__ = (
        CheckConstraint("zone_type IN ('entrance_line', 'aisle', 'shelf')", name="ck_zone_type"),
        CheckConstraint(
            "(zone_type = 'entrance_line' AND inward_vector IS NOT NULL) OR "
            "(zone_type <> 'entrance_line' AND inward_vector IS NULL)",
            name="ck_zone_inward_vector_by_type",
        ),
        Index(
            "ix_zone_active_lookup",
            "store_id",
            "camera_id",
            "zone_type",
            postgresql_where=text("is_active = true"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    store_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("store.id", ondelete="CASCADE"), nullable=False)
    camera_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("camera.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    zone_type: Mapped[str] = mapped_column(Text, nullable=False)
    polygon_norm: Mapped[list[list[float]]] = mapped_column(JSONB, nullable=False)
    inward_vector: Mapped[list[float] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, server_default=text("now()"))
    updated_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, server_default=text("now()"))


class Product(Base):
    __tablename__ = "product"
    __table_args__ = (
        UniqueConstraint("store_id", "sku", name="uq_product_store_sku"),
        Index("ix_product_store_category", "store_id", "category"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    store_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("store.id", ondelete="CASCADE"), nullable=False)
    sku: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")


class ZoneProduct(Base):
    __tablename__ = "zone_product"
    __table_args__ = (Index("ix_zone_product_product_id", "product_id"),)

    zone_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("zone.id", ondelete="CASCADE"), primary_key=True)
    product_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("product.id", ondelete="CASCADE"), primary_key=True)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, server_default=text("now()"))


class ShelfReference(Base):
    __tablename__ = "shelf_reference"
    __table_args__ = (
        CheckConstraint("reference_type IN ('full', 'empty')", name="ck_shelf_ref_type"),
        Index(
            "uq_active_shelf_reference",
            "zone_id",
            "reference_type",
            unique=True,
            postgresql_where=text("is_active = true"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    zone_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("zone.id", ondelete="CASCADE"), nullable=False)
    reference_type: Mapped[str] = mapped_column(Text, nullable=False)
    image_path: Mapped[str] = mapped_column(Text, nullable=False)
    checksum_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    captured_by_user_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("user.id", ondelete="SET NULL"), nullable=True)
    captured_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, server_default=text("now()"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")


class ShelfHysteresisState(Base):
    __tablename__ = "shelf_hysteresis_state"

    zone_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("zone.id", ondelete="CASCADE"),
        primary_key=True,
    )
    pending_alert_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    open_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    close_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    occlusion_started_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cooldown_until_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cooldown_alert_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, server_default=text("now()"))


class VisitEvent(Base):
    __tablename__ = "visit_event"
    __table_args__ = (
        CheckConstraint("direction IN ('inward', 'outward')", name="ck_visit_direction"),
        CheckConstraint("source_clock_type IN ('video_pts', 'capture_wall')", name="ck_visit_clock_type"),
        Index("ix_visit_store_time", "store_id", "occurred_at_utc"),
        Index("ix_visit_camera_time", "camera_id", "occurred_at_utc"),
        Index("ix_visit_zone_time", "zone_id", "occurred_at_utc"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    event_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True)
    store_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("store.id", ondelete="CASCADE"), nullable=False)
    camera_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("camera.id", ondelete="CASCADE"), nullable=False)
    zone_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("zone.id", ondelete="CASCADE"), nullable=False)
    direction: Mapped[str] = mapped_column(Text, nullable=False)
    track_session_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    occurred_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source_clock_type: Mapped[str] = mapped_column(Text, nullable=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    received_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, server_default=text("now()"))


class DwellEvent(Base):
    __tablename__ = "dwell_event"
    __table_args__ = (
        CheckConstraint("exited_at_utc >= entered_at_utc", name="ck_dwell_time_order"),
        CheckConstraint("duration_sec >= 0", name="ck_dwell_duration"),
        CheckConstraint("stitched_segments >= 1", name="ck_dwell_segments"),
        Index("ix_dwell_store_time", "store_id", "entered_at_utc"),
        Index("ix_dwell_camera_time", "camera_id", "entered_at_utc"),
        Index("ix_dwell_zone_time", "zone_id", "entered_at_utc"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    event_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True)
    store_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("store.id", ondelete="CASCADE"), nullable=False)
    camera_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("camera.id", ondelete="CASCADE"), nullable=False)
    zone_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("zone.id", ondelete="CASCADE"), nullable=False)
    track_session_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False)
    entered_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    exited_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    duration_sec: Mapped[Decimal] = mapped_column(Numeric(8, 2), nullable=False)
    is_stop: Mapped[bool] = mapped_column(Boolean, nullable=False)
    is_engaged: Mapped[bool] = mapped_column(Boolean, nullable=False)
    stitched_segments: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    received_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, server_default=text("now()"))


class ShelfObservation(Base):
    __tablename__ = "shelf_observation"
    __table_args__ = (
        CheckConstraint("state IN ('full', 'low', 'empty', 'unknown')", name="ck_shelf_obs_state"),
        CheckConstraint("confidence_score IS NULL OR (confidence_score >= 0 AND confidence_score <= 1)", name="ck_shelf_obs_conf"),
        CheckConstraint(
            "unknown_reason IS NULL OR unknown_reason IN "
            "('occluded_by_person', 'camera_offline', 'camera_moved', 'poor_image', 'missing_reference')",
            name="ck_shelf_obs_unknown_reason",
        ),
        CheckConstraint(
            "(state = 'unknown' AND unknown_reason IS NOT NULL) OR (state <> 'unknown' AND unknown_reason IS NULL)",
            name="ck_shelf_obs_unknown_pair",
        ),
        Index("ix_shelf_obs_store_time", "store_id", "observed_at_utc"),
        Index("ix_shelf_obs_zone_time_desc", "zone_id", text("observed_at_utc DESC")),
        Index("ix_shelf_obs_camera_time", "camera_id", "observed_at_utc"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    event_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), nullable=False, unique=True)
    store_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("store.id", ondelete="CASCADE"), nullable=False)
    camera_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("camera.id", ondelete="CASCADE"), nullable=False)
    zone_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("zone.id", ondelete="CASCADE"), nullable=False)
    observed_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    confidence_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    unknown_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    method_version: Mapped[str] = mapped_column(Text, nullable=False)
    blurred_snapshot_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    received_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, server_default=text("now()"))


class Alert(Base):
    __tablename__ = "alert"
    __table_args__ = (
        CheckConstraint("alert_type IN ('shelf_low', 'shelf_empty', 'camera_offline', 'camera_degraded')", name="ck_alert_type"),
        CheckConstraint("severity IN ('low', 'empty', 'warning')", name="ck_alert_severity"),
        CheckConstraint("status IN ('open', 'acknowledged', 'resolved', 'auto_resolved', 'false_alarm')", name="ck_alert_status"),
        Index(
            "uq_one_open_shelf_alert",
            "zone_id",
            unique=True,
            postgresql_where=text("status IN ('open', 'acknowledged') AND alert_type IN ('shelf_low', 'shelf_empty')"),
        ),
        Index(
            "uq_one_open_camera_alert",
            "camera_id",
            "alert_type",
            unique=True,
            postgresql_where=text("status IN ('open', 'acknowledged') AND alert_type IN ('camera_offline', 'camera_degraded')"),
        ),
        Index("ix_alert_store_status_opened", "store_id", "status", text("opened_at_utc DESC")),
        Index("ix_alert_zone_opened", "zone_id", text("opened_at_utc DESC")),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    store_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("store.id", ondelete="CASCADE"), nullable=False)
    camera_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("camera.id", ondelete="CASCADE"), nullable=False)
    zone_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("zone.id", ondelete="CASCADE"), nullable=True)
    alert_type: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="open", server_default="'open'")
    opened_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, server_default=text("now()"))
    last_confirmed_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, server_default=text("now()"))
    acknowledged_by_user_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("user.id", ondelete="SET NULL"), nullable=True)
    acknowledged_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by_user_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("user.id", ondelete="SET NULL"), nullable=True)
    resolved_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    trigger_observation_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("shelf_observation.id", ondelete="SET NULL"), nullable=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")


class SalesImportBatch(Base):
    __tablename__ = "sales_import_batch"
    __table_args__ = (
        CheckConstraint("status IN ('completed', 'failed')", name="ck_sales_batch_status"),
        UniqueConstraint("store_id", "file_sha256", name="uq_sales_batch_store_sha"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    store_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("store.id", ondelete="CASCADE"), nullable=False)
    uploaded_by_user_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("user.id", ondelete="SET NULL"), nullable=True)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    file_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    imported_count: Mapped[int] = mapped_column(Integer, nullable=False)
    error_count: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    imported_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, server_default=text("now()"))


class SalesTransaction(Base):
    __tablename__ = "sales_transaction"
    __table_args__ = (
        UniqueConstraint("store_id", "external_transaction_id", name="uq_sales_tx_store_ext"),
        Index("ix_sales_tx_store_time", "store_id", "occurred_at_utc"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    store_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("store.id", ondelete="CASCADE"), nullable=False)
    external_transaction_id: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    import_batch_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("sales_import_batch.id", ondelete="RESTRICT"), nullable=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")


class SalesLine(Base):
    __tablename__ = "sales_line"
    __table_args__ = (
        CheckConstraint("unit_price >= 0", name="ck_sales_line_price"),
        CheckConstraint("discount >= 0", name="ck_sales_line_discount"),
        UniqueConstraint("store_id", "line_dedup_hash", name="uq_sales_line_dedup"),
        Index("ix_sales_line_store_time", "store_id", "occurred_at_utc"),
        Index("ix_sales_line_store_product_time", "store_id", "product_id", "occurred_at_utc"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    store_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("store.id", ondelete="CASCADE"), nullable=False)
    transaction_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("sales_transaction.id", ondelete="CASCADE"), nullable=False)
    product_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("product.id", ondelete="SET NULL"), nullable=True)
    sku: Mapped[str] = mapped_column(Text, nullable=False)
    product_name: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(Text, nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(10, 3), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    discount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default="0.00")
    net_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    line_dedup_hash: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")


class PromotionSuggestion(Base):
    __tablename__ = "promotion_suggestion"
    __table_args__ = (
        CheckConstraint(
            "rule_code IN ('HIGH_DWELL_LOW_SALES', 'QUIET_HOURS_OFFER', 'FREQUENT_STOCKOUT_NO_PROMO')",
            name="ck_promo_rule_code",
        ),
        CheckConstraint("status IN ('pending', 'approved', 'rejected', 'expired')", name="ck_promo_status"),
        Index("ix_promo_store_status_created", "store_id", "status", text("created_at_utc DESC")),
        Index("ix_promo_store_rule_window", "store_id", "rule_code", text("window_end_utc DESC")),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    store_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("store.id", ondelete="CASCADE"), nullable=False)
    zone_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("zone.id", ondelete="SET NULL"), nullable=True)
    product_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("product.id", ondelete="SET NULL"), nullable=True)
    rule_code: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending", server_default="'pending'")
    title: Mapped[str] = mapped_column(Text, nullable=False)
    recommendation_text: Mapped[str] = mapped_column(Text, nullable=False)
    window_start_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_end_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sample_size_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    evidence_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    comparison_disclaimer: Mapped[str] = mapped_column(Text, nullable=False)
    decided_by_user_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("user.id", ondelete="SET NULL"), nullable=True)
    decided_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, server_default=text("now()"))
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")


class HourlyStoreMetric(Base):
    __tablename__ = "hourly_store_metric"
    __table_args__ = (UniqueConstraint("store_id", "bucket_start_utc", name="uq_hourly_store_bucket"),)

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    store_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("store.id", ondelete="CASCADE"), nullable=False)
    bucket_start_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    visits_inward: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    visits_outward: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    sales_units: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False, default=Decimal("0.000"), server_default="0.000")
    sales_net_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=Decimal("0.00"), server_default="0.00")
    transaction_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    valid_camera_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    unknown_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    updated_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, server_default=text("now()"))


class HourlyZoneMetric(Base):
    __tablename__ = "hourly_zone_metric"
    __table_args__ = (UniqueConstraint("store_id", "zone_id", "bucket_start_utc", name="uq_hourly_zone_bucket"),)

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    store_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("store.id", ondelete="CASCADE"), nullable=False)
    zone_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), ForeignKey("zone.id", ondelete="CASCADE"), nullable=False)
    bucket_start_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    stops_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    engaged_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    total_dwell_sec: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default="0.00")
    shelf_checks_full: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    shelf_checks_low: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    shelf_checks_empty: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    shelf_checks_unknown: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    valid_camera_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    unknown_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    updated_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, server_default=text("now()"))
