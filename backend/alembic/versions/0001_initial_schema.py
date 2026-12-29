"""Initial ShelfSense schema (13 core + 4 supporting/aggregate + user_session).

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-29
"""
from __future__ import annotations

from alembic import op

from backend.db.models import Base

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)


def downgrade() -> None:
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind)
