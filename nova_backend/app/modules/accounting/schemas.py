"""accounting · DELIVERY layer — request and response shapes.

Amounts are decimals with two places, sent and returned as strings by the JSON
encoder, so no client ever does floating-point arithmetic on a riyal.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from app.core.schemas import ApiSchema
from app.modules.accounting.domain import (
    AccountGroup,
    AccountType,
    CashFlowActivity,
    SourceType,
    TaxCode,
    TaxRole,
    VatFilingFrequency,
)

Amount = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]
Percent = Annotated[Decimal, Field(ge=0, le=100, max_digits=5, decimal_places=2)]
ShortText = Annotated[str, Field(max_length=255)]


# --- settings ------------------------------------------------------------------


class _SettingsFields(ApiSchema):
    legal_name_en: ShortText | None = None
    legal_name_ar: ShortText | None = None
    cr_number: Annotated[str, Field(max_length=32)] | None = None
    vat_registered: bool | None = None
    vat_number: Annotated[str, Field(max_length=15)] | None = None
    vat_effective_from: date | None = None
    vat_filing_frequency: VatFilingFrequency | None = None
    fiscal_year_start_month: Annotated[int, Field(ge=1, le=12)] | None = None
    building_number: Annotated[str, Field(max_length=16)] | None = None
    street: ShortText | None = None
    district: ShortText | None = None
    city: ShortText | None = None
    postal_code: Annotated[str, Field(max_length=16)] | None = None
    additional_number: Annotated[str, Field(max_length=16)] | None = None
    invoice_prefix: Annotated[str, Field(min_length=1, max_length=16)] | None = None
    credit_note_prefix: Annotated[str, Field(min_length=1, max_length=16)] | None = None
    staff_discount_limit_pct: Percent | None = None


class SetUpBooksRequest(_SettingsFields):
    """Opens the books. Only the start date is needed: the seller's name is the
    business's own unless a legal name is given, and the timezone is the
    branches'."""

    books_start_date: date


class UpdateSettingsRequest(_SettingsFields):
    books_start_date: date | None = None


class SettingsOut(ApiSchema):
    id: UUID
    business_id: UUID
    books_start_date: date
    #: Read from the catalog, not stored: riyals, and the branches' timezone.
    currency: str
    timezone: str
    fiscal_year_start_month: int
    #: The registered name, when set; else invoices carry `seller_name_*`.
    legal_name_en: str | None
    legal_name_ar: str | None
    seller_name_en: str
    seller_name_ar: str
    cr_number: str | None
    vat_registered: bool
    vat_number: str | None
    vat_effective_from: date | None
    vat_filing_frequency: VatFilingFrequency
    building_number: str | None
    street: str | None
    district: str | None
    city: str | None
    postal_code: str | None
    additional_number: str | None
    invoice_prefix: str
    credit_note_prefix: str
    lock_date: date | None
    staff_discount_limit_pct: Decimal


# --- accounts ------------------------------------------------------------------


class AccountOut(ApiSchema):
    id: UUID
    business_id: UUID
    code: str
    name_en: str
    name_ar: str
    group: AccountGroup
    account_type: AccountType
    system_key: str | None
    is_system: bool
    is_cash: bool
    is_active: bool
    description: str | None


class CreateAccountRequest(ApiSchema):
    code: Annotated[str, Field(min_length=1, max_length=16)]
    name_en: Annotated[str, Field(min_length=1, max_length=255)]
    name_ar: Annotated[str, Field(min_length=1, max_length=255)]
    group: AccountGroup
    is_cash: bool = False
    description: Annotated[str, Field(max_length=1000)] | None = None


class UpdateAccountRequest(ApiSchema):
    code: Annotated[str, Field(min_length=1, max_length=16)] | None = None
    name_en: Annotated[str, Field(min_length=1, max_length=255)] | None = None
    name_ar: Annotated[str, Field(min_length=1, max_length=255)] | None = None
    group: AccountGroup | None = None
    is_active: bool | None = None
    description: Annotated[str, Field(max_length=1000)] | None = None


# --- journal -------------------------------------------------------------------


class JournalLineIn(ApiSchema):
    account_id: UUID
    debit: Amount = Decimal("0.00")
    credit: Amount = Decimal("0.00")
    memo: Annotated[str, Field(max_length=500)] | None = None
    location_id: UUID | None = None
    provider_id: UUID | None = None


class ManualEntryRequest(ApiSchema):
    posting_date: date
    memo: Annotated[str, Field(min_length=1, max_length=500)]
    cash_flow_activity: CashFlowActivity = CashFlowActivity.OPERATING
    lines: Annotated[list[JournalLineIn], Field(min_length=2, max_length=100)]


class OpeningBalanceLineIn(ApiSchema):
    account_id: UUID
    debit: Amount = Decimal("0.00")
    credit: Amount = Decimal("0.00")


class OpeningBalancesRequest(ApiSchema):
    """What the business owned and owed on the books' start date. Anything that
    does not balance is posted to opening balance equity."""

    lines: Annotated[list[OpeningBalanceLineIn], Field(min_length=1, max_length=200)]


class ReverseEntryRequest(ApiSchema):
    #: Defaults to today in the business's timezone.
    posting_date: date | None = None
    memo: Annotated[str, Field(max_length=500)] | None = None


class JournalLineOut(ApiSchema):
    account_id: UUID
    debit: Decimal
    credit: Decimal
    memo: str | None
    location_id: UUID | None
    provider_id: UUID | None
    supplier_id: UUID | None
    customer_id: UUID | None
    tax_code: TaxCode | None
    tax_role: TaxRole | None


class JournalEntryOut(ApiSchema):
    id: UUID
    business_id: UUID
    posting_date: date
    source_date: date | None
    source_type: SourceType
    source_id: UUID
    kind: str
    memo: str | None
    currency: str
    cash_flow_activity: CashFlowActivity
    reverses_entry_id: UUID | None
    #: Whether a later entry cancelled this one.
    reversed: bool
    total: Decimal
    created_by: UUID | None
    created_at: datetime
    lines: list[JournalLineOut]


# --- periods -------------------------------------------------------------------


class ClosePeriodRequest(ApiSchema):
    #: The last day to lock, usually a month's or a quarter's end.
    through: date


class ReopenPeriodRequest(ApiSchema):
    #: The new lock date, earlier than the current one; null removes the lock.
    to: date | None = None
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class PeriodCloseOut(ApiSchema):
    id: UUID
    lock_date: date
    previous_lock_date: date | None
    closed_by: UUID | None
    closed_at: datetime
    total_debit: Decimal
    total_credit: Decimal
    reopened_by: UUID | None
    reopened_at: datetime | None
    reopen_reason: str | None


# --- reports -------------------------------------------------------------------


class ReportRowOut(ApiSchema):
    account_id: str
    code: str
    name_en: str
    name_ar: str
    amount: Decimal


class ReportSectionOut(ApiSchema):
    key: str
    title_en: str
    title_ar: str
    rows: list[ReportRowOut]
    total: Decimal


class TrialBalanceRowOut(ApiSchema):
    account_id: str
    code: str
    name_en: str
    name_ar: str
    account_type: AccountType
    debit: Decimal
    credit: Decimal


class TrialBalanceOut(ApiSchema):
    as_of: date
    currency: str = "SAR"
    rows: list[TrialBalanceRowOut]
    total_debit: Decimal
    total_credit: Decimal
    balanced: bool


class ProfitAndLossOut(ApiSchema):
    date_from: date
    date_to: date
    currency: str = "SAR"
    revenue: ReportSectionOut
    cost_of_services: ReportSectionOut
    operating_expenses: ReportSectionOut
    other_expenses: ReportSectionOut
    net_revenue: Decimal
    gross_profit: Decimal
    operating_profit: Decimal
    net_profit: Decimal


class BalanceSheetOut(ApiSchema):
    as_of: date
    currency: str = "SAR"
    current_assets: ReportSectionOut
    non_current_assets: ReportSectionOut
    current_liabilities: ReportSectionOut
    non_current_liabilities: ReportSectionOut
    equity: ReportSectionOut
    retained_earnings: Decimal
    current_year_earnings: Decimal
    total_assets: Decimal
    total_liabilities: Decimal
    total_equity: Decimal
    balanced: bool


class CashFlowLineOut(ApiSchema):
    source_type: str
    label_en: str
    label_ar: str
    inflow: Decimal
    outflow: Decimal
    net: Decimal


class CashFlowSectionOut(ApiSchema):
    activity: CashFlowActivity
    title_en: str
    title_ar: str
    lines: list[CashFlowLineOut]
    net: Decimal


class CashFlowOut(ApiSchema):
    date_from: date
    date_to: date
    currency: str = "SAR"
    opening_cash: Decimal
    sections: list[CashFlowSectionOut]
    net_change: Decimal
    closing_cash: Decimal


class LedgerLineOut(ApiSchema):
    entry_id: str
    posting_date: date
    source_type: str
    kind: str
    memo: str | None
    debit: Decimal
    credit: Decimal
    running_balance: Decimal


class GeneralLedgerOut(ApiSchema):
    account: AccountOut
    date_from: date
    date_to: date
    currency: str = "SAR"
    opening_balance: Decimal
    lines: list[LedgerLineOut]
    closing_balance: Decimal
    #: More lines than one page holds: export the CSV for all of them.
    truncated: bool


# --- sales at the counter ----------------------------------------------------------

CounterTender = Literal["cash", "card_terminal", "bank_transfer"]


class TenderRequest(ApiSchema):
    tender: CounterTender
    amount: Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)]
    #: The terminal's approval code or the transfer reference.
    reference: Annotated[str, Field(max_length=255)] | None = None


class TipRequest(ApiSchema):
    amount: Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)]
    tender: CounterTender
    #: Who the tip is for; the booking's provider when left out.
    provider_id: UUID | None = None


class CheckoutRequest(ApiSchema):
    """Ends the visit. A discount over the business's limit needs a manager."""

    discount: Amount = Decimal("0.00")
    tenders: Annotated[list[TenderRequest], Field(max_length=10)] = []
    tips: Annotated[list[TipRequest], Field(max_length=10)] = []


class TakePaymentRequest(ApiSchema):
    tenders: Annotated[list[TenderRequest], Field(min_length=1, max_length=10)]
    tips: Annotated[list[TipRequest], Field(max_length=10)] = []


class WalkInItemRequest(ApiSchema):
    service_id: UUID
    provider_id: UUID | None = None
    quantity: Annotated[int, Field(ge=1, le=99)] = 1
    discount: Amount = Decimal("0.00")


class WalkInSaleRequest(ApiSchema):
    location_id: UUID
    items: Annotated[list[WalkInItemRequest], Field(min_length=1, max_length=50)]
    customer_id: UUID | None = None
    customer_name: Annotated[str, Field(max_length=255)] | None = None
    tenders: Annotated[list[TenderRequest], Field(max_length=10)] = []
    tips: Annotated[list[TipRequest], Field(max_length=10)] = []


class CreditNoteRequest(ApiSchema):
    #: VAT included; at most what the invoice can still credit.
    amount: Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)]
    reason: Annotated[str, Field(min_length=1, max_length=500)]
    #: Hand the money back too, this way. Left out, the customer keeps a credit.
    refund_tender: CounterTender | None = None


class InvoiceLineOut(ApiSchema):
    description_en: str
    description_ar: str
    quantity: int
    unit_price: Decimal
    discount: Decimal
    net: Decimal
    vat_rate: Decimal
    vat: Decimal
    total: Decimal
    service_id: UUID | None
    provider_id: UUID | None


class SellerOut(ApiSchema):
    name_en: str
    name_ar: str
    vat_registered: bool
    vat_number: str | None
    cr_number: str | None
    address: str | None


class SalesDocumentOut(ApiSchema):
    id: UUID
    business_id: UUID
    doc_type: str
    #: True for a VAT-registered seller: a simplified tax invoice (or credit
    #: note) with a ZATCA QR code. False: a plain receipt.
    is_simplified_tax_invoice: bool
    number: str
    icv: int
    uuid: UUID
    issued_at: datetime
    issue_date: date
    seller: SellerOut
    lines: list[InvoiceLineOut]
    subtotal: Decimal
    discount_total: Decimal
    vat_total: Decimal
    total: Decimal
    currency: str
    #: Base64 of ZATCA's TLV fields; encode it as the QR code as it is.
    qr: str | None
    invoice_hash: str
    previous_invoice_hash: str
    location_id: UUID | None
    booking_id: UUID | None
    customer_id: UUID | None
    customer_name: str | None
    original_invoice_id: UUID | None
    credit_reason: str | None


class SalePaymentOut(ApiSchema):
    id: UUID
    invoice_id: UUID
    tender: str
    kind: str
    amount: Decimal
    reference: str | None
    received_at: datetime


class SaleTipOut(ApiSchema):
    id: UUID
    provider_id: UUID | None
    tender: str
    amount: Decimal


class InvoiceViewOut(ApiSchema):
    document: SalesDocumentOut
    payments: list[SalePaymentOut]
    tips: list[SaleTipOut]
    credit_notes: list[SalesDocumentOut]
    paid: Decimal
    refunded: Decimal
    credited: Decimal
    tips_total: Decimal
    #: Positive: still owed by the customer. Negative: the salon owes them.
    balance: Decimal
    outstanding: Decimal


class CheckoutOut(ApiSchema):
    invoice: InvoiceViewOut
    #: Cash to hand back.
    change_due: Decimal


class CheckoutQuoteOut(ApiSchema):
    booking_id: UUID
    status: str
    lines: list[InvoiceLineOut]
    vat_applies: bool
    total: Decimal
    #: Paid online already, to be applied.
    deposits: Decimal
    to_pay: Decimal
    discount: Decimal
    discount_limit_pct: Decimal
    #: Set once the booking is invoiced: take payment against it instead.
    invoice_id: UUID | None


class BooksStatusOut(ApiSchema):
    """What the counter needs to know, for any staff who takes payment."""

    set_up: bool
    vat_registered: bool
    discount_limit_pct: Decimal | None
    lock_date: date | None


class OpenDrawerRequest(ApiSchema):
    location_id: UUID
    opening_float: Amount = Decimal("0.00")


class DrawerMovementRequest(ApiSchema):
    kind: Literal["drop_to_bank", "paid_out", "pay_in"]
    amount: Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)]
    #: Paid out: the expense it was for. Paid in: where the cash came from
    #: (the owner's capital when left out).
    account_id: UUID | None = None
    memo: Annotated[str, Field(max_length=500)] | None = None


class CloseDrawerRequest(ApiSchema):
    """The count: an amount, or notes and coins such as {"100": 3, "0.50": 2}."""

    counted: Amount | None = None
    denominations: dict[str, Annotated[int, Field(ge=0, le=100000)]] | None = None
    note: Annotated[str, Field(max_length=500)] | None = None


class DrawerMovementOut(ApiSchema):
    id: UUID
    kind: str
    amount: Decimal
    account_id: UUID | None
    memo: str | None
    moved_at: datetime


class DrawerOut(ApiSchema):
    id: UUID
    location_id: UUID
    status: str
    opened_at: datetime
    opened_by: UUID | None
    opening_float: Decimal
    #: Float, plus cash taken and tips, less cash refunds, paid-outs and bank drops.
    expected: Decimal
    counted_amount: Decimal | None
    difference: Decimal | None
    closed_at: datetime | None
    note: str | None
    totals: dict[str, Decimal]
    movements: list[DrawerMovementOut]


class SalesSummaryOut(ApiSchema):
    date_from: date
    date_to: date
    invoices: int
    credit_notes: int
    #: Without VAT, after discounts, net of credit notes.
    net_sales: Decimal
    discounts: Decimal
    vat: Decimal
    #: VAT included, net of credit notes.
    total: Decimal
    tips: Decimal
    by_tender: dict[str, Decimal]
    refunds_by_tender: dict[str, Decimal]


# --- expenses ----------------------------------------------------------------------


class SupplierRequest(ApiSchema):
    name_en: Annotated[str, Field(max_length=255)] = ""
    name_ar: Annotated[str, Field(max_length=255)] = ""
    #: Needed to reclaim the VAT on their invoices.
    vat_number: Annotated[str, Field(max_length=15)] | None = None
    cr_number: Annotated[str, Field(max_length=32)] | None = None
    phone: Annotated[str, Field(max_length=32)] | None = None
    email: Annotated[str, Field(max_length=255)] | None = None


class UpdateSupplierRequest(ApiSchema):
    name_en: Annotated[str, Field(max_length=255)] | None = None
    name_ar: Annotated[str, Field(max_length=255)] | None = None
    vat_number: Annotated[str, Field(max_length=15)] | None = None
    cr_number: Annotated[str, Field(max_length=32)] | None = None
    phone: Annotated[str, Field(max_length=32)] | None = None
    email: Annotated[str, Field(max_length=255)] | None = None
    is_active: bool | None = None


class SupplierOut(ApiSchema):
    id: UUID
    business_id: UUID
    name_en: str
    name_ar: str
    vat_number: str | None
    cr_number: str | None
    phone: str | None
    email: str | None
    is_active: bool
    vat_registered: bool


class ExpenseRequest(ApiSchema):
    """An expense or a supplier's bill.

    `total` is what the supplier invoice says, VAT included. Leave `vat` out to
    have it worked out at 15% when it can be reclaimed. Give
    `paid_from_account_id` (cash, bank, or owner's capital) when it is paid
    now; leave it out for a bill to pay later.
    """

    account_id: UUID
    expense_date: date
    description: Annotated[str, Field(min_length=1, max_length=500)]
    total: Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)]
    vat: Amount | None = None
    supplier_id: UUID | None = None
    supplier_invoice_number: Annotated[str, Field(max_length=64)] | None = None
    due_date: date | None = None
    paid_from_account_id: UUID | None = None
    location_id: UUID | None = None


class PayExpenseRequest(ApiSchema):
    amount: Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)]
    paid_from_account_id: UUID
    paid_on: date
    reference: Annotated[str, Field(max_length=255)] | None = None


class VoidExpenseRequest(ApiSchema):
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class ExpensePaymentOut(ApiSchema):
    id: UUID
    amount: Decimal
    paid_from_account_id: UUID
    paid_on: date
    reference: str | None


class ExpenseReceiptOut(ApiSchema):
    id: UUID
    width: int
    height: int
    created_at: datetime


class ExpenseOut(ApiSchema):
    id: UUID
    business_id: UUID
    expense_date: date
    account_id: UUID
    description: str
    total: Decimal
    vat: Decimal
    #: True when the VAT is reclaimed as input VAT; else it is part of the cost.
    vat_reclaimable: bool
    net: Decimal
    supplier_id: UUID | None
    location_id: UUID | None
    supplier_invoice_number: str | None
    due_date: date | None
    paid_from_account_id: UUID | None
    status: str
    recurring_id: UUID | None
    void_reason: str | None
    unpaid: Decimal
    created_at: datetime


class ExpenseDetailOut(ExpenseOut):
    payments: list[ExpensePaymentOut]
    receipts: list[ExpenseReceiptOut]


class RecurringExpenseRequest(ApiSchema):
    account_id: UUID
    description: Annotated[str, Field(min_length=1, max_length=500)]
    total: Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)]
    frequency: Literal["monthly", "quarterly", "yearly"]
    #: The first occurrence; later ones fall on the same day of the month.
    starts_on: date
    vat: Amount | None = None
    supplier_id: UUID | None = None
    supplier_invoice_number: Annotated[str, Field(max_length=64)] | None = None
    paid_from_account_id: UUID | None = None
    location_id: UUID | None = None
    end_on: date | None = None


class UpdateRecurringExpenseRequest(ApiSchema):
    description: Annotated[str, Field(min_length=1, max_length=500)] | None = None
    total: Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=2)] | None = None
    end_on: date | None = None
    active: bool | None = None


class RecurringExpenseOut(ApiSchema):
    id: UUID
    account_id: UUID
    description: str
    total: Decimal
    vat: Decimal | None
    frequency: str
    day_of_month: int
    next_run_on: date
    end_on: date | None
    active: bool
    supplier_id: UUID | None
    paid_from_account_id: UUID | None
    location_id: UUID | None


class ExpenseCategoryOut(ApiSchema):
    account_id: UUID
    code: str
    name_en: str
    name_ar: str
    cost: Decimal
    vat_reclaimed: Decimal
    count: int


class ExpensesByCategoryOut(ApiSchema):
    date_from: date
    date_to: date
    categories: list[ExpenseCategoryOut]
    total_cost: Decimal
    total_vat_reclaimed: Decimal


# --- VAT ---------------------------------------------------------------------------


class VatBoxOut(ApiSchema):
    number: int
    label_en: str
    label_ar: str
    amount: Decimal
    adjustment: Decimal
    vat: Decimal


class VatReturnPreviewOut(ApiSchema):
    period_start: date
    period_end: date
    boxes: list[VatBoxOut]
    output_vat: Decimal
    input_vat: Decimal
    net_vat: Decimal
    credit_brought: Decimal
    credit_used: Decimal
    #: To pay ZATCA.
    payable: Decimal
    #: Refundable VAT left for the next return.
    carried_forward: Decimal


class FileVatReturnRequest(ApiSchema):
    period_start: date


class PayVatRequest(ApiSchema):
    paid_on: date
    paid_from_account_id: UUID


class VatReturnOut(ApiSchema):
    id: UUID
    period_start: date
    period_end: date
    status: str
    figures: dict[str, object]
    output_vat: Decimal
    input_vat: Decimal
    net_vat: Decimal
    credit_used: Decimal
    payable: Decimal
    carried_forward: Decimal
    filed_by: UUID | None
    filed_at: datetime
    paid_at: datetime | None


class VatThresholdOut(ApiSchema):
    #: Revenue over the last 365 days, net of discounts and returns.
    taxable_supplies: Decimal
    voluntary_threshold: Decimal
    mandatory_threshold: Decimal
    status: Literal["below", "voluntary", "mandatory"]
    vat_registered: bool


# --- provider commission -----------------------------------------------------------


class CommissionRuleIn(ApiSchema):
    basis: Literal["percent_of_net", "fixed_per_service"]
    #: Leave out for the provider's general rule; set to override it for one service.
    service_id: UUID | None = None
    rate_pct: Percent | None = None
    fixed_amount: Amount | None = None


class SetCommissionRulesRequest(ApiSchema):
    """Replaces the provider's rules from `effective_from`; earlier sales keep theirs."""

    effective_from: date
    rules: Annotated[list[CommissionRuleIn], Field(max_length=100)]


class CommissionRuleOut(ApiSchema):
    id: UUID
    provider_id: UUID
    service_id: UUID | None
    basis: str
    rate_pct: Decimal | None
    fixed_amount: Decimal | None
    effective_from: date
    superseded_on: date | None


class CommissionAccrualOut(ApiSchema):
    id: UUID
    document_id: UUID
    line_no: int
    base_amount: Decimal
    amount: Decimal
    accrued_on: date


class ProviderStatementOut(ApiSchema):
    provider_id: UUID
    through: date
    accruals: list[CommissionAccrualOut]
    tips: list[SaleTipOut]
    commission: Decimal
    tips_total: Decimal
    total: Decimal


class PayProviderRequest(ApiSchema):
    provider_id: UUID
    #: Pays everything owed up to and including this day.
    through: date
    paid_from_account_id: UUID
    paid_on: date


class ProviderPayoutOut(ApiSchema):
    id: UUID
    provider_id: UUID
    through: date
    commission_total: Decimal
    tips_total: Decimal
    total: Decimal
    paid_from_account_id: UUID
    paid_on: date


class ProviderCommissionTotalOut(ApiSchema):
    provider_id: UUID
    commission: Decimal
    lines: int
