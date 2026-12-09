"""accounting · DOMAIN layer — the KSA VAT return, from the tagged journal.

Pure. Every posting rule tags the lines the return reads (`posting.py`): the
amount VAT is charged on (`base`) and the VAT itself (`tax`). The repository
sums them for a period by side and by source; this file turns the sums into
ZATCA's return boxes. A salon sells standard-rated services and buys
standard-rated goods, so the zero-rated, exempt, export and import boxes stay
at zero, and are kept so the return reads like the form.

    sales     revenue and liability accounts (a deposit is a sale in advance)
    purchases expense and asset accounts
    adjust.   credit notes on the sales side, reversals (a voided expense) on
              the purchases side
"""

import calendar
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from app.core.exceptions import ConflictError, ValidationDomainError
from app.modules.accounting.domain import (
    VAT_MANDATORY_THRESHOLD,
    VAT_VOLUNTARY_THRESHOLD,
    ZERO,
    VatFilingFrequency,
)


class VatSide(StrEnum):
    SALES = "sales"
    PURCHASES = "purchases"


@dataclass(frozen=True)
class TaggedTotal:
    """Sums of one kind of tagged line in a period, from SQL."""

    side: VatSide
    role: str  # "base" or "tax"
    is_adjustment: bool
    #: Credit minus debit for sales, debit minus credit for purchases.
    amount: Decimal


@dataclass(frozen=True)
class VatBox:
    number: int
    label_en: str
    label_ar: str
    amount: Decimal = ZERO
    adjustment: Decimal = ZERO
    vat: Decimal = ZERO


@dataclass(frozen=True)
class VatReturnFigures:
    period_start: date
    period_end: date
    boxes: list[VatBox]
    output_vat: Decimal
    input_vat: Decimal
    #: VAT refundable from earlier periods, set against this one.
    credit_brought: Decimal

    @property
    def net_vat(self) -> Decimal:
        """Box 13: what this period alone owes (negative: is owed)."""
        return self.output_vat - self.input_vat

    @property
    def credit_used(self) -> Decimal:
        return min(self.credit_brought, max(self.net_vat, ZERO))

    @property
    def payable(self) -> Decimal:
        """Box 16 when positive: to pay ZATCA."""
        return max(self.net_vat - self.credit_used, ZERO)

    @property
    def carried_forward(self) -> Decimal:
        """Refundable VAT left after this return, for the next."""
        return self.credit_brought - self.credit_used + max(-self.net_vat, ZERO)


def return_period(start: date, frequency: VatFilingFrequency) -> tuple[date, date]:
    """The period a return starting on `start` covers: a calendar month or quarter."""
    if start.day != 1:
        raise ValidationDomainError("A VAT period starts on the first of a month.")
    if frequency is VatFilingFrequency.QUARTERLY and start.month not in (1, 4, 7, 10):
        raise ValidationDomainError(
            "A quarterly VAT period starts in January, April, July or October."
        )
    months = 3 if frequency is VatFilingFrequency.QUARTERLY else 1
    end_month = start.month + months - 1
    year = start.year + (end_month - 1) // 12
    end_month = (end_month - 1) % 12 + 1
    return start, date(year, end_month, calendar.monthrange(year, end_month)[1])


def vat_return(
    totals: list[TaggedTotal],
    *,
    period_start: date,
    period_end: date,
    credit_brought: Decimal,
) -> VatReturnFigures:
    def total(side: VatSide, role: str, adjustment: bool) -> Decimal:
        return sum(
            (
                t.amount
                for t in totals
                if t.side is side and t.role == role and t.is_adjustment == adjustment
            ),
            ZERO,
        )

    sales = VatBox(
        1,
        "Standard rated sales",
        "المبيعات الخاضعة للنسبة الأساسية",
        amount=total(VatSide.SALES, "base", False),
        adjustment=total(VatSide.SALES, "base", True),
        vat=total(VatSide.SALES, "tax", False) + total(VatSide.SALES, "tax", True),
    )
    purchases = VatBox(
        7,
        "Standard rated domestic purchases",
        "المشتريات الخاضعة للنسبة الأساسية",
        amount=total(VatSide.PURCHASES, "base", False),
        adjustment=total(VatSide.PURCHASES, "base", True),
        vat=total(VatSide.PURCHASES, "tax", False) + total(VatSide.PURCHASES, "tax", True),
    )

    def empty(number: int, en: str, ar: str) -> VatBox:
        return VatBox(number, en, ar)

    boxes = [
        sales,
        empty(
            2, "Sales to citizens (private healthcare, education)", "مبيعات للمواطنين (صحة وتعليم)"
        ),
        empty(3, "Zero rated domestic sales", "المبيعات المحلية الخاضعة للنسبة الصفرية"),
        empty(4, "Exports", "الصادرات"),
        empty(5, "Exempt sales", "المبيعات المعفاة"),
        VatBox(
            6,
            "Total sales",
            "إجمالي المبيعات",
            amount=sales.amount,
            adjustment=sales.adjustment,
            vat=sales.vat,
        ),
        purchases,
        empty(8, "Imports subject to VAT paid at customs", "الواردات الخاضعة للضريبة في الجمارك"),
        empty(9, "Imports subject to reverse charge", "الواردات الخاضعة لآلية الاحتساب العكسي"),
        empty(10, "Zero rated purchases", "المشتريات الخاضعة للنسبة الصفرية"),
        empty(11, "Exempt purchases", "المشتريات المعفاة"),
        VatBox(
            12,
            "Total purchases",
            "إجمالي المشتريات",
            amount=purchases.amount,
            adjustment=purchases.adjustment,
            vat=purchases.vat,
        ),
    ]
    figures = VatReturnFigures(
        period_start=period_start,
        period_end=period_end,
        boxes=boxes,
        output_vat=sales.vat,
        input_vat=purchases.vat,
        credit_brought=credit_brought,
    )
    figures.boxes.extend(
        [
            VatBox(13, "Total VAT due for the period", "إجمالي ضريبة الفترة", vat=figures.net_vat),
            VatBox(14, "Corrections from previous periods", "تصحيحات الفترات السابقة"),
            VatBox(
                15,
                "VAT credit carried forward from previous periods",
                "الرصيد المرحّل من الفترات السابقة",
                vat=figures.credit_used,
            ),
            VatBox(
                16,
                "Net VAT due (or reclaimed)",
                "صافي الضريبة المستحقة (أو المستردة)",
                vat=figures.net_vat - figures.credit_used,
            ),
        ]
    )
    return figures


class VatReturnStatus(StrEnum):
    FILED = "filed"
    PAID = "paid"


class VatReturnAlreadyFiledError(ConflictError):
    code = "vat_return_already_filed"

    def __init__(self) -> None:
        super().__init__("A return for this period is already filed.")


class VatNotRegisteredError(ConflictError):
    code = "vat_not_registered"

    def __init__(self) -> None:
        super().__init__("The business is not VAT registered for this period.")


class VatPeriodNotOverError(ValidationDomainError):
    code = "vat_period_not_over"

    def __init__(self, period_end: date) -> None:
        super().__init__(f"A return is filed once the period has ended ({period_end.isoformat()}).")


@dataclass
class VatReturn:
    id: UUID
    tenant_id: UUID
    business_id: UUID
    period_start: date
    period_end: date
    figures: dict[str, object]
    output_vat: Decimal
    input_vat: Decimal
    net_vat: Decimal
    credit_used: Decimal
    payable: Decimal
    carried_forward: Decimal
    status: VatReturnStatus = VatReturnStatus.FILED
    filed_by: UUID | None = None
    filed_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    paid_at: datetime | None = None


# --- registration threshold ---------------------------------------------------------


class VatThresholdStatus(StrEnum):
    BELOW = "below"
    #: Over SAR 187,500: may register voluntarily.
    VOLUNTARY = "voluntary"
    #: Over SAR 375,000: must register.
    MANDATORY = "mandatory"


def threshold_status(taxable_supplies: Decimal) -> VatThresholdStatus:
    if taxable_supplies > VAT_MANDATORY_THRESHOLD:
        return VatThresholdStatus.MANDATORY
    if taxable_supplies > VAT_VOLUNTARY_THRESHOLD:
        return VatThresholdStatus.VOLUNTARY
    return VatThresholdStatus.BELOW


def figures_snapshot(figures: VatReturnFigures) -> dict[str, object]:
    """The return as filed, as JSON, so it reads the same forever."""
    return {
        "boxes": [
            {
                "number": box.number,
                "label_en": box.label_en,
                "label_ar": box.label_ar,
                "amount": f"{box.amount:.2f}",
                "adjustment": f"{box.adjustment:.2f}",
                "vat": f"{box.vat:.2f}",
            }
            for box in figures.boxes
        ],
        "credit_brought": f"{figures.credit_brought:.2f}",
    }


__all__ = [
    "TaggedTotal",
    "VatBox",
    "VatNotRegisteredError",
    "VatPeriodNotOverError",
    "VatReturn",
    "VatReturnAlreadyFiledError",
    "VatReturnFigures",
    "VatReturnStatus",
    "VatSide",
    "VatThresholdStatus",
    "figures_snapshot",
    "return_period",
    "threshold_status",
    "vat_return",
]
