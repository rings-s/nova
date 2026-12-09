"""accounting · APPLICATION layer — selling at the counter, and the till.

Layer rule: as `service.py`. A sale is one transaction the router commits:
the booking is completed, its tax invoice issued with the next gapless number
and its ZATCA QR code, any online deposit applied, the money taken recorded by
tender and the tips owed to providers — each as its own balanced entry, so the
ledger can be traced back to the receipt line by line.

The document counter is locked for the rest of the transaction once an invoice
is issued. Nothing after that waits on anything outside the database.
"""

import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import publish_event
from app.core.exceptions import ValidationDomainError
from app.core.values import TimeRange
from app.modules.accounting.commission_service import CommissionService
from app.modules.accounting.domain import (
    ZERO,
    AccountingSettings,
    AccountType,
    SourceType,
    to_fils,
)
from app.modules.accounting.events import CashDrawerClosed, SalesInvoiceIssued
from app.modules.accounting.exceptions import (
    AccountNotFoundError,
    CashDrawerNotFoundError,
    SalesDocumentNotFoundError,
)
from app.modules.accounting.invoicing import (
    COUNTER_TENDERS,
    BookingAlreadyInvoicedError,
    BookingNotCheckoutableError,
    CashDrawerAlreadyOpenError,
    CashDrawerClosedError,
    CashDrawerNotOpenError,
    CashDrawerSession,
    CreditExceedsInvoiceError,
    DiscountNeedsManagerError,
    DocumentType,
    DrawerMovementKind,
    DrawerStatus,
    InvoiceLine,
    InvoiceNotCreditableError,
    PaymentKind,
    RefundExceedsCreditError,
    SaleItem,
    Seller,
    TaxInvoice,
    Tender,
    TenderIn,
    apply_tenders,
    count_denominations,
    credit_lines,
    price_items,
)
from app.modules.accounting.models import (
    CashDrawerMovementRecord,
    SalePaymentRecord,
    SaleTipRecord,
)
from app.modules.accounting.posting import (
    Dims,
    Posting,
    credit_note_issued,
    deposit_applied,
    drawer_difference,
    drawer_movement,
    online_deposit_refunded,
    payment_received,
    refund_paid,
    sale_issued,
    tip_received,
)
from app.modules.accounting.repository import CashDrawerRepository, SalesRepository
from app.modules.accounting.service import AccountingService, local_today
from app.modules.accounting.zatca import (
    FIRST_PREVIOUS_HASH,
    HASH_BASIS,
    document_number,
    invoice_hash,
    phase1_qr,
)
from app.modules.billing.service import BillingService
from app.modules.booking.domain import Booking, BookingStatus
from app.modules.booking.service import BookingService
from app.modules.catalog.service import CatalogService
from app.modules.payment.domain import PaymentStatus
from app.modules.payment.service import PaymentService

logger = logging.getLogger(__name__)

#: The plan feature that sells the counter: checkout and the cash drawer.
POS_FEATURE = "pos_and_product_sales"


@dataclass(frozen=True)
class TipIn:
    amount: Decimal
    tender: Tender
    provider_id: UUID | None = None


@dataclass(frozen=True)
class WalkInItem:
    service_id: UUID
    provider_id: UUID | None = None
    quantity: int = 1
    discount: Decimal = ZERO


@dataclass(frozen=True)
class InvoiceView:
    """A document with what has been paid, credited and given back against it."""

    invoice: TaxInvoice
    payments: list[SalePaymentRecord]
    tips: list[SaleTipRecord]
    credit_notes: list[TaxInvoice] = field(default_factory=list)

    @property
    def paid(self) -> Decimal:
        return sum((p.amount for p in self.payments if p.kind is PaymentKind.PAYMENT), ZERO)

    @property
    def refunded(self) -> Decimal:
        own = sum((p.amount for p in self.payments if p.kind is PaymentKind.REFUND), ZERO)
        return own

    @property
    def credited(self) -> Decimal:
        return sum((note.total for note in self.credit_notes), ZERO)

    @property
    def tips_total(self) -> Decimal:
        return sum((tip.amount for tip in self.tips), ZERO)

    @property
    def balance(self) -> Decimal:
        """Positive: the customer still owes it. Negative: the salon owes them."""
        return self.invoice.total - self.paid - self.credited + self.refunded

    @property
    def outstanding(self) -> Decimal:
        return max(self.balance, ZERO)


@dataclass(frozen=True)
class CheckoutQuote:
    booking: Booking
    lines: list[InvoiceLine]
    vat_applies: bool
    deposits: Decimal
    discount_limit_pct: Decimal
    invoice_id: UUID | None

    @property
    def total(self) -> Decimal:
        return sum((line.total for line in self.lines), ZERO)

    @property
    def to_pay(self) -> Decimal:
        return max(self.total - self.deposits, ZERO)


@dataclass(frozen=True)
class CheckoutResult:
    view: InvoiceView
    change_due: Decimal


@dataclass(frozen=True)
class DrawerView:
    session: CashDrawerSession
    totals: dict[str, Decimal]
    movements: list[CashDrawerMovementRecord]

    @property
    def expected(self) -> Decimal:
        t = self.totals
        return to_fils(
            self.session.opening_float
            + t.get("sale_payment", ZERO)
            + t.get("tips", ZERO)
            - t.get("sale_refund", ZERO)
            + t.get("pay_in", ZERO)
            - t.get("paid_out", ZERO)
            - t.get("drop_to_bank", ZERO)
        )


class SalesService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        tenant_id: UUID,
        books: AccountingService,
        sales: SalesRepository,
        drawers: CashDrawerRepository,
        bookings: BookingService,
        payments: PaymentService,
        catalog: CatalogService,
        billing: BillingService,
        commissions: CommissionService | None = None,
    ) -> None:
        self.commissions = commissions
        self.session = session
        self.tenant_id = tenant_id
        self.books = books
        self.sales = sales
        self.drawers = drawers
        self.bookings = bookings
        self.payments = payments
        self.catalog = catalog
        self.billing = billing

    # --- documents ------------------------------------------------------------

    @staticmethod
    def _seller(settings: AccountingSettings, *, vat_applies: bool) -> Seller:
        parts = [
            settings.building_number,
            settings.street,
            settings.district,
            settings.city,
            settings.postal_code,
        ]
        address = ", ".join(p for p in parts if p) or None
        return Seller(
            name_en=settings.seller_name_en,
            name_ar=settings.seller_name_ar,
            vat_registered=vat_applies,
            vat_number=settings.vat_number if vat_applies else None,
            cr_number=settings.cr_number,
            address=address,
        )

    async def _issue(
        self,
        settings: AccountingSettings,
        *,
        doc_type: DocumentType,
        lines: list[InvoiceLine],
        location_id: UUID | None,
        booking_id: UUID | None,
        customer_id: UUID | None,
        customer_name: str | None,
        actor_id: UUID | None,
        now: datetime,
        original: TaxInvoice | None = None,
        reason: str | None = None,
    ) -> TaxInvoice:
        """Numbers, hashes, stores and posts one document."""
        issue_date = local_today(settings, now=now)
        vat_applies = (
            original.seller.vat_registered if original else settings.vat_applies_on(issue_date)
        )
        icv, last_hash = await self.sales.next_number(settings.business_id)
        prefix = (
            settings.invoice_prefix
            if doc_type is DocumentType.INVOICE
            else settings.credit_note_prefix
        )
        seller = self._seller(settings, vat_applies=vat_applies)
        document = TaxInvoice(
            id=uuid4(),
            tenant_id=self.tenant_id,
            business_id=settings.business_id,
            doc_type=doc_type,
            number=document_number(prefix, icv),
            icv=icv,
            uuid=uuid4(),
            issued_at=now,
            issue_date=issue_date,
            seller=seller,
            lines=lines,
            location_id=location_id,
            booking_id=booking_id,
            customer_id=customer_id,
            customer_name=customer_name,
            previous_invoice_hash=last_hash or FIRST_PREVIOUS_HASH,
            original_invoice_id=original.id if original else None,
            credit_reason=reason,
            issued_by=actor_id,
            currency=settings.currency,
        )
        if seller.vat_registered and seller.vat_number:
            document.qr = phase1_qr(
                seller_name=seller.name_ar or seller.name_en,
                vat_number=seller.vat_number,
                issued_at=now,
                total_with_vat=document.total,
                vat_total=document.vat_total,
            )
        document.invoice_hash = invoice_hash(document.hash_document())
        await self.sales.add_invoice(document, hash_basis=HASH_BASIS)
        await self.sales.advance_number(
            settings.business_id, icv=icv, invoice_hash=document.invoice_hash
        )

        dims = Dims(customer_id=customer_id, location_id=location_id)
        posting = (
            sale_issued(lines, vat_applies=vat_applies, dims=dims)
            if doc_type is DocumentType.INVOICE
            else credit_note_issued(lines, dims=dims)
        )
        await self._post(
            settings,
            source_type=SourceType.SALE
            if doc_type is DocumentType.INVOICE
            else SourceType.CREDIT_NOTE,
            source_id=document.id,
            posting=posting,
            location_id=location_id,
            now=now,
            memo=f"{posting.memo} {document.number}",
        )
        if self.commissions is not None:
            await self.commissions.accrue(settings, document, original=original)
        await publish_event(
            self.session,
            SalesInvoiceIssued(
                tenant_id=self.tenant_id,
                business_id=settings.business_id,
                document_id=document.id,
                doc_type=str(doc_type),
                number=document.number,
                total=document.total,
                booking_id=booking_id,
            ),
        )
        return document

    async def _post(
        self,
        settings: AccountingSettings,
        *,
        source_type: SourceType,
        source_id: UUID,
        posting: Posting,
        location_id: UUID | None,
        now: datetime,
        memo: str | None = None,
        actor_id: UUID | None = None,
    ) -> None:
        if not posting.legs:
            return
        await self.books.post(
            business_id=settings.business_id,
            on=local_today(settings, now=now),
            source_type=source_type,
            source_id=source_id,
            kind=posting.kind,
            legs=posting.legs,
            memo=memo or posting.memo,
            activity=posting.activity,
            location_id=location_id,
            created_by=actor_id,
        )

    async def view(self, document_id: UUID) -> InvoiceView:
        document = await self.sales.get_invoice(document_id)
        if document is None:
            raise SalesDocumentNotFoundError(document_id)
        payments = await self.sales.payments_for(document.id)
        tips = await self.sales.tips_for(document.id)
        notes: list[TaxInvoice] = []
        if document.doc_type is DocumentType.INVOICE:
            notes = await self.sales.credit_notes_for(document.id)
            for note in notes:
                payments += await self.sales.payments_for(note.id)
        return InvoiceView(document, payments, tips, notes)

    async def list_documents(
        self,
        business_id: UUID,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        doc_type: DocumentType | None = None,
        location_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[TaxInvoice]:
        await self.books.get_settings(business_id)
        return await self.sales.list_documents(
            business_id,
            date_from=date_from,
            date_to=date_to,
            doc_type=doc_type,
            location_id=location_id,
            limit=limit,
            offset=offset,
        )

    async def unpaid(self, business_id: UUID, *, limit: int = 100) -> list[InvoiceView]:
        await self.books.get_settings(business_id)
        return [
            await self.view(i)
            for i in await self.sales.unpaid_invoice_ids(business_id, limit=limit)
        ]

    # --- checkout ----------------------------------------------------------------

    async def _booking_lines(self, booking: Booking, *, vat_applies: bool) -> list[InvoiceLine]:
        service = await self.catalog.get_service(booking.service_id)
        provider = await self.catalog.get_provider(booking.provider_id)
        return price_items(
            [
                SaleItem(
                    description_en=f"{service.name_en} ({provider.name_en})",
                    description_ar=f"{service.name_ar} ({provider.name_ar})",
                    unit_price=booking.price.amount,
                    discount=booking.discount,
                    service_id=booking.service_id,
                    provider_id=booking.provider_id,
                )
            ],
            vat_applies=vat_applies,
        )

    async def _deposits(self, booking_id: UUID) -> list[tuple[UUID, datetime | None, Decimal]]:
        """Online payments for a booking not yet applied: (id, captured, amount left).

        A multi-service visit is paid once, on its first leg, for every leg
        (ADR-0023): each leg's invoice draws on what the earlier legs left."""
        payments = [
            p
            for leg in await self.bookings.visit_legs(booking_id)
            for p in await self.payments.list_for_booking(leg.id)
            if p.status
            in (PaymentStatus.CAPTURED, PaymentStatus.PARTIALLY_REFUNDED, PaymentStatus.REFUNDED)
        ]
        applied = await self.sales.applied_online([p.id for p in payments])
        result = []
        for payment in payments:
            left = payment.amount.amount - payment.refunded_amount - applied.get(payment.id, ZERO)
            if left > 0:
                result.append((payment.id, payment.captured_at, left))
        return result

    async def checkout_quote(self, booking_id: UUID) -> CheckoutQuote:
        booking = await self.bookings.get(booking_id)
        settings = await self.books.get_settings(booking.business_id)
        invoice = await self.sales.invoice_for_booking(booking.id)
        vat_applies = settings.vat_applies_on(local_today(settings))
        return CheckoutQuote(
            booking=booking,
            lines=invoice.lines
            if invoice
            else await self._booking_lines(booking, vat_applies=vat_applies),
            vat_applies=invoice.seller.vat_registered if invoice else vat_applies,
            deposits=sum((left for _, _, left in await self._deposits(booking.id)), ZERO),
            discount_limit_pct=settings.staff_discount_limit_pct,
            invoice_id=invoice.id if invoice else None,
        )

    async def _complete(self, booking: Booking) -> Booking:
        """Walks a booking to completed: checking out is the visit ending."""
        steps = {
            BookingStatus.CONFIRMED: self.bookings.check_in,
            BookingStatus.CHECKED_IN: self.bookings.start_service,
            BookingStatus.IN_SERVICE: self.bookings.complete,
        }
        while booking.status is not BookingStatus.COMPLETED:
            step = steps.get(booking.status)
            if step is None:
                raise BookingNotCheckoutableError(booking.status)
            booking = await step(booking.id)
        return booking

    async def checkout(
        self,
        booking_id: UUID,
        *,
        discount: Decimal,
        tenders: list[TenderIn],
        tips: list[TipIn],
        actor_id: UUID | None,
        may_exceed_discount_limit: bool,
        now: datetime | None = None,
    ) -> CheckoutResult:
        """Ends the visit: completes the booking, issues its invoice, and takes payment."""
        now = now or datetime.now(UTC)
        booking = await self.bookings.get(booking_id)
        settings = await self.books.get_settings(booking.business_id)
        await self.billing.require_feature(booking.business_id, POS_FEATURE)
        if await self.sales.invoice_for_booking(booking.id) is not None:
            raise BookingAlreadyInvoicedError()
        if booking.status not in (
            BookingStatus.CONFIRMED,
            BookingStatus.CHECKED_IN,
            BookingStatus.IN_SERVICE,
            BookingStatus.COMPLETED,
        ):
            raise BookingNotCheckoutableError(booking.status)

        if discount != booking.discount:
            limit = settings.staff_discount_limit_pct
            if (
                not may_exceed_discount_limit
                and booking.price.amount > 0
                and discount * 100 > limit * booking.price.amount
            ):
                raise DiscountNeedsManagerError(limit)
            booking = await self.bookings.apply_discount(booking.id, discount)
        booking = await self._complete(booking)

        invoice = await self._invoice_booking(settings, booking, actor_id=actor_id, now=now)
        change = await self._settle(settings, invoice, tenders, tips, actor_id=actor_id, now=now)
        return CheckoutResult(await self.view(invoice.id), change)

    async def _invoice_booking(
        self,
        settings: AccountingSettings,
        booking: Booking,
        *,
        actor_id: UUID | None,
        now: datetime,
    ) -> TaxInvoice:
        vat_applies = settings.vat_applies_on(local_today(settings, now=now))
        invoice = await self._issue(
            settings,
            doc_type=DocumentType.INVOICE,
            lines=await self._booking_lines(booking, vat_applies=vat_applies),
            location_id=booking.location_id,
            booking_id=booking.id,
            customer_id=booking.customer_id,
            customer_name=None,
            actor_id=actor_id,
            now=now,
        )
        await self._apply_deposits(settings, invoice, now=now)
        return invoice

    async def _apply_deposits(
        self, settings: AccountingSettings, invoice: TaxInvoice, *, now: datetime
    ) -> None:
        if invoice.booking_id is None:
            return
        remaining = (await self.view(invoice.id)).outstanding
        for payment_id, captured_at, left in await self._deposits(invoice.booking_id):
            take = min(left, remaining)
            if take <= 0:
                break
            record = await self.sales.add_payment(
                SalePaymentRecord(
                    tenant_id=self.tenant_id,
                    business_id=invoice.business_id,
                    invoice_id=invoice.id,
                    tender=Tender.ONLINE,
                    kind=PaymentKind.PAYMENT,
                    amount=take,
                    payment_id=payment_id,
                    received_at=now,
                )
            )
            captured_on = (
                local_today(settings, now=captured_at) if captured_at else invoice.issue_date
            )
            await self._post(
                settings,
                source_type=SourceType.SALE_PAYMENT,
                source_id=record.id,
                posting=deposit_applied(
                    gross=take,
                    vat_applies=settings.vat_applies_on(captured_on),
                    dims=Dims(customer_id=invoice.customer_id, location_id=invoice.location_id),
                ),
                location_id=invoice.location_id,
                now=now,
            )
            remaining -= take

    async def _drawer_for(self, location_id: UUID | None) -> CashDrawerSession:
        drawer = await self.drawers.open_for_location(location_id) if location_id else None
        if drawer is None:
            raise CashDrawerNotOpenError()
        return drawer

    async def _settle(
        self,
        settings: AccountingSettings,
        invoice: TaxInvoice,
        tenders: list[TenderIn],
        tips: list[TipIn],
        *,
        actor_id: UUID | None,
        now: datetime,
    ) -> Decimal:
        """Records what the customer paid and tipped. Returns the change due."""
        for kind in [t.tender for t in tenders] + [t.tender for t in tips]:
            if kind not in COUNTER_TENDERS:
                raise ValidationDomainError("Online money is applied by itself, not entered here.")
        for tip in tips:
            if tip.amount <= 0 or to_fils(tip.amount) != tip.amount:
                raise ValidationDomainError("A tip is a positive amount in halalas.")
        if not tenders and not tips:
            return ZERO

        applied = apply_tenders(
            tenders, outstanding_amount=(await self.view(invoice.id)).outstanding
        )
        uses_cash = any(t.tender is Tender.CASH for t in applied.applied) or any(
            t.tender is Tender.CASH for t in tips
        )
        drawer = await self._drawer_for(invoice.location_id) if uses_cash else None
        dims = Dims(customer_id=invoice.customer_id, location_id=invoice.location_id)

        for tender in applied.applied:
            record = await self.sales.add_payment(
                SalePaymentRecord(
                    tenant_id=self.tenant_id,
                    business_id=invoice.business_id,
                    invoice_id=invoice.id,
                    tender=tender.tender,
                    kind=PaymentKind.PAYMENT,
                    amount=tender.amount,
                    reference=tender.reference,
                    drawer_session_id=drawer.id
                    if drawer and tender.tender is Tender.CASH
                    else None,
                    received_at=now,
                    received_by=actor_id,
                )
            )
            await self._post(
                settings,
                source_type=SourceType.SALE_PAYMENT,
                source_id=record.id,
                posting=payment_received(
                    account_key=tender.tender.account_key, amount=tender.amount, dims=dims
                ),
                location_id=invoice.location_id,
                now=now,
                memo=f"Payment for {invoice.number}",
                actor_id=actor_id,
            )
        for tip in tips:
            provider_id = tip.provider_id or next(
                (line.provider_id for line in invoice.lines if line.provider_id), None
            )
            tip_record = await self.sales.add_tip(
                SaleTipRecord(
                    tenant_id=self.tenant_id,
                    business_id=invoice.business_id,
                    invoice_id=invoice.id,
                    provider_id=provider_id,
                    tender=tip.tender,
                    amount=tip.amount,
                    drawer_session_id=drawer.id if drawer and tip.tender is Tender.CASH else None,
                    received_at=now,
                )
            )
            await self._post(
                settings,
                source_type=SourceType.SALE_PAYMENT,
                source_id=tip_record.id,
                posting=tip_received(
                    account_key=tip.tender.account_key,
                    amount=tip.amount,
                    provider_id=provider_id,
                    dims=dims,
                ),
                location_id=invoice.location_id,
                now=now,
                memo=f"Tip on {invoice.number}",
                actor_id=actor_id,
            )
        return applied.change_due

    async def take_payment(
        self,
        document_id: UUID,
        *,
        tenders: list[TenderIn],
        tips: list[TipIn],
        actor_id: UUID | None,
        now: datetime | None = None,
    ) -> CheckoutResult:
        """Money taken against an invoice issued earlier."""
        now = now or datetime.now(UTC)
        view = await self.view(document_id)
        if view.invoice.doc_type is not DocumentType.INVOICE:
            raise InvoiceNotCreditableError()
        settings = await self.books.get_settings(view.invoice.business_id)
        await self.billing.require_feature(view.invoice.business_id, POS_FEATURE)
        change = await self._settle(
            settings, view.invoice, tenders, tips, actor_id=actor_id, now=now
        )
        return CheckoutResult(await self.view(document_id), change)

    async def sell(
        self,
        business_id: UUID,
        *,
        location_id: UUID,
        items: list[WalkInItem],
        customer_id: UUID | None,
        customer_name: str | None,
        tenders: list[TenderIn],
        tips: list[TipIn],
        actor_id: UUID | None,
        may_exceed_discount_limit: bool,
        now: datetime | None = None,
    ) -> CheckoutResult:
        """A sale with no booking: a walk-in from the queue, or a quick service."""
        now = now or datetime.now(UTC)
        settings = await self.books.get_settings(business_id)
        await self.billing.require_feature(business_id, POS_FEATURE)
        location = await self.catalog.get_location(location_id)
        if location.business_id != business_id:
            raise ValidationDomainError("That branch belongs to another business.")
        sale_items = []
        for item in items:
            service = await self.catalog.get_service(item.service_id)
            provider = (
                await self.catalog.get_provider(item.provider_id) if item.provider_id else None
            )
            gross = to_fils(service.price * item.quantity)
            if (
                not may_exceed_discount_limit
                and gross > 0
                and item.discount * 100 > settings.staff_discount_limit_pct * gross
            ):
                raise DiscountNeedsManagerError(settings.staff_discount_limit_pct)
            sale_items.append(
                SaleItem(
                    description_en=service.name_en + (f" ({provider.name_en})" if provider else ""),
                    description_ar=service.name_ar + (f" ({provider.name_ar})" if provider else ""),
                    unit_price=service.price,
                    quantity=item.quantity,
                    discount=item.discount,
                    service_id=service.id,
                    provider_id=item.provider_id,
                )
            )
        vat_applies = settings.vat_applies_on(local_today(settings, now=now))
        invoice = await self._issue(
            settings,
            doc_type=DocumentType.INVOICE,
            lines=price_items(sale_items, vat_applies=vat_applies),
            location_id=location_id,
            booking_id=None,
            customer_id=customer_id,
            customer_name=customer_name,
            actor_id=actor_id,
            now=now,
        )
        change = await self._settle(settings, invoice, tenders, tips, actor_id=actor_id, now=now)
        return CheckoutResult(await self.view(invoice.id), change)

    async def invoice_completed_booking(
        self, booking_id: UUID, *, now: datetime | None = None
    ) -> TaxInvoice | None:
        """For the nightly sweep: a completed visit nobody checked out still
        gets its invoice, owed by the customer until paid."""
        now = now or datetime.now(UTC)
        booking = await self.bookings.get(booking_id)
        if booking.status is not BookingStatus.COMPLETED:
            return None
        settings = await self.books.find_settings(booking.business_id)
        if settings is None or await self.sales.invoice_for_booking(booking.id) is not None:
            return None
        return await self._invoice_booking(settings, booking, actor_id=None, now=now)

    async def invoice_uncollected(
        self, business_id: UUID, *, day: date | None = None, now: datetime | None = None
    ) -> int:
        """Invoices every visit completed on `day` (business-local; yesterday by
        default) that has no invoice yet."""
        settings = await self.books.find_settings(business_id)
        if settings is None:
            return 0
        day = day or local_today(settings, now=now) - timedelta(days=1)
        if day < settings.books_start_date:
            return 0
        zone = ZoneInfo(settings.timezone)
        window = TimeRange(
            starts_at=datetime.combine(day, time.min, tzinfo=zone),
            ends_at=datetime.combine(day + timedelta(days=1), time.min, tzinfo=zone),
        )
        facts = await self.bookings.list_booking_facts(
            business_id=business_id, window=window, limit=5000
        )
        completed = [f.id for f in facts if f.status is BookingStatus.COMPLETED]
        invoiced = await self.sales.invoiced_booking_ids(completed)
        issued = 0
        for booking_id in completed:
            if booking_id in invoiced:
                continue
            if await self.invoice_completed_booking(booking_id, now=now) is not None:
                issued += 1
        return issued

    # --- credit notes ------------------------------------------------------------

    async def issue_credit_note(
        self,
        document_id: UUID,
        *,
        amount: Decimal,
        reason: str,
        refund_tender: Tender | None,
        actor_id: UUID | None,
        now: datetime | None = None,
    ) -> InvoiceView:
        """Gives back part or all of a sale, with a credit note of its own number.

        With `refund_tender`, the money is handed back too (cash from the till,
        or back to the card or account); without, the customer keeps a credit.
        """
        now = now or datetime.now(UTC)
        view = await self.view(document_id)
        invoice = view.invoice
        if invoice.doc_type is not DocumentType.INVOICE:
            raise InvoiceNotCreditableError()
        if not reason.strip():
            raise ValidationDomainError("Say why the sale is being credited.")
        if refund_tender is Tender.ONLINE:
            raise ValidationDomainError("Online payments are refunded from the payment itself.")
        creditable = invoice.total - view.credited
        if amount <= 0 or to_fils(amount) != amount or amount > creditable:
            raise CreditExceedsInvoiceError(creditable)
        settings = await self.books.get_settings(invoice.business_id)
        note = await self._issue(
            settings,
            doc_type=DocumentType.CREDIT_NOTE,
            lines=credit_lines(invoice.lines, amount),
            location_id=invoice.location_id,
            booking_id=invoice.booking_id,
            customer_id=invoice.customer_id,
            customer_name=invoice.customer_name,
            actor_id=actor_id,
            now=now,
            original=invoice,
            reason=reason.strip(),
        )
        if refund_tender is not None:
            available = -(view.balance - amount)
            if amount > available:
                raise RefundExceedsCreditError(max(available, ZERO))
            drawer = (
                await self._drawer_for(invoice.location_id)
                if refund_tender is Tender.CASH
                else None
            )
            record = await self.sales.add_payment(
                SalePaymentRecord(
                    tenant_id=self.tenant_id,
                    business_id=invoice.business_id,
                    invoice_id=note.id,
                    tender=refund_tender,
                    kind=PaymentKind.REFUND,
                    amount=amount,
                    drawer_session_id=drawer.id if drawer else None,
                    received_at=now,
                    received_by=actor_id,
                )
            )
            await self._post(
                settings,
                source_type=SourceType.SALE_PAYMENT,
                source_id=record.id,
                posting=refund_paid(
                    account_key=refund_tender.account_key,
                    amount=amount,
                    dims=Dims(customer_id=invoice.customer_id, location_id=invoice.location_id),
                ),
                location_id=invoice.location_id,
                now=now,
                memo=f"Refund on {note.number}",
                actor_id=actor_id,
            )
        return await self.view(invoice.id)

    async def credit_online_refund(
        self,
        settings: AccountingSettings,
        *,
        booking_id: UUID,
        refund_id: UUID,
        amount: Decimal,
        captured_at: datetime | None,
        now: datetime,
    ) -> bool:
        """An online refund on a booking already invoiced. Returns False when
        the booking has no invoice, and the refund is a deposit's.

        The part of the refund the invoice can still credit gets a credit note
        refunded through Nuvyra (1140); anything beyond it was deposit never
        applied, and is refunded as one.
        """
        invoice = await self.sales.invoice_for_booking(booking_id)
        if invoice is None:
            return False
        if await self.sales.online_refund_recorded(refund_id):
            return True
        view = await self.view(invoice.id)
        credit = min(amount, invoice.total - view.credited)
        dims = Dims(customer_id=invoice.customer_id, location_id=invoice.location_id)
        if credit > 0:
            note = await self._issue(
                settings,
                doc_type=DocumentType.CREDIT_NOTE,
                lines=credit_lines(invoice.lines, credit),
                location_id=invoice.location_id,
                booking_id=booking_id,
                customer_id=invoice.customer_id,
                customer_name=invoice.customer_name,
                actor_id=None,
                now=now,
                original=invoice,
                reason="Refunded online",
            )
            record = await self.sales.add_payment(
                SalePaymentRecord(
                    tenant_id=self.tenant_id,
                    business_id=invoice.business_id,
                    invoice_id=note.id,
                    tender=Tender.ONLINE,
                    kind=PaymentKind.REFUND,
                    amount=credit,
                    payment_id=refund_id,
                    received_at=now,
                )
            )
            await self._post(
                settings,
                source_type=SourceType.SALE_PAYMENT,
                source_id=record.id,
                posting=refund_paid(account_key="due_from_nuvyra", amount=credit, dims=dims),
                location_id=invoice.location_id,
                now=now,
            )
        rest = amount - credit
        if rest > 0:
            captured_on = (
                local_today(settings, now=captured_at) if captured_at else invoice.issue_date
            )
            await self._post(
                settings,
                source_type=SourceType.ONLINE_REFUND,
                source_id=refund_id,
                posting=online_deposit_refunded(
                    gross=rest, vat_applies=settings.vat_applies_on(captured_on), dims=dims
                ),
                location_id=invoice.location_id,
                now=now,
            )
        return True

    async def apply_late_deposit(self, booking_id: UUID, *, now: datetime) -> None:
        """An online payment that arrived after its booking was invoiced."""
        invoice = await self.sales.invoice_for_booking(booking_id)
        if invoice is None:
            return
        settings = await self.books.get_settings(invoice.business_id)
        await self._apply_deposits(settings, invoice, now=now)

    async def sales_summary(
        self, business_id: UUID, *, date_from: date, date_to: date
    ) -> dict[str, Decimal]:
        await self.books.get_settings(business_id)
        return await self.sales.sales_totals(business_id, date_from=date_from, date_to=date_to)

    # --- the cash drawer -------------------------------------------------------------

    async def open_drawer(
        self, business_id: UUID, *, location_id: UUID, opening_float: Decimal, actor_id: UUID | None
    ) -> DrawerView:
        await self.books.get_settings(business_id)
        await self.billing.require_feature(business_id, POS_FEATURE)
        location = await self.catalog.get_location(location_id)
        if location.business_id != business_id:
            raise ValidationDomainError("That branch belongs to another business.")
        if await self.drawers.open_for_location(location_id) is not None:
            raise CashDrawerAlreadyOpenError()
        if opening_float < 0 or to_fils(opening_float) != opening_float:
            raise ValidationDomainError("The float is an amount in halalas.")
        opened = await self.drawers.open_session(
            CashDrawerSession(
                id=uuid4(),
                tenant_id=self.tenant_id,
                business_id=business_id,
                location_id=location_id,
                opened_by=actor_id,
                opened_at=datetime.now(UTC),
                opening_float=opening_float,
            )
        )
        return await self.drawer(opened.id)

    async def drawer(self, session_id: UUID) -> DrawerView:
        session_ = await self.drawers.get_session(session_id)
        if session_ is None:
            raise CashDrawerNotFoundError(session_id)
        return DrawerView(
            session_,
            await self.drawers.cash_totals(session_id),
            await self.drawers.movements(session_id),
        )

    async def current_drawer(self, location_id: UUID) -> DrawerView | None:
        session_ = await self.drawers.open_for_location(location_id)
        return await self.drawer(session_.id) if session_ else None

    async def list_drawers(
        self, business_id: UUID, *, location_id: UUID | None, limit: int = 60
    ) -> list[DrawerView]:
        await self.books.get_settings(business_id)
        sessions = await self.drawers.list_sessions(
            business_id, location_id=location_id, limit=limit
        )
        return [await self.drawer(s.id) for s in sessions]

    async def move_cash(
        self,
        session_id: UUID,
        *,
        kind: DrawerMovementKind,
        amount: Decimal,
        account_id: UUID | None,
        memo: str | None,
        actor_id: UUID | None,
    ) -> DrawerView:
        session_ = await self.drawers.get_session(session_id, lock=True)
        if session_ is None:
            raise CashDrawerNotFoundError(session_id)
        if session_.status is DrawerStatus.CLOSED:
            raise CashDrawerClosedError()
        if amount <= 0 or to_fils(amount) != amount:
            raise ValidationDomainError("An amount in halalas, more than zero.")
        if kind is DrawerMovementKind.DROP_TO_BANK:
            account_id = None
        elif account_id is not None:
            account = await self.books.get_account(account_id)
            if account.business_id != session_.business_id:
                raise AccountNotFoundError(account_id)
            if (
                kind is DrawerMovementKind.PAID_OUT
                and account.account_type is not AccountType.EXPENSE
            ):
                raise ValidationDomainError("Cash paid out is posted to an expense account.")
        settings = await self.books.get_settings(session_.business_id)
        now = datetime.now(UTC)
        record = await self.drawers.add_movement(
            CashDrawerMovementRecord(
                tenant_id=self.tenant_id,
                business_id=session_.business_id,
                session_id=session_.id,
                kind=kind,
                amount=amount,
                account_id=account_id,
                memo=memo,
                moved_by=actor_id,
                moved_at=now,
            )
        )
        await self._post(
            settings,
            source_type=SourceType.CASH_DRAWER,
            source_id=record.id,
            posting=drawer_movement(
                kind=str(kind),
                amount=amount,
                account_id=account_id,
                location_id=session_.location_id,
            ),
            location_id=session_.location_id,
            now=now,
            memo=memo,
            actor_id=actor_id,
        )
        return await self.drawer(session_.id)

    async def close_drawer(
        self,
        session_id: UUID,
        *,
        counted: Decimal | None,
        denominations: dict[str, int] | None,
        note: str | None,
        actor_id: UUID | None,
    ) -> DrawerView:
        """Counts the till. A difference from what it should hold is posted to
        cash over and short, so the cash account always matches the count."""
        session_ = await self.drawers.get_session(session_id, lock=True)
        if session_ is None:
            raise CashDrawerNotFoundError(session_id)
        if counted is None:
            if denominations is None:
                raise ValidationDomainError("Give the amount counted, or the notes and coins.")
            counted = count_denominations(denominations)
        view = await self.drawer(session_id)
        now = datetime.now(UTC)
        session_.close(
            expected=view.expected,
            counted=counted,
            denominations=denominations,
            by=actor_id,
            at=now,
            note=note,
        )
        saved = await self.drawers.save(session_)
        difference = saved.difference or ZERO
        settings = await self.books.get_settings(saved.business_id)
        if difference != 0:
            await self._post(
                settings,
                source_type=SourceType.CASH_DRAWER,
                source_id=saved.id,
                posting=drawer_difference(difference=difference, location_id=saved.location_id),
                location_id=saved.location_id,
                now=now,
                actor_id=actor_id,
            )
        await publish_event(
            self.session,
            CashDrawerClosed(
                tenant_id=self.tenant_id,
                business_id=saved.business_id,
                session_id=saved.id,
                location_id=saved.location_id,
                difference=difference,
            ),
        )
        return await self.drawer(saved.id)


__all__ = [
    "POS_FEATURE",
    "CheckoutQuote",
    "CheckoutResult",
    "DrawerView",
    "InvoiceView",
    "SalesService",
    "TipIn",
    "WalkInItem",
]
