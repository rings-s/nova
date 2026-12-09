"""The monthly subscription is still charged, whatever else the month held.

The payout and invoice changes of 2026-12-02 (ADR-0009 amendment) list fees
already taken from payouts, claw back refunds, and carry a negative month's
credit forward. None of that may stop the subscription being invoiced: each
test closes a month with one of them in it and checks the subscription line and
what is due. Needs Postgres.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from app.core.values import Money
from app.db.session import set_tenant_scope
from app.modules.accounting.dependencies import build_accounting_service, build_report_service
from app.modules.billing.dependencies import build_billing_service
from app.modules.billing.domain import (
    BillingPeriod,
    CheckoutStatus,
    PlanTier,
    SubscriptionStatus,
)
from app.modules.billing.models import SubscriptionCheckoutRecord, SubscriptionRecord
from app.worker.handlers import book_nuvyra_invoice

AUGUST = BillingPeriod(period_start=date(2026, 8, 1), period_end=date(2026, 9, 1))
SEPTEMBER = BillingPeriod(period_start=date(2026, 9, 1), period_end=date(2026, 10, 1))
D = Decimal


def sar(amount: str) -> Money:
    return Money(amount=Decimal(amount), currency="SAR")


def closing(period: BillingPeriod) -> datetime:
    return datetime(period.period_end.year, period.period_end.month, 1, 2, tzinfo=UTC)


async def _subscribed(
    db_session, tenant_factory, business_factory, *, tier=PlanTier.SOLO, locations=1
):
    tenant = await tenant_factory()
    business = await business_factory(tenant)
    await set_tenant_scope(db_session, tenant.id)
    record = SubscriptionRecord(
        tenant_id=tenant.id,
        business_id=business.id,
        tier=tier,
        status=SubscriptionStatus.ACTIVE,
        current_period_start=date(2026, 8, 1),
        current_period_end=date(2026, 12, 1),
        locations=locations,
    )
    db_session.add(record)
    await db_session.flush()
    return tenant, business, record, build_billing_service(db_session, tenant.id)


async def _close(billing, business, period=AUGUST):
    invoice = await billing.close_period(
        business_id=business.id, period=period, now=closing(period)
    )
    assert invoice.reconciles()
    return invoice


@pytest.mark.parametrize(
    ("tier", "locations", "monthly"),
    [
        (PlanTier.SOLO, 1, "700.00"),
        (PlanTier.STUDIO, 1, "900.00"),
        (PlanTier.CHAIN, 2, "3000.00"),
    ],
)
async def test_a_quiet_month_charges_the_plan_and_its_vat(
    db_session, tenant_factory, business_factory, tier, locations, monthly
):
    _, business, _, billing = await _subscribed(
        db_session, tenant_factory, business_factory, tier=tier, locations=locations
    )

    invoice = await _close(billing, business)

    assert invoice.subscription_amount == D(monthly)
    assert invoice.vat_amount == (D(monthly) * D("0.15")).quantize(D("0.01"))
    assert invoice.total_amount == (D(monthly) * D("1.15")).quantize(D("0.01"))


async def test_fees_taken_from_payouts_do_not_reduce_the_subscription(
    db_session, tenant_factory, business_factory
):
    _, business, _, billing = await _subscribed(db_session, tenant_factory, business_factory)
    await billing.settle_payout(
        business_id=business.id,
        payout_date=date(2026, 8, 10),
        collected=sar("1000.00"),
        booking_ids=[],
    )

    invoice = await _close(billing, business)

    # The 25.00 fee was taken at payout; only its VAT is still owed, on top of
    # the full subscription and the subscription's VAT.
    assert invoice.subscription_amount == D("700.00")
    assert invoice.settled_processing_amount == D("25.00")
    assert invoice.already_settled_amount == D("25.00")
    assert invoice.total_amount == D("700.00") + D("105.00") + D("3.75")


async def test_a_refund_clawed_back_from_payouts_does_not_touch_the_subscription(
    db_session, tenant_factory, business_factory
):
    _, business, _, billing = await _subscribed(db_session, tenant_factory, business_factory)
    await billing.settle_payout(
        business_id=business.id,
        payout_date=date(2026, 8, 12),
        collected=sar("0.00"),
        booking_ids=[],
        refunded=sar("300.00"),
        refund_ids=[uuid4()],
    )

    invoice = await _close(billing, business)

    # The 300.00 shortfall waits for the next payout; the invoice is the plan's.
    assert invoice.subscription_amount == D("700.00")
    assert invoice.total_amount == D("805.00")


async def test_a_credit_from_a_negative_month_is_used_once_then_the_plan_is_charged_in_full(
    db_session, tenant_factory, business_factory
):
    """A month of reversals leaves a credit; the next invoice spends it, the
    one after charges the subscription in full again."""
    _, business, record, billing = await _subscribed(db_session, tenant_factory, business_factory)
    # August on its trial week: no subscription, one accrual later reversed.
    record.status = SubscriptionStatus.TRIALING
    record.trial_ends_at = date(2026, 9, 1)
    await db_session.flush()
    booking_id = uuid4()
    await billing.accrue_for_booking(
        booking_id=booking_id,
        business_id=business.id,
        customer_id=uuid4(),
        source="marketplace",
        price=sar("172.50"),
        now=datetime(2026, 8, 5, 12, tzinfo=UTC),
    )
    await _close(billing, business, AUGUST)  # 60.38 for the commission
    await billing.reverse_for_booking(booking_id=booking_id, now=datetime(2026, 9, 2, tzinfo=UTC))
    record.status = SubscriptionStatus.ACTIVE
    await db_session.flush()

    september = await _close(billing, business, SEPTEMBER)
    # The plan less the reversed 52.50 of commission, with VAT on the net:
    # 647.50 + 97.13. The subscription line itself is the full 700.00.
    assert september.subscription_amount == D("700.00")
    assert september.commission_amount == D("-52.50")
    assert september.total_amount == D("744.63")

    october = await _close(
        billing,
        business,
        BillingPeriod(period_start=date(2026, 10, 1), period_end=date(2026, 11, 1)),
    )
    assert october.subscription_amount == D("700.00")
    assert october.credit_brought_amount == D("0.00")
    assert october.total_amount == D("805.00")


async def test_a_month_paid_up_front_is_not_charged_twice_but_the_next_one_is(
    db_session, tenant_factory, business_factory
):
    tenant, business, record, billing = await _subscribed(
        db_session, tenant_factory, business_factory
    )
    db_session.add(
        SubscriptionCheckoutRecord(
            tenant_id=tenant.id,
            business_id=business.id,
            subscription_id=record.id,
            tier=PlanTier.SOLO,
            annual=False,
            net_amount=D("700.00"),
            vat_amount=D("105.00"),
            covers_from=date(2026, 8, 1),
            covers_until=date(2026, 9, 1),
            status=CheckoutStatus.PAID,
            paid_at=datetime(2026, 8, 1, 9, tzinfo=UTC),
        )
    )
    await db_session.flush()

    august = await _close(billing, business, AUGUST)
    september = await _close(billing, business, SEPTEMBER)

    assert august.subscription_amount == D("0.00")
    assert september.subscription_amount == D("700.00")
    assert september.total_amount == D("805.00")


async def test_the_salons_books_record_the_subscription_as_an_expense(
    db_session, tenant_factory, business_factory
):
    tenant, business, _, billing = await _subscribed(db_session, tenant_factory, business_factory)
    books = build_accounting_service(db_session, tenant.id)
    await books.setup(
        business.id,
        fields={
            "books_start_date": date(2026, 1, 1),
            "vat_registered": True,
            "vat_number": "310122393500003",
            "vat_effective_from": date(2026, 1, 1),
        },
        actor_id=None,
    )

    invoice = await _close(billing, business)
    await book_nuvyra_invoice(db_session, tenant.id, {"invoice_id": str(invoice.id)})

    trial = await build_report_service(db_session, tenant.id).trial_balance(
        business.id, as_of=date(2026, 12, 31)
    )
    keys = {str(a.id): a.system_key for a in await books.list_accounts(business.id)}
    balances = {keys[r.account_id]: r.debit - r.credit for r in trial.rows}
    assert balances == {
        "nuvyra_subscription": D("700.00"),
        "input_vat": D("105.00"),
        "due_to_nuvyra": D("-805.00"),
    }
