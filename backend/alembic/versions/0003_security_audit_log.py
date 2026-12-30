"""Add security_audit_log table for structured owner-visible security events.

Revision ID: 0003_security_audit_log
Revises: 0002_shelf_hysteresis_state
Create Date: 2026-12-30
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003_security_audit_log"
down_revision = "0002_shelf_hysteresis_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table("security_audit_log"):
        return
    op.create_table(
        "security_audit_log",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "store_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("store.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "actor_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("ip_address", sa.Text(), nullable=True),
        sa.Column("target_type", sa.Text(), nullable=True),
        sa.Column("target_id", sa.Text(), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at_utc",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_security_audit_store_time", "security_audit_log", ["store_id", "created_at_utc"])
    op.create_index("ix_security_audit_event_type", "security_audit_log", ["event_type", "created_at_utc"])


def downgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table("security_audit_log"):
        op.drop_index("ix_security_audit_event_type", table_name="security_audit_log")
        op.drop_index("ix_security_audit_store_time", table_name="security_audit_log")
        op.drop_table("security_audit_log")
