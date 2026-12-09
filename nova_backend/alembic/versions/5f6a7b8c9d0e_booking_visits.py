"""Multi-service visits: bookings.visit_id and visit_position (ADR-0023).

Revision ID: 5f6a7b8c9d0e
Revises: 4e5f6a7b8c9d
Create Date: 2026-12-09 12:00:00.000000

A visit is a group of ordinary bookings, so the overlap constraint, commission,
reviews and tickets keep working per leg. Same table: RLS and `nova_app`'s
grants are unchanged.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "5f6a7b8c9d0e"
down_revision: str | Sequence[str] | None = "4e5f6a7b8c9d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("bookings", sa.Column("visit_id", sa.UUID(), nullable=True))
    op.add_column("bookings", sa.Column("visit_position", sa.SmallInteger(), nullable=True))
    op.create_index("ix_bookings_tenant_visit", "bookings", ["tenant_id", "visit_id"])
    op.create_check_constraint(
        "visit_position_with_visit",
        "bookings",
        "(visit_id IS NULL) = (visit_position IS NULL)",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(op.f("ck_bookings_visit_position_with_visit"), "bookings", type_="check")
    op.drop_index("ix_bookings_tenant_visit", table_name="bookings")
    op.drop_column("bookings", "visit_position")
    op.drop_column("bookings", "visit_id")
