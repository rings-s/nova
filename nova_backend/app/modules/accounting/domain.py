"""accounting · DOMAIN layer — the rules of double-entry bookkeeping.

Layer rule: stdlib, pydantic, and `app.core` values/exceptions only. Must not
import fastapi or sqlalchemy, and depends on no other module: VAT and rounding
are restated here rather than borrowed from billing, because the salon's books
must not change when Nuvyra's price list does.

Rich entities, like billing and booking: a journal entry that does not balance,
or one dated inside a closed period, is a corrupted ledger rather than invalid
input, so the entity refuses to exist in that state.

Amounts are bare `Decimal` quantized to fils (halalas). A journal line carries a
debit or a credit, never both and never a negative, so the direction is in which
column holds the number, as on paper.
"""

from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from uuid import UUID

from app.core.exceptions import ConflictError, ValidationDomainError

#: Every amount in the ledger is quantized to fils before it is stored or summed.
FILS = Decimal("0.01")
ZERO = Decimal("0.00")

#: KSA standard VAT. Restated, not imported from billing: the salon charges its
#: customers at the statutory rate whatever Nuvyra's own invoice says.
VAT_RATE = Decimal("0.15")

#: ZATCA's thresholds on 12 months of taxable supplies (SAR).
VAT_VOLUNTARY_THRESHOLD = Decimal("187500.00")
VAT_MANDATORY_THRESHOLD = Decimal("375000.00")


def to_fils(amount: Decimal) -> Decimal:
    """Rounds to two decimal places, half-up, as a salon would by hand."""
    return amount.quantize(FILS, rounding=ROUND_HALF_UP)


# --- classification ----------------------------------------------------------


class AccountType(StrEnum):
    ASSET = "asset"
    LIABILITY = "liability"
    EQUITY = "equity"
    REVENUE = "revenue"
    EXPENSE = "expense"

    @property
    def is_debit_normal(self) -> bool:
        """Assets and expenses grow with a debit; the rest with a credit."""
        return self in (AccountType.ASSET, AccountType.EXPENSE)


class AccountGroup(StrEnum):
    """Where an account sits on the statements. Its type follows from it."""

    CURRENT_ASSET = "current_asset"
    NON_CURRENT_ASSET = "non_current_asset"
    CURRENT_LIABILITY = "current_liability"
    NON_CURRENT_LIABILITY = "non_current_liability"
    EQUITY = "equity"
    REVENUE = "revenue"
    #: Discounts and returns: revenue accounts that carry a debit balance.
    CONTRA_REVENUE = "contra_revenue"
    COST_OF_SERVICES = "cost_of_services"
    OPERATING_EXPENSE = "operating_expense"
    OTHER_EXPENSE = "other_expense"

    @property
    def account_type(self) -> AccountType:
        return _GROUP_TYPES[self]


_GROUP_TYPES = {
    AccountGroup.CURRENT_ASSET: AccountType.ASSET,
    AccountGroup.NON_CURRENT_ASSET: AccountType.ASSET,
    AccountGroup.CURRENT_LIABILITY: AccountType.LIABILITY,
    AccountGroup.NON_CURRENT_LIABILITY: AccountType.LIABILITY,
    AccountGroup.EQUITY: AccountType.EQUITY,
    AccountGroup.REVENUE: AccountType.REVENUE,
    AccountGroup.CONTRA_REVENUE: AccountType.REVENUE,
    AccountGroup.COST_OF_SERVICES: AccountType.EXPENSE,
    AccountGroup.OPERATING_EXPENSE: AccountType.EXPENSE,
    AccountGroup.OTHER_EXPENSE: AccountType.EXPENSE,
}


class SourceType(StrEnum):
    """What produced an entry. With `source_id` and `kind`, the entry's identity:
    a redelivered event finds the entry it already posted instead of posting twice."""

    MANUAL = "manual"
    OPENING_BALANCE = "opening_balance"
    REVERSAL = "reversal"
    SALE = "sale"
    CREDIT_NOTE = "credit_note"
    SALE_PAYMENT = "sale_payment"
    ONLINE_PAYMENT = "online_payment"
    ONLINE_REFUND = "online_refund"
    NUVYRA_PAYOUT = "nuvyra_payout"
    NUVYRA_INVOICE = "nuvyra_invoice"
    NUVYRA_INVOICE_PAID = "nuvyra_invoice_paid"
    SUBSCRIPTION_CHECKOUT = "subscription_checkout"
    EXPENSE = "expense"
    EXPENSE_PAYMENT = "expense_payment"
    PROVIDER_COMMISSION = "provider_commission"
    PROVIDER_PAYOUT = "provider_payout"
    CASH_DRAWER = "cash_drawer"
    TRANSFER = "transfer"
    VAT_SETTLEMENT = "vat_settlement"


#: Entries a person may reverse by hand. Everything else is corrected through
#: the document that produced it (a credit note, a voided expense), so the
#: document and the ledger never disagree.
HAND_REVERSIBLE = frozenset({SourceType.MANUAL, SourceType.OPENING_BALANCE})


class CashFlowActivity(StrEnum):
    OPERATING = "operating"
    INVESTING = "investing"
    FINANCING = "financing"
    #: Moves money between the business's own cash accounts, or touches no cash.
    NONE = "none"


class TaxCode(StrEnum):
    """The VAT treatment of a line, as the return's boxes need it."""

    STANDARD = "standard"
    ZERO_RATED = "zero_rated"
    EXEMPT = "exempt"
    OUT_OF_SCOPE = "out_of_scope"


class TaxRole(StrEnum):
    """Whether a taxed line is the amount VAT is charged on, or the VAT itself."""

    BASE = "base"
    TAX = "tax"


class VatFilingFrequency(StrEnum):
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"


class TipsPolicy(StrEnum):
    """Who a customer's tip belongs to."""

    #: Owed to the provider and paid out with their statement: a liability,
    #: never revenue, and outside the VAT base.
    PASS_TO_PROVIDER = "pass_to_provider"


# --- errors ------------------------------------------------------------------


class AccountingNotSetUpError(ConflictError):
    code = "accounting_not_set_up"

    def __init__(self) -> None:
        super().__init__("This business's books are not set up yet. Set them up in Accounting.")


class BooksAlreadySetUpError(ConflictError):
    code = "books_already_set_up"

    def __init__(self) -> None:
        super().__init__("This business's books are already set up.")


class PeriodLockedError(ConflictError):
    code = "period_locked"

    def __init__(self, lock_date: date) -> None:
        super().__init__(
            f"The books are closed through {lock_date.isoformat()}. "
            "Date the entry after that, or ask the owner to reopen the period."
        )
        self.lock_date = lock_date


class UnbalancedEntryError(ValidationDomainError):
    code = "unbalanced_entry"

    def __init__(self, debit: Decimal, credit: Decimal) -> None:
        super().__init__(
            f"Debits ({debit}) and credits ({credit}) must be equal and more than zero."
        )


class InvalidJournalLineError(ValidationDomainError):
    code = "invalid_journal_line"


class SystemAccountProtectedError(ConflictError):
    code = "system_account_protected"

    def __init__(self) -> None:
        super().__init__(
            "This account is used by Nuvyra's automatic entries. You can rename it, "
            "but not change its type or turn it off."
        )


class AccountInactiveError(ConflictError):
    code = "account_inactive"

    def __init__(self, code: str) -> None:
        super().__init__(f"Account {code} is turned off. Turn it on, or post to another account.")


class EntryNotReversibleError(ConflictError):
    code = "entry_not_reversible"

    def __init__(self) -> None:
        super().__init__(
            "Only manual and opening-balance entries can be reversed by hand. Correct an "
            "automatic entry through its document: a credit note, or voiding the expense."
        )


class EntryAlreadyReversedError(ConflictError):
    code = "entry_already_reversed"

    def __init__(self) -> None:
        super().__init__("This entry has already been reversed.")


class InvalidVatNumberError(ValidationDomainError):
    code = "invalid_vat_number"

    def __init__(self) -> None:
        super().__init__("A Saudi VAT number is 15 digits and starts and ends with 3.")


class InvalidLockDateError(ValidationDomainError):
    code = "invalid_lock_date"


class OpeningBalancesAlreadyPostedError(ConflictError):
    code = "opening_balances_already_posted"

    def __init__(self) -> None:
        super().__init__(
            "Opening balances are already posted. Reverse that entry first to post new ones."
        )


# --- settings ----------------------------------------------------------------


def validate_vat_number(value: str) -> str:
    """ZATCA's VAT registration number: 15 digits, first and last are 3."""
    value = value.strip()
    if len(value) != 15 or not value.isdigit() or value[0] != "3" or value[-1] != "3":
        raise InvalidVatNumberError()
    return value


#: The currency of the books. ZATCA invoices and the SOCPA chart are in riyals.
BOOKS_CURRENCY = "SAR"
#: The day boundary used until the business has a branch to take it from.
BOOKS_TIMEZONE = "Asia/Riyadh"


@dataclass
class AccountingSettings:
    """One business's books: who the seller is for tax, and what is locked.

    Its existence is what "the books are set up" means. Until a business has
    one, every automatic posting skips it, so accounting is opt-in.

    It stores only what the rest of Nuvyra does not already know. The
    business's name, its branches' timezone and the currency come from the
    catalog (`AccountingService.find_settings` fills them in), so renaming the
    business or moving a branch never leaves the books with a stale copy.
    """

    id: UUID
    tenant_id: UUID
    business_id: UUID
    books_start_date: date
    #: The registered name, when it differs from the business's trading name.
    #: Blank means the business's own name is the seller on invoices.
    legal_name_en: str | None = None
    legal_name_ar: str | None = None
    fiscal_year_start_month: int = 1
    cr_number: str | None = None
    vat_registered: bool = False
    vat_number: str | None = None
    vat_effective_from: date | None = None
    vat_filing_frequency: VatFilingFrequency = VatFilingFrequency.QUARTERLY
    #: The seller's national address, which ZATCA's Phase 2 invoice requires.
    building_number: str | None = None
    street: str | None = None
    district: str | None = None
    city: str | None = None
    postal_code: str | None = None
    additional_number: str | None = None
    invoice_prefix: str = "INV"
    credit_note_prefix: str = "CN"
    #: The last day of the closed period. Nothing may be posted on or before it.
    lock_date: date | None = None
    tips_policy: TipsPolicy = TipsPolicy.PASS_TO_PROVIDER
    #: The largest discount, as a percent of the price, the front desk may give
    #: without a manager.
    staff_discount_limit_pct: Decimal = Decimal("10.00")

    # --- read from the catalog, never stored -----------------------------------
    business_name_en: str = ""
    business_name_ar: str = ""
    #: The business's branches' timezone: what "today" and a posting date mean.
    timezone: str = BOOKS_TIMEZONE

    @property
    def currency(self) -> str:
        """The books are kept in riyals, like every price in the catalog."""
        return BOOKS_CURRENCY

    @property
    def seller_name_en(self) -> str:
        return self.legal_name_en or self.business_name_en

    @property
    def seller_name_ar(self) -> str:
        return self.legal_name_ar or self.business_name_ar

    def validate(self) -> None:
        if not 1 <= self.fiscal_year_start_month <= 12:
            raise ValidationDomainError("The fiscal year must start in a month from 1 to 12.")
        self.legal_name_en = (self.legal_name_en or "").strip() or None
        self.legal_name_ar = (self.legal_name_ar or "").strip() or None
        if not ZERO <= self.staff_discount_limit_pct <= Decimal(100):
            raise ValidationDomainError("The discount limit is a percent from 0 to 100.")
        if self.vat_registered:
            if not self.vat_number:
                raise InvalidVatNumberError()
            self.vat_number = validate_vat_number(self.vat_number)
            if self.vat_effective_from is None:
                raise ValidationDomainError("Say from which date the business is VAT registered.")
        elif self.vat_number:
            self.vat_number = validate_vat_number(self.vat_number)

    def vat_applies_on(self, day: date) -> bool:
        """Whether a supply on `day` carries VAT."""
        return (
            self.vat_registered
            and self.vat_effective_from is not None
            and day >= self.vat_effective_from
        )

    def is_locked(self, day: date) -> bool:
        return self.lock_date is not None and day <= self.lock_date

    def first_open_day(self) -> date:
        return self.lock_date + timedelta(days=1) if self.lock_date else self.books_start_date

    def lock_through(self, day: date, *, today: date) -> None:
        """Closes the books through `day`. Moving the lock back is `reopen_to`."""
        if day > today:
            raise InvalidLockDateError("A period cannot be closed before it has ended.")
        if day < self.books_start_date:
            raise InvalidLockDateError("That date is before the books start.")
        if self.lock_date is not None and day <= self.lock_date:
            raise InvalidLockDateError(
                f"The books are already closed through {self.lock_date.isoformat()}."
            )
        self.lock_date = day

    def reopen_to(self, day: date | None) -> None:
        """Moves the lock back to `day`, or removes it."""
        if self.lock_date is None:
            raise InvalidLockDateError("No period is closed.")
        if day is not None and day >= self.lock_date:
            raise InvalidLockDateError("Reopening moves the lock to an earlier date.")
        self.lock_date = day

    def fiscal_year_start(self, day: date) -> date:
        """The first day of the fiscal year that contains `day`."""
        year = day.year if day.month >= self.fiscal_year_start_month else day.year - 1
        return date(year, self.fiscal_year_start_month, 1)


# --- chart of accounts -------------------------------------------------------


@dataclass
class Account:
    id: UUID
    tenant_id: UUID
    business_id: UUID
    code: str
    name_en: str
    name_ar: str
    group: AccountGroup
    #: Set on the accounts Nuvyra posts to automatically. Stable across renames:
    #: the posting rules find "output VAT" by key, never by name or code.
    system_key: str | None = None
    #: Cash and bank: what the cash-flow statement counts.
    is_cash: bool = False
    is_active: bool = True
    description: str | None = None

    @property
    def account_type(self) -> AccountType:
        return self.group.account_type

    @property
    def is_system(self) -> bool:
        return self.system_key is not None

    def rename(self, *, name_en: str, name_ar: str) -> None:
        if not name_en.strip() or not name_ar.strip():
            raise ValidationDomainError("An account needs a name in English and Arabic.")
        self.name_en, self.name_ar = name_en.strip(), name_ar.strip()

    def change_group(self, group: AccountGroup, *, has_entries: bool) -> None:
        if group is self.group:
            return
        if self.is_system:
            raise SystemAccountProtectedError()
        if has_entries and group.account_type is not self.group.account_type:
            raise ConflictError(
                "An account with entries can move between groups of the same type only."
            )
        self.group = group

    def set_active(self, active: bool) -> None:
        if not active and self.is_system:
            raise SystemAccountProtectedError()
        self.is_active = active


def validate_account_code(code: str) -> str:
    code = code.strip()
    if not code or len(code) > 16 or not all(ch.isalnum() or ch in "-." for ch in code):
        raise ValidationDomainError("An account code is up to 16 letters, digits, dots or dashes.")
    return code


# --- journal -----------------------------------------------------------------


@dataclass(frozen=True)
class JournalLine:
    account_id: UUID
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    memo: str | None = None
    location_id: UUID | None = None
    provider_id: UUID | None = None
    supplier_id: UUID | None = None
    customer_id: UUID | None = None
    tax_code: TaxCode | None = None
    tax_role: TaxRole | None = None

    def __post_init__(self) -> None:
        if self.debit < 0 or self.credit < 0:
            raise InvalidJournalLineError("A line's debit and credit cannot be negative.")
        if (self.debit > 0) == (self.credit > 0):
            raise InvalidJournalLineError("Each line is a debit or a credit, not both or neither.")
        if to_fils(self.debit) != self.debit or to_fils(self.credit) != self.credit:
            raise InvalidJournalLineError("Amounts are in riyals and halalas: two decimals.")
        if (self.tax_role is None) != (self.tax_code is None):
            raise InvalidJournalLineError("A taxed line names both its tax code and its role.")

    @property
    def signed(self) -> Decimal:
        """Debit positive, credit negative."""
        return self.debit - self.credit

    def swapped(self) -> "JournalLine":
        return replace(self, debit=self.credit, credit=self.debit)


@dataclass
class JournalEntry:
    """A balanced set of lines, posted once and never edited.

    A correction is a reversal entry that swaps every line's debit and credit.
    """

    id: UUID
    tenant_id: UUID
    business_id: UUID
    posting_date: date
    source_type: SourceType
    source_id: UUID
    kind: str
    lines: list[JournalLine]
    memo: str | None = None
    currency: str = "SAR"
    #: The date of the fact behind the entry. It differs from `posting_date`
    #: only when that fell inside a closed period and the entry moved forward.
    source_date: date | None = None
    cash_flow_activity: CashFlowActivity = CashFlowActivity.OPERATING
    reverses_entry_id: UUID | None = None
    location_id: UUID | None = None
    created_by: UUID | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        if self.source_date is None:
            self.source_date = self.posting_date
        if len(self.lines) < 2:
            raise UnbalancedEntryError(self.total_debit, self.total_credit)
        if self.total_debit != self.total_credit or self.total_debit == 0:
            raise UnbalancedEntryError(self.total_debit, self.total_credit)
        if not self.kind or len(self.kind) > 64:
            raise ValidationDomainError("An entry's kind is a short name, up to 64 characters.")

    @property
    def total_debit(self) -> Decimal:
        return sum((line.debit for line in self.lines), ZERO)

    @property
    def total_credit(self) -> Decimal:
        return sum((line.credit for line in self.lines), ZERO)

    @property
    def is_reversal(self) -> bool:
        return self.reverses_entry_id is not None

    def reversal(
        self, *, id: UUID, posting_date: date, created_by: UUID | None, memo: str | None = None
    ) -> "JournalEntry":
        if self.source_type not in HAND_REVERSIBLE:
            raise EntryNotReversibleError()
        return self.counter_entry(
            id=id, posting_date=posting_date, created_by=created_by, memo=memo
        )

    def counter_entry(
        self, *, id: UUID, posting_date: date, created_by: UUID | None, memo: str | None = None
    ) -> "JournalEntry":
        """The entry that cancels this one exactly. Its identity is
        `(reversal, this entry's id, "reversal")`, so an entry is reversed once."""
        if self.is_reversal:
            raise EntryNotReversibleError()
        return JournalEntry(
            id=id,
            tenant_id=self.tenant_id,
            business_id=self.business_id,
            posting_date=posting_date,
            source_type=SourceType.REVERSAL,
            source_id=self.id,
            kind="reversal",
            lines=[line.swapped() for line in self.lines],
            memo=memo or f"Reversal of {self.memo or self.kind}",
            currency=self.currency,
            cash_flow_activity=self.cash_flow_activity,
            reverses_entry_id=self.id,
            location_id=self.location_id,
            created_by=created_by,
        )


def resolve_posting_date(settings: AccountingSettings, day: date, *, manual: bool) -> date:
    """Where an entry dated `day` lands.

    A person posting into a closed period is refused. An automatic posting —
    a refund that arrives after the month was closed — cannot be refused, so it
    moves to the first open day and keeps its real date as `source_date`.
    """
    if not settings.is_locked(day):
        return day
    if manual:
        assert settings.lock_date is not None
        raise PeriodLockedError(settings.lock_date)
    return settings.first_open_day()


def balancing_line(lines: list[JournalLine], account_id: UUID) -> JournalLine | None:
    """The line that makes `lines` balance, posted to `account_id`, or None."""
    net = sum((line.signed for line in lines), ZERO)
    if net == 0:
        return None
    return JournalLine(
        account_id=account_id,
        debit=-net if net < 0 else ZERO,
        credit=net if net > 0 else ZERO,
        memo="Opening balance equity",
    )


@dataclass(frozen=True)
class Leg:
    """One line of an entry still to be posted, naming its account by system
    key (what the automatic rules use) or by id (what a person picks)."""

    debit: Decimal = ZERO
    credit: Decimal = ZERO
    key: str | None = None
    account_id: UUID | None = None
    memo: str | None = None
    location_id: UUID | None = None
    provider_id: UUID | None = None
    supplier_id: UUID | None = None
    customer_id: UUID | None = None
    tax_code: TaxCode | None = None
    tax_role: TaxRole | None = None


# --- VAT arithmetic ----------------------------------------------------------


@dataclass(frozen=True)
class VatSplit:
    """A VAT-inclusive amount split into what VAT is charged on, and the VAT."""

    gross: Decimal
    net: Decimal
    vat: Decimal


def split_inclusive(gross: Decimal, *, rate: Decimal = VAT_RATE) -> VatSplit:
    """Splits a price that includes VAT. The parts always add up to the gross:
    VAT is what is left after the net is rounded, never rounded on its own."""
    if gross < 0:
        raise ValidationDomainError("An amount cannot be negative.")
    net = to_fils(gross / (Decimal(1) + rate))
    return VatSplit(gross=to_fils(gross), net=net, vat=to_fils(gross) - net)


__all__ = [
    "FILS",
    "HAND_REVERSIBLE",
    "VAT_MANDATORY_THRESHOLD",
    "VAT_RATE",
    "VAT_VOLUNTARY_THRESHOLD",
    "ZERO",
    "Account",
    "AccountGroup",
    "AccountInactiveError",
    "AccountType",
    "AccountingNotSetUpError",
    "AccountingSettings",
    "BooksAlreadySetUpError",
    "CashFlowActivity",
    "EntryAlreadyReversedError",
    "EntryNotReversibleError",
    "InvalidJournalLineError",
    "InvalidLockDateError",
    "InvalidVatNumberError",
    "JournalEntry",
    "JournalLine",
    "Leg",
    "OpeningBalancesAlreadyPostedError",
    "PeriodLockedError",
    "SourceType",
    "SystemAccountProtectedError",
    "TaxCode",
    "TaxRole",
    "TipsPolicy",
    "UnbalancedEntryError",
    "VatFilingFrequency",
    "VatSplit",
    "balancing_line",
    "resolve_posting_date",
    "split_inclusive",
    "to_fils",
    "validate_account_code",
    "validate_vat_number",
]
