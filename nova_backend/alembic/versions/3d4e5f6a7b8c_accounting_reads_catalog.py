"""Accounting: stop copying what the catalog and the booking already hold.

Revision ID: 3d4e5f6a7b8c
Revises: 2c3d4e5f6a7b
Create Date: 2026-12-02 18:00:00.000000

- `accounting_settings.currency` and `.timezone` go: the books are in riyals,
  like every catalog price, and their day boundary is the branches' timezone
  (`locations.timezone`), so a branch outside Riyadh no longer posts on the
  wrong day.
- `accounting_settings.legal_name_*` become optional overrides. Setup copied
  `businesses.name_*` into them, which went stale on a rename; a copy equal to
  the business's name is cleared, and invoices fall back to that name.
- `tax_invoice_lines.booking_id` goes: an invoice is for at most one booking,
  already named by `tax_invoices.booking_id`.

Each issued invoice still snapshots its seller and lines, as ZATCA requires.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "3d4e5f6a7b8c"
down_revision: str | Sequence[str] | None = "2c3d4e5f6a7b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.alter_column("accounting_settings", "legal_name_en", nullable=True)
    op.alter_column("accounting_settings", "legal_name_ar", nullable=True)
    op.execute(
        """
        UPDATE accounting_settings AS s
           SET legal_name_en = NULLIF(s.legal_name_en, b.name_en),
               legal_name_ar = NULLIF(s.legal_name_ar, b.name_ar)
          FROM businesses AS b
         WHERE b.id = s.business_id
        """
    )
    op.drop_column("accounting_settings", "currency")
    op.drop_column("accounting_settings", "timezone")
    op.drop_column("tax_invoice_lines", "booking_id")


def downgrade() -> None:
    """Downgrade schema."""
    op.add_column("tax_invoice_lines", sa.Column("booking_id", sa.UUID(), nullable=True))
    op.execute(
        """
        UPDATE tax_invoice_lines AS l
           SET booking_id = i.booking_id
          FROM tax_invoices AS i
         WHERE i.id = l.invoice_id
        """
    )
    op.add_column(
        "accounting_settings",
        sa.Column("timezone", sa.String(length=64), nullable=False, server_default="Asia/Riyadh"),
    )
    op.add_column(
        "accounting_settings",
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="SAR"),
    )
    op.execute(
        """
        UPDATE accounting_settings AS s
           SET legal_name_en = coalesce(s.legal_name_en, b.name_en),
               legal_name_ar = coalesce(s.legal_name_ar, b.name_ar)
          FROM businesses AS b
         WHERE b.id = s.business_id
        """
    )
    op.alter_column("accounting_settings", "legal_name_en", nullable=False)
    op.alter_column("accounting_settings", "legal_name_ar", nullable=False)
