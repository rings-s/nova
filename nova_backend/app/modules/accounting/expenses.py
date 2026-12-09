"""accounting · DOMAIN layer — what the salon spends: expenses, suppliers, bills.

Pure. An expense is posted to the account it belongs in (rent, supplies, an
equipment asset), paid at once from cash or the bank, or owed to the supplier
(2100) until a payment settles it.

Input VAT is reclaimed only when ZATCA would allow it: the business is VAT
registered on the expense's date, the supplier is too (a VAT number), and there
is a supplier tax invoice (its number). Otherwise the VAT is part of the cost.
"""

import calendar
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from app.core.exceptions import ConflictError, ValidationDomainError
from app.modules.accounting.domain import ZERO, split_inclusive, to_fils, validate_vat_number


class ExpenseStatus(StrEnum):
    RECORDED = "recorded"
    VOIDED = "voided"


class RecurrenceFrequency(StrEnum):
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    YEARLY = "yearly"

    @property
    def months(self) -> int:
        return {"monthly": 1, "quarterly": 3, "yearly": 12}[self.value]


class ExpenseAlreadyVoidedError(ConflictError):
    code = "expense_already_voided"

    def __init__(self) -> None:
        super().__init__("This expense is already voided.")


class ExpenseHasPaymentsError(ConflictError):
    code = "expense_has_payments"

    def __init__(self) -> None:
        super().__init__(
            "Payments are recorded against this bill. It cannot be voided; record a refund "
            "from the supplier as a new entry instead."
        )


class ExpenseOverpaidError(ValidationDomainError):
    code = "expense_overpaid"

    def __init__(self, unpaid: Decimal) -> None:
        super().__init__(f"Only {unpaid} is still owed on this bill.")


@dataclass
class Supplier:
    id: UUID
    tenant_id: UUID
    business_id: UUID
    name_en: str
    name_ar: str
    vat_number: str | None = None
    cr_number: str | None = None
    phone: str | None = None
    email: str | None = None
    is_active: bool = True

    def validate(self) -> None:
        if not self.name_en.strip() and not self.name_ar.strip():
            raise ValidationDomainError("A supplier needs a name.")
        self.name_en = self.name_en.strip() or self.name_ar.strip()
        self.name_ar = self.name_ar.strip() or self.name_en
        if self.vat_number:
            self.vat_number = validate_vat_number(self.vat_number)

    @property
    def vat_registered(self) -> bool:
        return bool(self.vat_number)


def input_vat_reclaimable(
    *, business_vat_registered: bool, supplier: Supplier | None, supplier_invoice_number: str | None
) -> bool:
    """ZATCA lets a registered business reclaim VAT a registered supplier
    charged it on a tax invoice. Anything less, and the VAT is a cost."""
    return (
        business_vat_registered
        and supplier is not None
        and supplier.vat_registered
        and bool(supplier_invoice_number and supplier_invoice_number.strip())
    )


@dataclass(frozen=True)
class ExpenseAmounts:
    total: Decimal
    vat: Decimal
    reclaimable: bool

    @property
    def net(self) -> Decimal:
        return self.total - self.vat

    @property
    def cost(self) -> Decimal:
        """What the expense account carries: the net, or all of it when the
        VAT cannot be reclaimed."""
        return self.net if self.reclaimable else self.total


def expense_amounts(*, total: Decimal, vat: Decimal | None, reclaimable: bool) -> ExpenseAmounts:
    """The supplier invoice's total and VAT. VAT left out is worked out from a
    VAT-inclusive total when it can be reclaimed, else taken as none."""
    total = to_fils(total)
    if total <= 0:
        raise ValidationDomainError("An expense is an amount more than zero.")
    if vat is None:
        vat = split_inclusive(total).vat if reclaimable else ZERO
    vat = to_fils(vat)
    if vat < 0 or vat >= total:
        raise ValidationDomainError("The VAT is less than the total.")
    return ExpenseAmounts(total=total, vat=vat, reclaimable=reclaimable)


@dataclass
class Expense:
    id: UUID
    tenant_id: UUID
    business_id: UUID
    expense_date: date
    account_id: UUID
    description: str
    total: Decimal
    vat: Decimal
    vat_reclaimable: bool
    supplier_id: UUID | None = None
    location_id: UUID | None = None
    supplier_invoice_number: str | None = None
    due_date: date | None = None
    #: Paid at once from this cash or bank account. None: owed (2100).
    paid_from_account_id: UUID | None = None
    status: ExpenseStatus = ExpenseStatus.RECORDED
    recurring_id: UUID | None = None
    occurrence_date: date | None = None
    created_by: UUID | None = None
    voided_at: datetime | None = None
    void_reason: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def net(self) -> Decimal:
        return self.total - self.vat

    @property
    def cost(self) -> Decimal:
        return self.net if self.vat_reclaimable else self.total

    @property
    def is_bill(self) -> bool:
        """Owed to the supplier rather than paid on the spot."""
        return self.paid_from_account_id is None

    def void(self, *, reason: str, at: datetime, has_payments: bool) -> None:
        if self.status is ExpenseStatus.VOIDED:
            raise ExpenseAlreadyVoidedError()
        if has_payments:
            raise ExpenseHasPaymentsError()
        if not reason.strip():
            raise ValidationDomainError("Say why the expense is being voided.")
        self.status = ExpenseStatus.VOIDED
        self.voided_at = at
        self.void_reason = reason.strip()


def unpaid(expense: Expense, paid: Decimal) -> Decimal:
    if not expense.is_bill or expense.status is ExpenseStatus.VOIDED:
        return ZERO
    return max(expense.total - paid, ZERO)


# --- recurring ------------------------------------------------------------------


def add_months(day: date, months: int, *, day_of_month: int) -> date:
    """`months` after `day`, on `day_of_month` or the month's last day."""
    month_index = day.month - 1 + months
    year, month = day.year + month_index // 12, month_index % 12 + 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day_of_month, last))


@dataclass
class RecurringExpense:
    id: UUID
    tenant_id: UUID
    business_id: UUID
    account_id: UUID
    description: str
    total: Decimal
    frequency: RecurrenceFrequency
    day_of_month: int
    next_run_on: date
    supplier_id: UUID | None = None
    location_id: UUID | None = None
    vat: Decimal | None = None
    supplier_invoice_number: str | None = None
    paid_from_account_id: UUID | None = None
    end_on: date | None = None
    active: bool = True

    def validate(self) -> None:
        if not 1 <= self.day_of_month <= 31:
            raise ValidationDomainError("The day of the month is from 1 to 31.")
        if to_fils(self.total) != self.total or self.total <= 0:
            raise ValidationDomainError("The amount is more than zero, in halalas.")

    def due_dates(self, today: date) -> list[date]:
        """Every occurrence due on or before `today` that has not run yet."""
        dates, day = [], self.next_run_on
        while self.active and day <= today and (self.end_on is None or day <= self.end_on):
            dates.append(day)
            day = add_months(day, self.frequency.months, day_of_month=self.day_of_month)
        return dates

    def advance_past(self, day: date) -> None:
        self.next_run_on = add_months(day, self.frequency.months, day_of_month=self.day_of_month)
        if self.end_on is not None and self.next_run_on > self.end_on:
            self.active = False


__all__ = [
    "Expense",
    "ExpenseAlreadyVoidedError",
    "ExpenseAmounts",
    "ExpenseHasPaymentsError",
    "ExpenseOverpaidError",
    "ExpenseStatus",
    "RecurrenceFrequency",
    "RecurringExpense",
    "Supplier",
    "add_months",
    "expense_amounts",
    "input_vat_reclaimable",
    "unpaid",
]
