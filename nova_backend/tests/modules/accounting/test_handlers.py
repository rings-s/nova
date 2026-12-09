"""Events another module raises, recorded in the salon's books. Needs Postgres.

Each handler is driven the way the outbox drives it, twice where redelivery
matters, and the books are read back through the trial balance.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from app.db.session import set_tenant_scope
from app.modules.accounting.dependencies import build_accounting_service, build_report_service
from app.modules.accounting.domain import SourceType
from app.modules.billing.dependencies import build_billing_service
from app.modules.billing.domain import BillingPeriod, PlanTier, SubscriptionStatus
from app.modules.billing.models import SubscriptionRecord
from app.modules.booking.domain import BookingSource, BookingStatus
from app.modules.booking.models import BookingRecord
from app.modules.payment.domain import PaymentStatus
from app.modules.payment.models import PaymentRecord, RefundRecord
from app.worker.handlers import (
    book_nuvyra_invoice,
    book_nuvyra_payout,
    book_online_payment,
    book_online_refund,
)

CAPTURED_AT = datetime(2026, 2, 10, 9, 0, tzinfo=UTC)


async def _salon(db_session, tenant_factory, business_factory, *, books=True, vat=True):
    tenant = await tenant_factory()
    business = await business_factory(tenant)
    await set_tenant_scope(db_session, tenant.id)
    if books:
        fields = {"books_start_date": date(2026, 1, 1)}
        if vat:
            fields |= {
                "vat_registered": True,
                "vat_number": "310122393500003",
                "vat_effective_from": date(2026, 1, 1),
            }
        await build_accounting_service(db_session, tenant.id).setup(
            business.id, fields=fields, actor_id=None
        )
    return tenant, business


async def _paid_booking(db_session, tenant, business, *, amount="115.00"):
    booking = BookingRecord(
        tenant_id=tenant.id,
        business_id=business.id,
        location_id=uuid4(),
        service_id=uuid4(),
        provider_id=uuid4(),
        customer_id=uuid4(),
        starts_at=CAPTURED_AT + timedelta(days=1),
        ends_at=CAPTURED_AT + timedelta(days=1, hours=1),
        price=Decimal("115.00"),
        currency="SAR",
        status=BookingStatus.CONFIRMED,
        source=BookingSource.RECEPTION,
    )
    db_session.add(booking)
    await db_session.flush()
    payment = PaymentRecord(
        tenant_id=tenant.id,
        booking_id=booking.id,
        amount=Decimal(amount),
        refunded_amount=Decimal("0.00"),
        currency="SAR",
        status=PaymentStatus.CAPTURED,
        captured_at=CAPTURED_AT,
    )
    db_session.add(payment)
    await db_session.flush()
    return booking, payment


async def _balances(db_session, tenant, business, as_of=date(2026, 12, 31)) -> dict[str, Decimal]:
    report = await build_report_service(db_session, tenant.id).trial_balance(
        business.id, as_of=as_of
    )
    assert report.balanced
    accounts = await build_accounting_service(db_session, tenant.id).list_accounts(business.id)
    keys = {str(a.id): a.system_key for a in accounts}
    return {keys[r.account_id]: r.debit - r.credit for r in report.rows}


async def test_an_online_deposit_is_booked_once_with_its_vat(
    db_session, tenant_factory, business_factory
):
    tenant, business = await _salon(db_session, tenant_factory, business_factory)
    _, payment = await _paid_booking(db_session, tenant, business)

    payload = {"payment_id": str(payment.id)}
    await book_online_payment(db_session, tenant.id, payload)
    await book_online_payment(db_session, tenant.id, payload)

    assert await _balances(db_session, tenant, business) == {
        "due_from_nuvyra": Decimal("115.00"),
        "customer_deposits": Decimal("-100.00"),
        "output_vat": Decimal("-15.00"),
    }


async def test_a_business_without_books_records_nothing(
    db_session, tenant_factory, business_factory
):
    tenant, business = await _salon(db_session, tenant_factory, business_factory, books=False)
    _, payment = await _paid_booking(db_session, tenant, business)

    await book_online_payment(db_session, tenant.id, {"payment_id": str(payment.id)})

    assert await build_accounting_service(db_session, tenant.id).find_settings(business.id) is None


async def test_a_refunded_deposit_nets_to_nothing(db_session, tenant_factory, business_factory):
    tenant, business = await _salon(db_session, tenant_factory, business_factory)
    _, payment = await _paid_booking(db_session, tenant, business)
    await book_online_payment(db_session, tenant.id, {"payment_id": str(payment.id)})

    refund = RefundRecord(
        tenant_id=tenant.id, payment_id=payment.id, amount=Decimal("115.00"), currency="SAR"
    )
    db_session.add(refund)
    await db_session.flush()
    payload = {
        "payment_id": str(payment.id),
        "refund_id": str(refund.id),
        "amount": "115.00",
        "refunded_at": (CAPTURED_AT + timedelta(hours=2)).isoformat(),
    }
    await book_online_refund(db_session, tenant.id, payload)
    await book_online_refund(db_session, tenant.id, payload)

    assert await _balances(db_session, tenant, business) == {}


async def test_payout_and_nuvyras_invoice_flow_into_the_books(
    db_session, tenant_factory, business_factory
):
    tenant, business = await _salon(db_session, tenant_factory, business_factory)
    db_session.add(
        SubscriptionRecord(
            tenant_id=tenant.id,
            business_id=business.id,
            tier=PlanTier.SOLO,
            status=SubscriptionStatus.ACTIVE,
            current_period_start=date(2026, 2, 1),
            current_period_end=date(2026, 3, 1),
        )
    )
    _, payment = await _paid_booking(db_session, tenant, business, amount="200.00")
    await book_online_payment(db_session, tenant.id, {"payment_id": str(payment.id)})

    billing = build_billing_service(db_session, tenant.id)
    payout = await billing.settle_payout(
        business_id=business.id,
        payout_date=date(2026, 2, 10),
        collected=payment_money("200.00"),
        booking_ids=[payment.booking_id],
    )
    assert payout is not None
    await book_nuvyra_payout(db_session, tenant.id, {"payout_id": str(payout.id)})
    await book_nuvyra_payout(db_session, tenant.id, {"payout_id": str(payout.id)})

    invoice = await billing.close_period(
        business_id=business.id,
        period=BillingPeriod(period_start=date(2026, 2, 1), period_end=date(2026, 3, 1)),
        now=datetime(2026, 3, 1, 2, tzinfo=UTC),
    )
    await book_nuvyra_invoice(db_session, tenant.id, {"invoice_id": str(invoice.id)})

    balances = await _balances(db_session, tenant, business)
    assert balances["bank"] == Decimal("195.00")
    assert balances["processing_fees"] == Decimal("5.00")
    assert "due_from_nuvyra" not in balances
    assert balances["nuvyra_subscription"] == Decimal("700.00")
    # VAT on the subscription and on the fee the payout took: 705 x 15%.
    assert balances["input_vat"] == Decimal("105.75")
    assert balances["due_to_nuvyra"] == -invoice.total_amount

    books = build_accounting_service(db_session, tenant.id)
    entries = await books.entries_for_source(business.id, SourceType.NUVYRA_PAYOUT, payout.id)
    assert len(entries) == 1


def payment_money(amount: str):
    from app.core.values import Money

    return Money(amount=Decimal(amount), currency="SAR")
