"""accounting · DOMAIN layer — the salon's sales documents and its cash drawer.

Pure. A tax invoice is issued once and never changed: a correction is a credit
note, which is a document of its own with its own number and QR code. Prices
are VAT-inclusive, as the catalog shows them, so each line's VAT is what is
left of its price once the net is rounded; the parts always add up.

Tips are kept off the invoice's taxable totals and out of its QR code: a tip
passed on to the provider is not the salon's supply. They are shown under the
total, and owed to the provider (2410) until their statement pays them.
"""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from app.core.exceptions import ConflictError, DomainError, ValidationDomainError
from app.modules.accounting.domain import VAT_RATE, ZERO, split_inclusive, to_fils


class DocumentType(StrEnum):
    INVOICE = "invoice"
    CREDIT_NOTE = "credit_note"


class Tender(StrEnum):
    """How money changed hands at the counter."""

    CASH = "cash"
    CARD_TERMINAL = "card_terminal"
    BANK_TRANSFER = "bank_transfer"
    #: Paid online through Nuvyra (a deposit), applied to the invoice.
    ONLINE = "online"

    @property
    def account_key(self) -> str:
        return _TENDER_ACCOUNTS[self]


_TENDER_ACCOUNTS = {
    Tender.CASH: "cash",
    Tender.CARD_TERMINAL: "card_clearing",
    Tender.BANK_TRANSFER: "bank",
    Tender.ONLINE: "customer_deposits",
}

#: Tenders a person enters at the counter. Online money arrives by itself.
COUNTER_TENDERS = frozenset({Tender.CASH, Tender.CARD_TERMINAL, Tender.BANK_TRANSFER})


class PaymentKind(StrEnum):
    PAYMENT = "payment"
    REFUND = "refund"


class DrawerStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class DrawerMovementKind(StrEnum):
    #: Cash taken to the bank.
    DROP_TO_BANK = "drop_to_bank"
    #: Cash paid out of the till for a small expense.
    PAID_OUT = "paid_out"
    #: Cash put into the till, such as change from the owner.
    PAY_IN = "pay_in"


# --- errors --------------------------------------------------------------------


class TendersExceedOutstandingError(ValidationDomainError):
    code = "tenders_exceed_outstanding"

    def __init__(self, outstanding: Decimal) -> None:
        super().__init__(
            f"Only {outstanding} is left to pay. Card and transfer payments cannot be more "
            "than that; cash over it is given back as change."
        )


class CreditExceedsInvoiceError(ValidationDomainError):
    code = "credit_exceeds_invoice"

    def __init__(self, creditable: Decimal) -> None:
        super().__init__(f"At most {creditable} of this invoice can still be credited.")


class InvoiceNotCreditableError(ConflictError):
    code = "invoice_not_creditable"

    def __init__(self) -> None:
        super().__init__("A credit note is issued against an invoice, not another credit note.")


class BookingAlreadyInvoicedError(ConflictError):
    code = "booking_already_invoiced"

    def __init__(self) -> None:
        super().__init__("This booking already has an invoice. Take payment against it instead.")


class BookingNotCheckoutableError(ConflictError):
    code = "booking_not_checkoutable"

    def __init__(self, status: object) -> None:
        super().__init__(f"A {status} booking cannot be checked out.")


class DiscountNeedsManagerError(DomainError):
    status_code = 403
    code = "discount_needs_manager"

    def __init__(self, limit: Decimal) -> None:
        super().__init__(f"A discount over {limit}% needs a manager or the owner.")


class RefundExceedsCreditError(ValidationDomainError):
    code = "refund_exceeds_credit"

    def __init__(self, available: Decimal) -> None:
        super().__init__(f"At most {available} can be given back on this invoice.")


class CashDrawerNotOpenError(ConflictError):
    code = "cash_drawer_not_open"

    def __init__(self) -> None:
        super().__init__("Open the cash drawer for this branch before taking cash.")


class CashDrawerAlreadyOpenError(ConflictError):
    code = "cash_drawer_already_open"

    def __init__(self) -> None:
        super().__init__("This branch's cash drawer is already open. Close it first.")


class CashDrawerClosedError(ConflictError):
    code = "cash_drawer_closed"

    def __init__(self) -> None:
        super().__init__("This cash drawer is closed.")


# --- invoices --------------------------------------------------------------------


@dataclass(frozen=True)
class SaleItem:
    """What is being sold, before VAT is worked out."""

    description_en: str
    description_ar: str
    unit_price: Decimal
    quantity: int = 1
    discount: Decimal = ZERO
    service_id: UUID | None = None
    provider_id: UUID | None = None

    @property
    def gross(self) -> Decimal:
        return to_fils(self.unit_price * self.quantity)


@dataclass(frozen=True)
class InvoiceLine:
    description_en: str
    description_ar: str
    quantity: int
    #: VAT included, before the discount.
    unit_price: Decimal
    discount: Decimal
    #: What VAT is charged on: the price after the discount, without VAT.
    net: Decimal
    vat_rate: Decimal
    vat: Decimal
    #: What the customer pays for the line.
    total: Decimal
    service_id: UUID | None = None
    provider_id: UUID | None = None

    @property
    def gross(self) -> Decimal:
        return to_fils(self.unit_price * self.quantity)


def price_items(items: list[SaleItem], *, vat_applies: bool) -> list[InvoiceLine]:
    """Turns what is sold into invoice lines with their VAT."""
    if not items:
        raise ValidationDomainError("A sale needs at least one line.")
    lines = []
    for item in items:
        if item.quantity < 1:
            raise ValidationDomainError("A line's quantity is at least one.")
        if item.unit_price < 0 or item.discount < 0 or item.discount > item.gross:
            raise ValidationDomainError("A discount is between zero and the line's price.")
        paid = item.gross - to_fils(item.discount)
        split = split_inclusive(paid) if vat_applies else None
        lines.append(
            InvoiceLine(
                description_en=item.description_en,
                description_ar=item.description_ar,
                quantity=item.quantity,
                unit_price=to_fils(item.unit_price),
                discount=to_fils(item.discount),
                net=split.net if split else paid,
                vat_rate=VAT_RATE if vat_applies else ZERO,
                vat=split.vat if split else ZERO,
                total=paid,
                service_id=item.service_id,
                provider_id=item.provider_id,
            )
        )
    return lines


def credit_lines(original: list[InvoiceLine], amount: Decimal) -> list[InvoiceLine]:
    """The lines of a credit note for `amount` (VAT included) of an invoice.

    The whole invoice credits every line as it was. Part of it is spread over
    the lines in proportion to what each cost, the last taking the rounding, so
    the note's lines add up to `amount` exactly.
    """
    total = sum((line.total for line in original), ZERO)
    if amount == total:
        return list(original)
    lines, remaining = [], amount
    for index, line in enumerate(original):
        share = remaining if index == len(original) - 1 else to_fils(amount * line.total / total)
        remaining -= share
        vat_applies = line.vat_rate > 0
        split = split_inclusive(share) if vat_applies else None
        lines.append(
            InvoiceLine(
                description_en=line.description_en,
                description_ar=line.description_ar,
                quantity=1,
                unit_price=share,
                discount=ZERO,
                net=split.net if split else share,
                vat_rate=line.vat_rate,
                vat=split.vat if split else ZERO,
                total=share,
                service_id=line.service_id,
                provider_id=line.provider_id,
            )
        )
    return lines


@dataclass(frozen=True)
class Seller:
    """Who issued the document, as it read on the day: copied, never joined."""

    name_en: str
    name_ar: str
    vat_registered: bool
    vat_number: str | None
    cr_number: str | None
    address: str | None


@dataclass
class TaxInvoice:
    id: UUID
    tenant_id: UUID
    business_id: UUID
    doc_type: DocumentType
    number: str
    #: ZATCA's invoice counter value: gapless per business, across invoices and
    #: credit notes.
    icv: int
    uuid: UUID
    issued_at: datetime
    issue_date: date
    seller: Seller
    lines: list[InvoiceLine]
    location_id: UUID | None = None
    booking_id: UUID | None = None
    customer_id: UUID | None = None
    customer_name: str | None = None
    previous_invoice_hash: str = ""
    invoice_hash: str = ""
    qr: str | None = None
    original_invoice_id: UUID | None = None
    credit_reason: str | None = None
    issued_by: UUID | None = None
    currency: str = "SAR"
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def is_simplified_tax_invoice(self) -> bool:
        """A VAT-registered seller's B2C document. Otherwise it is a receipt."""
        return self.seller.vat_registered

    @property
    def subtotal(self) -> Decimal:
        """Without VAT, after discounts."""
        return sum((line.net for line in self.lines), ZERO)

    @property
    def discount_total(self) -> Decimal:
        return sum((line.discount for line in self.lines), ZERO)

    @property
    def vat_total(self) -> Decimal:
        return sum((line.vat for line in self.lines), ZERO)

    @property
    def total(self) -> Decimal:
        """VAT included, tips not."""
        return sum((line.total for line in self.lines), ZERO)

    @property
    def gross_before_discount(self) -> Decimal:
        return sum((line.gross for line in self.lines), ZERO)

    def hash_document(self) -> dict[str, object]:
        """What the hash covers: everything printed, and the previous hash."""
        return {
            "uuid": str(self.uuid),
            "icv": self.icv,
            "number": self.number,
            "type": str(self.doc_type),
            "issued_at": self.issued_at.astimezone(UTC).isoformat(),
            "seller_vat_number": self.seller.vat_number or "",
            "seller_name": self.seller.name_ar or self.seller.name_en,
            "original_invoice_id": str(self.original_invoice_id or ""),
            "lines": [
                {
                    "description": line.description_ar or line.description_en,
                    "quantity": line.quantity,
                    "unit_price": f"{line.unit_price:.2f}",
                    "discount": f"{line.discount:.2f}",
                    "net": f"{line.net:.2f}",
                    "vat": f"{line.vat:.2f}",
                    "total": f"{line.total:.2f}",
                }
                for line in self.lines
            ],
            "subtotal": f"{self.subtotal:.2f}",
            "vat_total": f"{self.vat_total:.2f}",
            "total": f"{self.total:.2f}",
            "previous_invoice_hash": self.previous_invoice_hash,
        }


def outstanding(total: Decimal, payments: Decimal, credits: Decimal) -> Decimal:
    """What is still to be paid on an invoice."""
    return total - payments - credits


@dataclass(frozen=True)
class TenderIn:
    tender: Tender
    amount: Decimal
    reference: str | None = None


@dataclass(frozen=True)
class AppliedTenders:
    applied: list[TenderIn]
    change_due: Decimal


def apply_tenders(tenders: list[TenderIn], *, outstanding_amount: Decimal) -> AppliedTenders:
    """What each tender pays, and the change to give back.

    Card and transfer take exactly what they are for; cash may be more than is
    owed, and only what is owed is recorded, the rest handed back as change.
    """
    applied, remaining, change = [], outstanding_amount, ZERO
    for tender in sorted(tenders, key=lambda t: t.tender is Tender.CASH):
        if tender.amount <= 0 or to_fils(tender.amount) != tender.amount:
            raise ValidationDomainError("A payment is a positive amount in halalas.")
        if tender.amount <= remaining:
            applied.append(tender)
            remaining -= tender.amount
        elif tender.tender is Tender.CASH:
            change += tender.amount - remaining
            if remaining > 0:
                applied.append(TenderIn(Tender.CASH, remaining, tender.reference))
            remaining = ZERO
        else:
            raise TendersExceedOutstandingError(remaining)
    return AppliedTenders(applied, change)


# --- the cash drawer ----------------------------------------------------------------


#: SAR notes and coins, for counting the till.
SAR_DENOMINATIONS = (
    Decimal("500"),
    Decimal("200"),
    Decimal("100"),
    Decimal("50"),
    Decimal("10"),
    Decimal("5"),
    Decimal("1"),
    Decimal("0.50"),
    Decimal("0.25"),
    Decimal("0.10"),
    Decimal("0.05"),
)


def count_denominations(counts: dict[str, int]) -> Decimal:
    """Total of a till count given as {"100": 3, "0.50": 4, ...}."""
    total = ZERO
    for value, number in counts.items():
        denomination = Decimal(value)
        if denomination not in SAR_DENOMINATIONS or number < 0:
            raise ValidationDomainError(f"{value} is not a Saudi note or coin.")
        total += denomination * number
    return to_fils(total)


@dataclass
class CashDrawerSession:
    id: UUID
    tenant_id: UUID
    business_id: UUID
    location_id: UUID
    opened_by: UUID | None
    opened_at: datetime
    opening_float: Decimal
    status: DrawerStatus = DrawerStatus.OPEN
    closed_by: UUID | None = None
    closed_at: datetime | None = None
    expected_amount: Decimal | None = None
    counted_amount: Decimal | None = None
    denominations: dict[str, int] | None = None
    note: str | None = None

    @property
    def difference(self) -> Decimal | None:
        """Over (positive) or short (negative) at the close."""
        if self.counted_amount is None or self.expected_amount is None:
            return None
        return self.counted_amount - self.expected_amount

    def close(
        self,
        *,
        expected: Decimal,
        counted: Decimal,
        denominations: dict[str, int] | None,
        by: UUID | None,
        at: datetime,
        note: str | None,
    ) -> None:
        if self.status is DrawerStatus.CLOSED:
            raise CashDrawerClosedError()
        if counted < 0:
            raise ValidationDomainError("The count cannot be negative.")
        self.status = DrawerStatus.CLOSED
        self.expected_amount = to_fils(expected)
        self.counted_amount = to_fils(counted)
        self.denominations = denominations
        self.closed_by = by
        self.closed_at = at
        self.note = note


__all__ = [
    "COUNTER_TENDERS",
    "SAR_DENOMINATIONS",
    "AppliedTenders",
    "BookingAlreadyInvoicedError",
    "BookingNotCheckoutableError",
    "CashDrawerAlreadyOpenError",
    "CashDrawerClosedError",
    "CashDrawerNotOpenError",
    "CashDrawerSession",
    "CreditExceedsInvoiceError",
    "DiscountNeedsManagerError",
    "DocumentType",
    "DrawerMovementKind",
    "DrawerStatus",
    "InvoiceLine",
    "InvoiceNotCreditableError",
    "PaymentKind",
    "RefundExceedsCreditError",
    "SaleItem",
    "Seller",
    "TaxInvoice",
    "Tender",
    "TenderIn",
    "TendersExceedOutstandingError",
    "apply_tenders",
    "count_denominations",
    "credit_lines",
    "outstanding",
    "price_items",
]
