"""Billing: commission is collected once, refunds after payout are clawed back.

Revision ID: c8d9e0f1a2b3
Revises: b7c8d9e0f1a2
Create Date: 2026-12-02 12:00:00.000000

Three fixes to docs/11 section 8, recorded in the ADR-0009 amendment:

- `commission_lines.netted_payout_id` marks a line a payout deducted, so the
  monthly close stops invoicing it a second time.
- `payouts` gains the day's refunds (`refunds_clawed_back`, `refund_ids`),
  reversals of commission netted earlier (`commission_credited`) and the
  shortfall carried between payouts (`carried_in`, `carried_out`). Captures are
  now paid out gross and refunds deducted on the day they are made.
- `invoices` lists what payouts already took, with its VAT
  (`settled_commission_amount`, `settled_processing_amount`,
  `already_settled_amount`), and carries a negative month forward as credit
  instead of failing `ck_invoices_total_non_negative`.

New columns only, on tables that already have forced RLS. The payouts check is
added NOT VALID: rows written before this revision could net below zero.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c8d9e0f1a2b3"
down_revision: str | Sequence[str] | None = "b7c8d9e0f1a2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_MONEY = sa.Numeric(12, 2)


def _money(name: str) -> sa.Column:
    return sa.Column(name, _MONEY, server_default="0", nullable=False)


def upgrade() -> None:
    op.add_column(
        "commission_lines",
        sa.Column("netted_payout_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_commission_lines_netted_payout_id_payouts",
        "commission_lines",
        "payouts",
        ["netted_payout_id"],
        ["id"],
    )
    op.create_index(
        "ix_commission_lines_netted_payout",
        "commission_lines",
        ["netted_payout_id"],
        postgresql_where=sa.text("netted_payout_id IS NOT NULL"),
    )

    for name in ("refunds_clawed_back", "commission_credited", "carried_in", "carried_out"):
        op.add_column("payouts", _money(name))
    op.add_column(
        "payouts",
        sa.Column(
            "refund_ids",
            postgresql.ARRAY(postgresql.UUID(as_uuid=True)),
            server_default="{}",
            nullable=False,
        ),
    )
    op.execute(
        "ALTER TABLE payouts ADD CONSTRAINT ck_payouts_net_non_negative "
        "CHECK (net_amount >= 0 AND carried_out >= 0) NOT VALID"
    )

    for name in (
        "settled_commission_amount",
        "settled_processing_amount",
        "already_settled_amount",
        "credit_brought_amount",
        "credit_carried_amount",
    ):
        op.add_column("invoices", _money(name))
    op.create_check_constraint(
        "ck_invoices_credits_non_negative",
        "invoices",
        "credit_brought_amount >= 0 AND credit_carried_amount >= 0",
    )


def downgrade() -> None:
    op.drop_constraint("ck_invoices_credits_non_negative", "invoices", type_="check")
    for name in (
        "credit_carried_amount",
        "credit_brought_amount",
        "already_settled_amount",
        "settled_processing_amount",
        "settled_commission_amount",
    ):
        op.drop_column("invoices", name)

    op.drop_constraint("ck_payouts_net_non_negative", "payouts", type_="check")
    for name in (
        "refund_ids",
        "carried_out",
        "carried_in",
        "commission_credited",
        "refunds_clawed_back",
    ):
        op.drop_column("payouts", name)

    op.drop_index("ix_commission_lines_netted_payout", table_name="commission_lines")
    op.drop_constraint(
        "fk_commission_lines_netted_payout_id_payouts", "commission_lines", type_="foreignkey"
    )
    op.drop_column("commission_lines", "netted_payout_id")
