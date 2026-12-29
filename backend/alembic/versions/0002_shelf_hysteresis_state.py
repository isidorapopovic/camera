"""Add shelf_hysteresis_state table for atomic per-shelf alert hysteresis.

Revision ID: 0002_shelf_hysteresis_state
Revises: 0001_initial_schema
Create Date: 2026-12-29
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002_shelf_hysteresis_state"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table("shelf_hysteresis_state"):
        return
    op.create_table(
        "shelf_hysteresis_state",
        sa.Column("zone_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("zone.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("pending_alert_type", sa.Text(), nullable=True),
        sa.Column("open_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("close_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("occlusion_started_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cooldown_until_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cooldown_alert_type", sa.Text(), nullable=True),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )


def downgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table("shelf_hysteresis_state"):
        op.drop_table("shelf_hysteresis_state")
