"""billing · PERSISTENCE layer — table shape.

Layer rule: sqlalchemy + `app.db` only. Must not import service or router.

Money is `NUMERIC(12, 2)` and rates are `NUMERIC(5, 2)`, per docs/11 section
10. Wider than the `NUMERIC(10, 2)` used for a single booking's price because
these columns hold a whole month of a chain's takings.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.mixins import TenantOwnedMixin, TimestampMixin, UUIDPKMixin
from app.db.types import EnumValue
from app.modules.billing.domain import (
    CheckoutStatus,
    CommissionClass,
    CommissionLineStatus,
    InvoiceStatus,
    PlanTier,
    SubscriptionStatus,
)

_MONEY = Numeric(12, 2)
_RATE = Numeric(5, 2)


class SubscriptionRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """What plan a business is on (docs/11 section 5)."""

    __tablename__ = "subscriptions"
    __table_args__ = (
        # "A subscription belongs to exactly one tenant" — and one business.
        # Unique rather than merely indexed: two subscriptions for one business
        # means two answers to "what rate does this booking accrue at".
        UniqueConstraint("business_id", name="uq_subscriptions_business"),
        Index("ix_subscriptions_tenant_status", "tenant_id", "status"),
        CheckConstraint("seats >= 1", name="seats_positive"),
        CheckConstraint("locations >= 1", name="locations_positive"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    tier: Mapped[PlanTier] = mapped_column(EnumValue(PlanTier, length=32), nullable=False)
    status: Mapped[SubscriptionStatus] = mapped_column(
        EnumValue(SubscriptionStatus, length=32),
        nullable=False,
        default=SubscriptionStatus.TRIALING,
    )

    current_period_start: Mapped[date] = mapped_column(Date, nullable=False)
    current_period_end: Mapped[date] = mapped_column(Date, nullable=False)

    seats: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    locations: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    annual: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    trial_ends_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    #: A negotiated Chain rate. Null means the published price list applies.
    negotiated_monthly_price: Mapped[Decimal | None] = mapped_column(_MONEY, nullable=True)

    #: docs/11 section 7 step 6 (day 21 of dunning), or a business locked
    #: after its trial ran out unpaid.
    marketplace_listing_hidden: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: AI messages used during the trial (`TRIAL_AI_MESSAGES` allowed).
    trial_ai_messages_used: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )


class CustomerBusinessFirstBookingRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """The row that makes "new exactly once" true.

    docs/11 section 10 asks for this by name: "Unique index on (business_id,
    customer_id) ... this is what makes 'new exactly once' enforceable at the
    database level, not just in code."

    That wording is the whole design. A `SELECT ... IF NOT EXISTS INSERT` loses
    the race docs/11 section 11 explicitly tests for — "two concurrent first
    bookings for the same customer produce exactly one billable line". The
    accrual path therefore *attempts the insert* and treats the
    `UniqueViolation` as the answer, rather than asking first.
    """

    __tablename__ = "customer_business_first_bookings"
    __table_args__ = (
        UniqueConstraint("business_id", "customer_id", name="uq_first_booking_business_customer"),
        Index("ix_first_bookings_tenant_business", "tenant_id", "business_id"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    #: Which booking claimed the slot, kept so a disputed charge can be traced
    #: to the appointment that caused it.
    booking_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    first_completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CommissionLineRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """One booking's commission decision. Append-only (docs/11 section 10)."""

    __tablename__ = "commission_lines"
    __table_args__ = (
        # One accrual per booking. A redelivered `BookingCompleted` from the
        # at-least-once outbox must not bill the same appointment twice.
        # Partial, so the reversal row for that booking is still insertable.
        Index(
            "uq_commission_lines_booking",
            "booking_id",
            unique=True,
            postgresql_where=text("is_reversal = false"),
        ),
        Index("ix_commission_lines_tenant_invoice", "tenant_id", "invoice_id"),
        Index("ix_commission_lines_tenant_business_status", "tenant_id", "business_id", "status"),
        Index(
            "ix_commission_lines_netted_payout",
            "netted_payout_id",
            postgresql_where=text("netted_payout_id IS NOT NULL"),
        ),
        CheckConstraint("amount >= 0", name="amount_non_negative"),
        CheckConstraint("rate_pct >= 0", name="rate_non_negative"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    booking_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    #: The `BookingSource` in force at completion, copied rather than joined —
    #: this row must stay readable when the booking is long archived.
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    commission_class: Mapped[CommissionClass] = mapped_column(
        EnumValue(CommissionClass, length=32),
        nullable=False,
    )

    base_amount: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    rate_pct: Mapped[Decimal] = mapped_column(_RATE, nullable=False)
    amount: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="SAR")

    status: Mapped[CommissionLineStatus] = mapped_column(
        EnumValue(CommissionLineStatus, length=32),
        nullable=False,
        default=CommissionLineStatus.DRAFT,
    )

    reversed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_reversal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reverses_line_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("commission_lines.id"), nullable=True
    )
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("invoices.id"), nullable=True
    )
    accrued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: The payout this line was deducted from. A netted line is collected; the
    #: invoice lists it under "already settled" and never charges it again.
    netted_payout_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("payouts.id"), nullable=True
    )


class InvoiceRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """A closed month. Immutable once issued (docs/11 section 5)."""

    __tablename__ = "invoices"
    __table_args__ = (
        # docs/11 section 10: "Unique index on (business_id, period_start)".
        # This is also what makes issuance idempotent — a monthly close that
        # runs twice inserts once.
        UniqueConstraint("business_id", "period_start", name="uq_invoices_business_period"),
        Index("ix_invoices_tenant_status", "tenant_id", "status"),
        Index("ix_invoices_status_due", "status", "due_at"),
        CheckConstraint("period_end > period_start", name="period_end_after_start"),
        CheckConstraint("total_amount >= 0", name="total_non_negative"),
        CheckConstraint(
            "credit_brought_amount >= 0 AND credit_carried_amount >= 0",
            name="credits_non_negative",
        ),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)

    status: Mapped[InvoiceStatus] = mapped_column(
        EnumValue(InvoiceStatus, length=32),
        nullable=False,
        default=InvoiceStatus.DRAFT,
    )

    subscription_amount: Mapped[Decimal] = mapped_column(
        _MONEY, nullable=False, default=Decimal("0.00")
    )
    #: Can be negative: a month whose only activity was reversing last month's
    #: bookings owes less than nothing in commission. The other three columns
    #: cannot.
    commission_amount: Mapped[Decimal] = mapped_column(
        _MONEY, nullable=False, default=Decimal("0.00")
    )
    processing_amount: Mapped[Decimal] = mapped_column(
        _MONEY, nullable=False, default=Decimal("0.00")
    )
    vat_amount: Mapped[Decimal] = mapped_column(_MONEY, nullable=False, default=Decimal("0.00"))
    #: What is due: charges + VAT - already settled - credit brought forward.
    total_amount: Mapped[Decimal] = mapped_column(_MONEY, nullable=False, default=Decimal("0.00"))
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="SAR")

    #: Commission (net, may be negative) and processing fees already deducted
    #: from this month's payouts, listed with their VAT, then taken back off.
    settled_commission_amount: Mapped[Decimal] = mapped_column(
        _MONEY, nullable=False, default=Decimal("0.00"), server_default="0"
    )
    settled_processing_amount: Mapped[Decimal] = mapped_column(
        _MONEY, nullable=False, default=Decimal("0.00"), server_default="0"
    )
    already_settled_amount: Mapped[Decimal] = mapped_column(
        _MONEY, nullable=False, default=Decimal("0.00"), server_default="0"
    )
    credit_brought_amount: Mapped[Decimal] = mapped_column(
        _MONEY, nullable=False, default=Decimal("0.00"), server_default="0"
    )
    credit_carried_amount: Mapped[Decimal] = mapped_column(
        _MONEY, nullable=False, default=Decimal("0.00"), server_default="0"
    )

    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    dunning_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: The Moyasar payment collecting this invoice (docs/11 section 7 step 4).
    gateway_payment_id: Mapped[str | None] = mapped_column(String(255), nullable=True)


class SubscriptionCheckoutRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """One attempt to pay for a paid plan on Moyasar's hosted page.

    Not a row in `payments`: those are the salon's takings, paid out to it and
    counted as its revenue. This is what the salon pays Nuvyra.
    """

    __tablename__ = "subscription_checkouts"
    __table_args__ = (
        Index("ix_subscription_checkouts_tenant_business", "tenant_id", "business_id"),
        # The webhook finds a checkout by the Moyasar invoice it opened.
        Index(
            "uq_subscription_checkouts_gateway_invoice_id",
            "gateway_invoice_id",
            unique=True,
            postgresql_where=text("gateway_invoice_id IS NOT NULL"),
        ),
        CheckConstraint("covers_until > covers_from", name="covers_forward"),
        CheckConstraint("net_amount >= 0 AND vat_amount >= 0", name="amounts_non_negative"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    subscription_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("subscriptions.id", ondelete="CASCADE"), nullable=False
    )
    tier: Mapped[PlanTier] = mapped_column(EnumValue(PlanTier, length=32), nullable=False)
    annual: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    net_amount: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    vat_amount: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="SAR")
    covers_from: Mapped[date] = mapped_column(Date, nullable=False)
    covers_until: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[CheckoutStatus] = mapped_column(
        EnumValue(CheckoutStatus, length=32),
        nullable=False,
        default=CheckoutStatus.PENDING,
    )
    gateway_invoice_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    gateway_payment_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failure_code: Mapped[str | None] = mapped_column(String(255), nullable=True)


class PayoutRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """One day's settlement to a business (docs/11 section 8)."""

    __tablename__ = "payouts"
    __table_args__ = (
        # Daily payouts: one per business per day, which also makes the daily
        # job idempotent if it runs twice.
        UniqueConstraint("business_id", "payout_date", name="uq_payouts_business_date"),
        Index("ix_payouts_tenant_date", "tenant_id", "payout_date"),
        CheckConstraint("net_amount >= 0 AND carried_out >= 0", name="net_non_negative"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    payout_date: Mapped[date] = mapped_column(Date, nullable=False)

    collected_amount: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    processing_fee: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    commission_netted: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    net_amount: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="SAR")

    #: Refunds made on `payout_date`, deducted from it (a refund after payout).
    refunds_clawed_back: Mapped[Decimal] = mapped_column(
        _MONEY, nullable=False, default=Decimal("0.00"), server_default="0"
    )
    #: Reversals of commission an earlier payout netted, paid back.
    commission_credited: Mapped[Decimal] = mapped_column(
        _MONEY, nullable=False, default=Decimal("0.00"), server_default="0"
    )
    #: The previous payout's shortfall, deducted here; and this payout's own,
    #: for the next one. `net_amount` is never negative.
    carried_in: Mapped[Decimal] = mapped_column(
        _MONEY, nullable=False, default=Decimal("0.00"), server_default="0"
    )
    carried_out: Mapped[Decimal] = mapped_column(
        _MONEY, nullable=False, default=Decimal("0.00"), server_default="0"
    )
    refund_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(UUID(as_uuid=True)), nullable=False, default=list, server_default="{}"
    )

    #: "Every payout references its bookings and is exportable as CSV for the
    #: business's accountant" (docs/11 section 8). An array rather than a join
    #: table: it is written once, read whole, and never queried by element.
    booking_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(UUID(as_uuid=True)), nullable=False, default=list
    )

    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
