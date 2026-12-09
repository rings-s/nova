"""Commission is collected exactly once, and a refund after payout comes back.

docs/11 section 8 and the ADR-0009 amendment: a line netted from a payout is
listed on the monthly invoice as already settled, with its VAT, and never
charged again; a line the invoice charged is never netted; a refund made after
the money was paid out is deducted from the next payout, carrying any
shortfall forward.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select

from app.core.values import Money
from app.db.session import set_tenant_scope
from app.modules.billing.dependencies import build_billing_service
from app.modules.billing.domain import BillingPeriod, PlanTier, SubscriptionStatus
from app.modules.billing.models import CommissionLineRecord, SubscriptionRecord

AUGUST = BillingPeriod(period_start=date(2026, 8, 1), period_end=date(2026, 9, 1))
SEPTEMBER = BillingPeriod(period_start=date(2026, 9, 1), period_end=date(2026, 10, 1))
OCTOBER = BillingPeriod(period_start=date(2026, 10, 1), period_end=date(2026, 11, 1))


def sar(amount: str) -> Money:
    return Money(amount=Decimal(amount), currency="SAR")


def at(day: date, hour: int = 12) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=UTC)


async def _setup(db_session, tenant_factory, business_factory, *, status=SubscriptionStatus.ACTIVE):
    tenant = await tenant_factory()
    business = await business_factory(tenant)
    await set_tenant_scope(db_session, tenant.id)
    db_session.add(
        SubscriptionRecord(
            tenant_id=tenant.id,
            business_id=business.id,
            tier=PlanTier.SOLO,
            status=status,
            current_period_start=date(2026, 8, 1),
            current_period_end=date(2026, 12, 1),
            trial_ends_at=date(2027, 1, 1) if status is SubscriptionStatus.TRIALING else None,
        )
    )
    await db_session.flush()
    return tenant, business, build_billing_service(db_session, tenant.id)


async def _accrue(billing, business, *, on: date):
    """A first marketplace booking at 172.50 gross: 52.50 commission on Solo."""
    booking_id = uuid4()
    line = await billing.accrue_for_booking(
        booking_id=booking_id,
        business_id=business.id,
        customer_id=uuid4(),
        source="marketplace",
        price=sar("172.50"),
        now=at(on),
    )
    assert line is not None and line.amount.amount == Decimal("52.50")
    return booking_id, line


async def _line(db_session, line_id) -> CommissionLineRecord:
    return (
        await db_session.execute(
            select(CommissionLineRecord).where(CommissionLineRecord.id == line_id)
        )
    ).scalar_one()


async def test_a_netted_line_is_listed_as_settled_and_never_charged_again(
    db_session, tenant_factory, business_factory
):
    _, business, billing = await _setup(db_session, tenant_factory, business_factory)
    booking_id, line = await _accrue(billing, business, on=date(2026, 8, 10))

    payout = await billing.settle_payout(
        business_id=business.id,
        payout_date=date(2026, 8, 10),
        collected=sar("172.50"),
        booking_ids=[booking_id],
        now=at(date(2026, 8, 11), 4),
    )
    assert payout is not None
    assert payout.commission_netted.amount == Decimal("52.50")
    assert payout.processing_fee.amount == Decimal("4.31")
    assert payout.net_amount == Decimal("115.69")
    assert (await _line(db_session, line.id)).netted_payout_id == payout.id

    invoice = await billing.close_period(
        business_id=business.id, period=AUGUST, now=at(date(2026, 9, 1), 2)
    )

    assert invoice.commission_amount == Decimal("0.00")
    assert invoice.settled_commission_amount == Decimal("52.50")
    assert invoice.settled_processing_amount == Decimal("4.31")
    # VAT on all of Nuvyra's supply: 700 + 52.50 + 4.31 = 756.81.
    assert invoice.vat_amount == Decimal("113.52")
    assert invoice.already_settled_amount == Decimal("56.81")
    # 756.81 + 113.52 - 56.81: the subscription plus every charge's VAT.
    assert invoice.total_amount == Decimal("813.52")
    assert invoice.reconciles()
    # Listed on the invoice for the salon's records, not charged a second time.
    assert (await _line(db_session, line.id)).invoice_id == invoice.id


async def test_a_line_the_invoice_charged_is_never_netted(
    db_session, tenant_factory, business_factory
):
    _, business, billing = await _setup(db_session, tenant_factory, business_factory)
    booking_id, _ = await _accrue(billing, business, on=date(2026, 8, 30))

    invoice = await billing.close_period(
        business_id=business.id, period=AUGUST, now=at(date(2026, 9, 1), 2)
    )
    assert invoice.commission_amount == Decimal("52.50")

    # The prepayment is captured after the month closed.
    payout = await billing.settle_payout(
        business_id=business.id,
        payout_date=date(2026, 9, 2),
        collected=sar("172.50"),
        booking_ids=[booking_id],
    )
    assert payout is not None
    assert payout.commission_netted.amount == Decimal("0.00")


async def test_settling_a_day_twice_pays_once(db_session, tenant_factory, business_factory):
    _, business, billing = await _setup(db_session, tenant_factory, business_factory)
    kwargs = {
        "business_id": business.id,
        "payout_date": date(2026, 8, 5),
        "collected": sar("100.00"),
        "booking_ids": [],
    }
    assert await billing.settle_payout(**kwargs) is not None
    assert await billing.settle_payout(**kwargs) is None


async def test_a_refund_after_payout_is_clawed_back_and_the_shortfall_carried(
    db_session, tenant_factory, business_factory
):
    _, business, billing = await _setup(db_session, tenant_factory, business_factory)
    booking_id, _ = await _accrue(billing, business, on=date(2026, 8, 10))
    await billing.settle_payout(
        business_id=business.id,
        payout_date=date(2026, 8, 10),
        collected=sar("172.50"),
        booking_ids=[booking_id],
    )

    # Refunded in full two days later: the commission netted is paid back,
    # the 172.50 comes back off a day with no takings of its own.
    reversal = await billing.reverse_for_booking(booking_id=booking_id, now=at(date(2026, 8, 12)))
    assert reversal is not None
    refund_day = await billing.settle_payout(
        business_id=business.id,
        payout_date=date(2026, 8, 12),
        collected=sar("0.00"),
        booking_ids=[],
        refunded=sar("172.50"),
        refund_ids=[uuid4()],
    )
    assert refund_day is not None
    assert refund_day.commission_credited.amount == Decimal("52.50")
    assert refund_day.net_amount == Decimal("0.00")
    assert refund_day.carried_out == Decimal("120.00")
    assert (await _line(db_session, reversal.id)).netted_payout_id == refund_day.id

    next_day = await billing.settle_payout(
        business_id=business.id,
        payout_date=date(2026, 8, 13),
        collected=sar("500.00"),
        booking_ids=[],
    )
    assert next_day is not None
    assert next_day.carried_in.amount == Decimal("120.00")
    # 500 - 12.50 processing - 120 carried in.
    assert next_day.net_amount == Decimal("367.50")
    assert next_day.carried_out == Decimal("0.00")

    invoice = await billing.close_period(
        business_id=business.id, period=AUGUST, now=at(date(2026, 9, 1), 2)
    )
    # The netted commission and its reversal cancel out among the settled charges.
    assert invoice.settled_commission_amount == Decimal("0.00")
    assert invoice.commission_amount == Decimal("0.00")
    assert invoice.reconciles()


async def test_a_capture_refunded_the_same_day_pays_nothing_but_keeps_the_fee(
    db_session, tenant_factory, business_factory
):
    _, business, billing = await _setup(db_session, tenant_factory, business_factory)
    payout = await billing.settle_payout(
        business_id=business.id,
        payout_date=date(2026, 8, 20),
        collected=sar("100.00"),
        booking_ids=[uuid4()],
        refunded=sar("100.00"),
        refund_ids=[uuid4()],
    )
    assert payout is not None
    assert payout.net_amount == Decimal("0.00")
    assert payout.carried_out == Decimal("2.50")


async def test_a_month_that_owes_less_than_nothing_carries_a_credit(
    db_session, tenant_factory, business_factory
):
    """A trial pays no subscription, so a month of reversals goes below zero."""
    _, business, billing = await _setup(
        db_session, tenant_factory, business_factory, status=SubscriptionStatus.TRIALING
    )
    booking_id, _ = await _accrue(billing, business, on=date(2026, 8, 20))
    august = await billing.close_period(
        business_id=business.id, period=AUGUST, now=at(date(2026, 9, 1), 2)
    )
    assert august.total_amount == Decimal("60.38")

    await billing.reverse_for_booking(booking_id=booking_id, now=at(date(2026, 9, 3)))
    september = await billing.close_period(
        business_id=business.id, period=SEPTEMBER, now=at(date(2026, 10, 1), 2)
    )
    assert september.commission_amount == Decimal("-52.50")
    assert september.total_amount == Decimal("0.00")
    assert september.credit_carried_amount == Decimal("60.38")
    assert september.reconciles()

    await _accrue(billing, business, on=date(2026, 10, 5))
    october = await billing.close_period(
        business_id=business.id, period=OCTOBER, now=at(date(2026, 11, 1), 2)
    )
    assert october.credit_brought_amount == Decimal("60.38")
    assert october.credit_applied_amount == Decimal("60.38")
    assert october.total_amount == Decimal("0.00")
    assert october.credit_carried_amount == Decimal("0.00")
    assert october.reconciles()

    assert (await billing.close_period(business_id=business.id, period=OCTOBER)).id == october.id
