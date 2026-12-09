"""accounting · APPLICATION layer — what the books record on their own.

Layer rule: as `service.py`. Called from the worker's event handlers, one
method per fact another module announces. Each method reads the authoritative
record through its owner's service (never the event's own amounts, which are
strings for transport), applies one rule from `posting.py`, and posts it under a
source key that makes a redelivered event a no-op.

A business without books is skipped, and so is anything dated before its books
start: what happened before then is in the opening balances.
"""

import logging
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid5

from app.modules.accounting.domain import ZERO, AccountingSettings, SourceType
from app.modules.accounting.posting import (
    Dims,
    Posting,
    months_covered,
    nuvyra_invoice,
    nuvyra_invoice_paid,
    nuvyra_payout,
    online_deposit_refunded,
    online_payment_captured,
    subscription_paid,
)
from app.modules.accounting.sales_service import SalesService
from app.modules.accounting.service import AccountingService, local_today
from app.modules.billing.service import BillingService
from app.modules.booking.service import BookingService
from app.modules.payment.service import PaymentService

logger = logging.getLogger(__name__)


def local_date(settings: AccountingSettings, moment: datetime | None) -> date:
    """The business-local date of a moment, or today."""
    return local_today(settings, now=moment) if moment else local_today(settings)


class AutomaticPostingService:
    def __init__(
        self,
        *,
        books: AccountingService,
        bookings: BookingService,
        payments: PaymentService,
        billing: BillingService,
        sales: SalesService,
    ) -> None:
        self.books = books
        self.bookings = bookings
        self.payments = payments
        self.billing = billing
        self.sales = sales

    async def _open_books(self, business_id: UUID, on: date) -> AccountingSettings | None:
        settings = await self.books.find_settings(business_id)
        if settings is None or on < settings.books_start_date:
            return None
        return settings

    async def _post(
        self,
        settings: AccountingSettings,
        *,
        on: date,
        source_type: SourceType,
        source_id: UUID,
        posting: Posting,
        location_id: UUID | None = None,
    ) -> None:
        if not posting.legs:
            return
        await self.books.post(
            business_id=settings.business_id,
            on=on,
            source_type=source_type,
            source_id=source_id,
            kind=posting.kind,
            legs=posting.legs,
            memo=posting.memo,
            activity=posting.activity,
            location_id=location_id,
        )

    # --- online payments ----------------------------------------------------

    async def record_online_payment(self, payment_id: UUID) -> None:
        payment = await self.payments.get(payment_id)
        if payment.booking_id is None or not payment.is_captured:
            return
        booking = await self.bookings.get(payment.booking_id)
        settings = await self.books.find_settings(booking.business_id)
        if settings is None:
            return
        on = local_date(settings, payment.captured_at)
        if on < settings.books_start_date:
            return
        await self._post(
            settings,
            on=on,
            source_type=SourceType.ONLINE_PAYMENT,
            source_id=payment.id,
            posting=online_payment_captured(
                gross=payment.amount.amount,
                vat_applies=settings.vat_applies_on(on),
                dims=Dims(customer_id=booking.customer_id, location_id=booking.location_id),
            ),
            location_id=booking.location_id,
        )
        # Paid online after the visit was invoiced: set it against the invoice.
        await self.sales.apply_late_deposit(
            booking.id, now=payment.captured_at or datetime.now(UTC)
        )

    async def record_online_refund(
        self,
        *,
        payment_id: UUID,
        refund_id: UUID | None,
        amount: str,
        refunded_at: datetime | None,
    ) -> None:
        payment = await self.payments.get(payment_id)
        if payment.booking_id is None:
            return
        booking = await self.bookings.get(payment.booking_id)
        settings = await self.books.find_settings(booking.business_id)
        if settings is None:
            return
        on = local_date(settings, refunded_at)
        captured_on = local_date(settings, payment.captured_at)
        if on < settings.books_start_date:
            return
        # An event from before refunds carried their id: derive a stable one.
        source_id = refund_id or uuid5(payment.id, f"refund:{amount}:{refunded_at}")
        # A refund on a visit already invoiced is a credit note, not a deposit.
        if await self.sales.credit_online_refund(
            settings,
            booking_id=booking.id,
            refund_id=source_id,
            amount=Decimal(amount),
            captured_at=payment.captured_at,
            now=refunded_at or datetime.now(UTC),
        ):
            return
        await self._post(
            settings,
            on=on,
            source_type=SourceType.ONLINE_REFUND,
            source_id=source_id,
            # The deposit's VAT was charged when it was received, so its
            # refund follows the treatment at capture, not today's.
            posting=online_deposit_refunded(
                gross=Decimal(amount),
                vat_applies=settings.vat_applies_on(captured_on),
                dims=Dims(customer_id=booking.customer_id, location_id=booking.location_id),
            ),
            location_id=booking.location_id,
        )

    # --- Nuvyra ---------------------------------------------------------------

    async def record_payout(self, payout_id: UUID) -> None:
        payout = await self.billing.get_payout(payout_id)
        settings = await self._open_books(payout.business_id, payout.payout_date)
        if settings is None:
            return
        await self._post(
            settings,
            on=payout.payout_date,
            source_type=SourceType.NUVYRA_PAYOUT,
            source_id=payout.id,
            posting=nuvyra_payout(
                collected=payout.collected_amount.amount,
                processing_fee=payout.processing_fee.amount,
                commission_netted=payout.commission_netted.amount,
                commission_credited=(
                    payout.commission_credited.amount if payout.commission_credited else ZERO
                ),
                refunds_clawed_back=(
                    payout.refunds_clawed_back.amount if payout.refunds_clawed_back else ZERO
                ),
                carried_in=payout.carried_in.amount if payout.carried_in else ZERO,
                carried_out=payout.carried_out,
                net=payout.net_amount,
            ),
        )

    async def record_nuvyra_invoice(self, invoice_id: UUID) -> None:
        invoice = await self.billing.get_invoice(invoice_id)
        settings = await self.books.find_settings(invoice.business_id)
        if settings is None:
            return
        on = local_date(settings, invoice.issued_at)
        if on < settings.books_start_date:
            return
        await self._post(
            settings,
            on=on,
            source_type=SourceType.NUVYRA_INVOICE,
            source_id=invoice.id,
            posting=nuvyra_invoice(
                subscription=invoice.subscription_amount,
                commission=invoice.commission_amount,
                processing=invoice.processing_amount,
                settled_commission=invoice.settled_commission_amount,
                settled_processing=invoice.settled_processing_amount,
                vat=invoice.vat_amount,
                vat_reclaimable=settings.vat_applies_on(on),
            ),
        )

    async def record_nuvyra_invoice_paid(self, invoice_id: UUID) -> None:
        invoice = await self.billing.get_invoice(invoice_id)
        settings = await self.books.find_settings(invoice.business_id)
        if settings is None or invoice.total_amount <= 0:
            return
        on = local_date(settings, invoice.paid_at)
        if on < settings.books_start_date:
            return
        await self._post(
            settings,
            on=on,
            source_type=SourceType.NUVYRA_INVOICE_PAID,
            source_id=invoice.id,
            posting=nuvyra_invoice_paid(amount=invoice.total_amount),
        )

    async def record_subscription_paid(
        self,
        *,
        checkout_id: UUID,
        business_id: UUID,
        net: str,
        vat: str,
        covers_from: date,
        covers_until: date,
        paid_at: datetime,
    ) -> None:
        settings = await self.books.find_settings(business_id)
        if settings is None:
            return
        on = local_date(settings, paid_at)
        if on < settings.books_start_date:
            return
        payment, releases = subscription_paid(
            net=Decimal(net),
            vat=Decimal(vat),
            vat_reclaimable=settings.vat_applies_on(on),
            months=months_covered(covers_from, covers_until),
        )
        await self._post(
            settings,
            on=on,
            source_type=SourceType.SUBSCRIPTION_CHECKOUT,
            source_id=checkout_id,
            posting=payment,
        )
        for month, release in releases:
            await self._post(
                settings,
                on=max(month, on),
                source_type=SourceType.SUBSCRIPTION_CHECKOUT,
                source_id=checkout_id,
                posting=release,
            )


__all__ = ["AutomaticPostingService", "local_date"]
