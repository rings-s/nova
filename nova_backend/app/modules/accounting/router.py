"""accounting · DELIVERY layer — HTTP.

Layer rule: schemas, service, dependencies. No business rules here.

Every route demands a role permission read from this tenant's memberships
(`RequirePermission`): reading the books is `view_financials`, keeping them is
`manage_bookkeeping`, and closing a period is the owner's `close_books`. A
business's routes sit under `/businesses/{business_id}`; an account or an entry
is addressed by its own id, which the tenant-scoped repository resolves.
"""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import get_db_session
from app.core.idempotency import IdempotencyGuard, idempotency_guard
from app.core.schemas import Page
from app.core.security import Principal
from app.core.throttling import write_rate_limit
from app.modules.accounting.commission_service import CommissionService, ProviderStatement, RuleIn
from app.modules.accounting.commissions import CommissionBasis
from app.modules.accounting.dependencies import (
    get_accounting_service,
    get_commission_service,
    get_expense_service,
    get_report_service,
    get_sales_service,
    get_vat_service,
)
from app.modules.accounting.domain import (
    VAT_MANDATORY_THRESHOLD,
    VAT_VOLUNTARY_THRESHOLD,
    Account,
    AccountingSettings,
    SourceType,
)
from app.modules.accounting.exceptions import ReceiptTooLargeError
from app.modules.accounting.expense_service import ExpenseService, ExpenseView
from app.modules.accounting.expenses import (
    Expense,
    RecurrenceFrequency,
    RecurringExpense,
    Supplier,
)
from app.modules.accounting.invoicing import (
    DocumentType,
    DrawerMovementKind,
    TaxInvoice,
    Tender,
    TenderIn,
)
from app.modules.accounting.report_service import ReportService
from app.modules.accounting.reports import (
    balance_sheet_csv,
    cash_flow_csv,
    general_ledger_csv,
    profit_and_loss_csv,
    trial_balance_csv,
)
from app.modules.accounting.sales_service import (
    CheckoutResult,
    DrawerView,
    InvoiceView,
    SalesService,
    TipIn,
    WalkInItem,
)
from app.modules.accounting.schemas import (
    AccountOut,
    BalanceSheetOut,
    BooksStatusOut,
    CashFlowOut,
    CheckoutOut,
    CheckoutQuoteOut,
    CheckoutRequest,
    CloseDrawerRequest,
    ClosePeriodRequest,
    CommissionAccrualOut,
    CommissionRuleOut,
    CreateAccountRequest,
    CreditNoteRequest,
    DrawerMovementOut,
    DrawerMovementRequest,
    DrawerOut,
    ExpenseCategoryOut,
    ExpenseDetailOut,
    ExpenseOut,
    ExpensePaymentOut,
    ExpenseReceiptOut,
    ExpenseRequest,
    ExpensesByCategoryOut,
    FileVatReturnRequest,
    GeneralLedgerOut,
    InvoiceLineOut,
    InvoiceViewOut,
    JournalEntryOut,
    JournalLineOut,
    LedgerLineOut,
    ManualEntryRequest,
    OpenDrawerRequest,
    OpeningBalancesRequest,
    PayExpenseRequest,
    PayProviderRequest,
    PayVatRequest,
    PeriodCloseOut,
    ProfitAndLossOut,
    ProviderCommissionTotalOut,
    ProviderPayoutOut,
    ProviderStatementOut,
    RecurringExpenseOut,
    RecurringExpenseRequest,
    ReopenPeriodRequest,
    ReverseEntryRequest,
    SalePaymentOut,
    SalesDocumentOut,
    SalesSummaryOut,
    SaleTipOut,
    SellerOut,
    SetCommissionRulesRequest,
    SettingsOut,
    SetUpBooksRequest,
    SupplierOut,
    SupplierRequest,
    TakePaymentRequest,
    TenderRequest,
    TipRequest,
    TrialBalanceOut,
    UpdateAccountRequest,
    UpdateRecurringExpenseRequest,
    UpdateSettingsRequest,
    UpdateSupplierRequest,
    VatBoxOut,
    VatReturnOut,
    VatReturnPreviewOut,
    VatThresholdOut,
    VoidExpenseRequest,
    WalkInSaleRequest,
)
from app.modules.accounting.service import AccountingService, EntryView, Leg, local_today
from app.modules.accounting.vat import VatReturnFigures
from app.modules.accounting.vat_service import VatService
from app.modules.identity.dependencies import RequirePermission, get_membership_service
from app.modules.identity.domain import StaffPermission
from app.modules.identity.exceptions import InsufficientRoleError
from app.modules.identity.service import MembershipService

router = APIRouter(prefix="/tenants/{tenant_id}/accounting", tags=["accounting"])

_VIEW = RequirePermission(StaffPermission.VIEW_FINANCIALS)
_KEEP = RequirePermission(StaffPermission.MANAGE_BOOKKEEPING)
_CLOSE = RequirePermission(StaffPermission.CLOSE_BOOKS)

Viewer = Annotated[Principal, Depends(_VIEW)]
Keeper = Annotated[Principal, Depends(_KEEP)]
Closer = Annotated[Principal, Depends(_CLOSE)]
Books = Annotated[AccountingService, Depends(get_accounting_service)]
Reports = Annotated[ReportService, Depends(get_report_service)]
Session = Annotated[AsyncSession, Depends(get_db_session)]
Locale = Annotated[Literal["en", "ar"], Query(description="Language of account names in the CSV.")]


def _settings_out(settings: AccountingSettings) -> SettingsOut:
    return SettingsOut.model_validate(settings)


def _account_out(account: Account) -> AccountOut:
    return AccountOut(
        id=account.id,
        business_id=account.business_id,
        code=account.code,
        name_en=account.name_en,
        name_ar=account.name_ar,
        group=account.group,
        account_type=account.account_type,
        system_key=account.system_key,
        is_system=account.is_system,
        is_cash=account.is_cash,
        is_active=account.is_active,
        description=account.description,
    )


def _entry_out(view: EntryView) -> JournalEntryOut:
    entry = view.entry
    return JournalEntryOut(
        id=entry.id,
        business_id=entry.business_id,
        posting_date=entry.posting_date,
        source_date=entry.source_date,
        source_type=entry.source_type,
        source_id=entry.source_id,
        kind=entry.kind,
        memo=entry.memo,
        currency=entry.currency,
        cash_flow_activity=entry.cash_flow_activity,
        reverses_entry_id=entry.reverses_entry_id,
        reversed=view.reversed,
        total=entry.total_debit,
        created_by=entry.created_by,
        created_at=entry.created_at,
        lines=[JournalLineOut.model_validate(line) for line in entry.lines],
    )


def _csv(content: bytes, name: str) -> Response:
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'},
    )


# --- setup and settings ----------------------------------------------------------


@router.post(
    "/businesses/{business_id}/setup",
    response_model=SettingsOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(write_rate_limit)],
)
async def set_up_books(
    business_id: UUID,
    payload: SetUpBooksRequest,
    principal: Keeper,
    books: Books,
    session: Session,
) -> SettingsOut:
    """Opens a business's books: its legal and VAT identity, the date the books
    start, and the standard Saudi chart of accounts.

    Until a business is set up, nothing is posted for it automatically. A
    second call answers 409 `books_already_set_up`; a VAT registration needs a
    valid 15-digit number (422 `invalid_vat_number`) and the date it took effect."""
    fields = payload.model_dump(exclude_none=True)
    settings = await books.setup(business_id, fields=fields, actor_id=principal.subject_id)
    await session.commit()
    return _settings_out(settings)


@router.get("/businesses/{business_id}/settings", response_model=SettingsOut)
async def get_books_settings(business_id: UUID, _: Viewer, books: Books) -> SettingsOut:
    """The business's accounting settings, including the date the books are
    closed through (`lock_date`). 409 `accounting_not_set_up` until set up."""
    return _settings_out(await books.get_settings(business_id))


@router.patch(
    "/businesses/{business_id}/settings",
    response_model=SettingsOut,
    dependencies=[Depends(write_rate_limit)],
)
async def update_books_settings(
    business_id: UUID,
    payload: UpdateSettingsRequest,
    _: Keeper,
    books: Books,
    session: Session,
) -> SettingsOut:
    """Changes the legal and VAT details, numbering prefixes or the front desk's
    discount limit. The lock date is changed by closing or reopening a period,
    and the start date only while no entry is posted."""
    settings = await books.update_settings(
        business_id, changes=payload.model_dump(exclude_unset=True)
    )
    await session.commit()
    return _settings_out(settings)


# --- chart of accounts ---------------------------------------------------------


@router.get("/businesses/{business_id}/accounts", response_model=Page[AccountOut])
async def list_accounts(
    business_id: UUID,
    _: Viewer,
    books: Books,
    include_inactive: bool = True,
) -> Page[AccountOut]:
    """The chart of accounts, by code. System accounts (`is_system`) are the ones
    Nuvyra posts to automatically; they can be renamed but not turned off."""
    accounts = await books.list_accounts(business_id, include_inactive=include_inactive)
    return Page(items=[_account_out(a) for a in accounts], total=len(accounts))


@router.post(
    "/businesses/{business_id}/accounts",
    response_model=AccountOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(write_rate_limit)],
)
async def create_account(
    business_id: UUID,
    payload: CreateAccountRequest,
    _: Keeper,
    books: Books,
    session: Session,
) -> AccountOut:
    """Adds an account to the chart, such as a second bank account or a new
    expense category. 409 `duplicate_account_code` when the code is taken."""
    account = await books.create_account(business_id, **payload.model_dump())
    await session.commit()
    return _account_out(account)


@router.patch(
    "/accounts/{account_id}",
    response_model=AccountOut,
    dependencies=[Depends(write_rate_limit)],
)
async def update_account(
    account_id: UUID,
    payload: UpdateAccountRequest,
    _: Keeper,
    books: Books,
    session: Session,
) -> AccountOut:
    """Renames, renumbers, regroups or turns off an account. A system account
    keeps its code and group and stays on (409 `system_account_protected`)."""
    account = await books.update_account(account_id, changes=payload.model_dump(exclude_unset=True))
    await session.commit()
    return _account_out(account)


# --- journal ---------------------------------------------------------------------


@router.get("/businesses/{business_id}/journal-entries", response_model=Page[JournalEntryOut])
async def list_journal_entries(
    business_id: UUID,
    _: Viewer,
    books: Books,
    date_from: date | None = None,
    date_to: date | None = None,
    source_type: SourceType | None = None,
    account_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[JournalEntryOut]:
    """The journal, newest first, filtered by date, source or account."""
    views = await books.list_entries(
        business_id,
        date_from=date_from,
        date_to=date_to,
        source_type=source_type,
        account_id=account_id,
        limit=limit,
        offset=offset,
    )
    return Page(items=[_entry_out(v) for v in views])


@router.get("/journal-entries/{entry_id}", response_model=JournalEntryOut)
async def get_journal_entry(entry_id: UUID, _: Viewer, books: Books) -> JournalEntryOut:
    """One entry and its lines."""
    return _entry_out(await books.view_entry(entry_id))


@router.post(
    "/businesses/{business_id}/journal-entries",
    response_model=JournalEntryOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(write_rate_limit)],
)
async def post_journal_entry(
    business_id: UUID,
    payload: ManualEntryRequest,
    principal: Keeper,
    books: Books,
    session: Session,
    guard: Annotated[
        IdempotencyGuard, Depends(idempotency_guard("POST /accounting/journal-entries"))
    ],
) -> object:
    """Posts a manual journal entry: debits must equal credits (422
    `unbalanced_entry`), and its date must be after the closed period (409
    `period_locked`). Send an `Idempotency-Key` so a retry posts once."""
    replay = await guard.begin({**payload.model_dump(mode="json"), "business_id": str(business_id)})
    if replay is not None:
        return replay
    entry = await books.post_manual(
        business_id,
        on=payload.posting_date,
        memo=payload.memo,
        activity=payload.cash_flow_activity,
        legs=[Leg(**line.model_dump()) for line in payload.lines],
        actor_id=principal.subject_id,
    )
    out = _entry_out(EntryView(entry, reversed=False))
    await guard.complete(status_code=status.HTTP_201_CREATED, body=out.model_dump(mode="json"))
    await session.commit()
    return out


@router.post(
    "/journal-entries/{entry_id}/reverse",
    response_model=JournalEntryOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(write_rate_limit)],
)
async def reverse_journal_entry(
    entry_id: UUID,
    payload: ReverseEntryRequest,
    principal: Keeper,
    books: Books,
    session: Session,
) -> JournalEntryOut:
    """Cancels a manual or opening-balance entry with an exact mirror image. An
    automatic entry is corrected through its document instead (409
    `entry_not_reversible`), and an entry is reversed once (409
    `entry_already_reversed`)."""
    entry = await books.reverse(
        entry_id, on=payload.posting_date, memo=payload.memo, actor_id=principal.subject_id
    )
    await session.commit()
    return _entry_out(EntryView(entry, reversed=False))


@router.post(
    "/businesses/{business_id}/opening-balances",
    response_model=JournalEntryOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(write_rate_limit)],
)
async def post_opening_balances(
    business_id: UUID,
    payload: OpeningBalancesRequest,
    principal: Keeper,
    books: Books,
    session: Session,
    guard: Annotated[
        IdempotencyGuard, Depends(idempotency_guard("POST /accounting/opening-balances"))
    ],
) -> object:
    """Posts what the business owned and owed on the books' start date. The
    difference goes to opening balance equity. Posted once (409
    `opening_balances_already_posted`); reverse it to post new figures."""
    replay = await guard.begin({**payload.model_dump(mode="json"), "business_id": str(business_id)})
    if replay is not None:
        return replay
    entry = await books.post_opening_balances(
        business_id,
        legs=[Leg(**line.model_dump()) for line in payload.lines],
        actor_id=principal.subject_id,
    )
    out = _entry_out(EntryView(entry, reversed=False))
    await guard.complete(status_code=status.HTTP_201_CREATED, body=out.model_dump(mode="json"))
    await session.commit()
    return out


# --- periods ---------------------------------------------------------------------


@router.get("/businesses/{business_id}/periods", response_model=Page[PeriodCloseOut])
async def list_period_closes(business_id: UUID, _: Viewer, books: Books) -> Page[PeriodCloseOut]:
    """Every time the books were closed, newest first, with the trial balance
    totals at the time and any reopening."""
    closes = await books.list_period_closes(business_id)
    return Page(items=[PeriodCloseOut.model_validate(c) for c in closes])


@router.post(
    "/businesses/{business_id}/periods/close",
    response_model=PeriodCloseOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(write_rate_limit)],
)
async def close_period(
    business_id: UUID,
    payload: ClosePeriodRequest,
    principal: Closer,
    books: Books,
    session: Session,
) -> PeriodCloseOut:
    """Locks the books through a date: nothing can be posted on or before it.
    Owner only. The day must have ended and be after any earlier lock (422
    `invalid_lock_date`)."""
    record = await books.close_period(
        business_id, through=payload.through, actor_id=principal.subject_id
    )
    out = PeriodCloseOut.model_validate(record)
    await session.commit()
    return out


@router.post(
    "/businesses/{business_id}/periods/reopen",
    response_model=SettingsOut,
    dependencies=[Depends(write_rate_limit)],
)
async def reopen_period(
    business_id: UUID,
    payload: ReopenPeriodRequest,
    principal: Closer,
    books: Books,
    session: Session,
) -> SettingsOut:
    """Moves the lock back to an earlier date, or removes it, with a reason that
    is kept on every close it undoes. Owner only."""
    settings = await books.reopen_period(
        business_id, to=payload.to, reason=payload.reason, actor_id=principal.subject_id
    )
    await session.commit()
    return _settings_out(settings)


# --- reports ---------------------------------------------------------------------


async def _today(books: AccountingService, business_id: UUID) -> date:
    return local_today(await books.get_settings(business_id))


@router.get("/businesses/{business_id}/reports/trial-balance", response_model=TrialBalanceOut)
async def trial_balance_report(
    business_id: UUID, _: Viewer, books: Books, reports: Reports, as_of: date | None = None
) -> TrialBalanceOut:
    """Every account's balance on a date, in debit and credit columns that must total the same."""
    report = await reports.trial_balance(
        business_id, as_of=as_of or await _today(books, business_id)
    )
    return TrialBalanceOut.model_validate(report)


@router.get("/businesses/{business_id}/reports/trial-balance/export")
async def export_trial_balance(
    business_id: UUID,
    _: Viewer,
    books: Books,
    reports: Reports,
    as_of: date | None = None,
    locale: Locale = "en",
) -> Response:
    """The trial balance as CSV (UTF-8 with a byte-order mark, for Excel)."""
    report = await reports.trial_balance(
        business_id, as_of=as_of or await _today(books, business_id)
    )
    return _csv(trial_balance_csv(report, locale=locale), f"trial-balance-{report.as_of}")


@router.get("/businesses/{business_id}/reports/profit-and-loss", response_model=ProfitAndLossOut)
async def profit_and_loss_report(
    business_id: UUID,
    _: Viewer,
    reports: Reports,
    date_from: date,
    date_to: date,
    location_id: UUID | None = None,
) -> ProfitAndLossOut:
    """Revenue net of VAT and discounts, less the cost of services and expenses,
    over a period; one branch with `location_id`. At most three years."""
    report = await reports.profit_and_loss(
        business_id, date_from=date_from, date_to=date_to, location_id=location_id
    )
    return ProfitAndLossOut.model_validate(report)


@router.get("/businesses/{business_id}/reports/profit-and-loss/export")
async def export_profit_and_loss(
    business_id: UUID,
    _: Viewer,
    reports: Reports,
    date_from: date,
    date_to: date,
    location_id: UUID | None = None,
    locale: Locale = "en",
) -> Response:
    """The profit and loss statement as CSV."""
    report = await reports.profit_and_loss(
        business_id, date_from=date_from, date_to=date_to, location_id=location_id
    )
    return _csv(
        profit_and_loss_csv(report, locale=locale), f"profit-and-loss-{date_from}-{date_to}"
    )


@router.get("/businesses/{business_id}/reports/balance-sheet", response_model=BalanceSheetOut)
async def balance_sheet_report(
    business_id: UUID, _: Viewer, books: Books, reports: Reports, as_of: date | None = None
) -> BalanceSheetOut:
    """What the business owns, owes, and the owner's stake, on a date. This
    year's profit is computed, not posted; `balanced` must be true."""
    report = await reports.balance_sheet(
        business_id, as_of=as_of or await _today(books, business_id)
    )
    return BalanceSheetOut.model_validate(report)


@router.get("/businesses/{business_id}/reports/balance-sheet/export")
async def export_balance_sheet(
    business_id: UUID,
    _: Viewer,
    books: Books,
    reports: Reports,
    as_of: date | None = None,
    locale: Locale = "en",
) -> Response:
    """The balance sheet as CSV."""
    report = await reports.balance_sheet(
        business_id, as_of=as_of or await _today(books, business_id)
    )
    return _csv(balance_sheet_csv(report, locale=locale), f"balance-sheet-{report.as_of}")


@router.get("/businesses/{business_id}/reports/cash-flow", response_model=CashFlowOut)
async def cash_flow_report(
    business_id: UUID, _: Viewer, reports: Reports, date_from: date, date_to: date
) -> CashFlowOut:
    """Cash in and out of the cash and bank accounts over a period, by activity
    (direct method), from opening to closing cash."""
    report = await reports.cash_flow(business_id, date_from=date_from, date_to=date_to)
    return CashFlowOut.model_validate(report)


@router.get("/businesses/{business_id}/reports/cash-flow/export")
async def export_cash_flow(
    business_id: UUID,
    _: Viewer,
    reports: Reports,
    date_from: date,
    date_to: date,
    locale: Locale = "en",
) -> Response:
    """The cash flow statement as CSV."""
    report = await reports.cash_flow(business_id, date_from=date_from, date_to=date_to)
    return _csv(cash_flow_csv(report, locale=locale), f"cash-flow-{date_from}-{date_to}")


@router.get("/businesses/{business_id}/reports/general-ledger", response_model=GeneralLedgerOut)
async def general_ledger_report(
    business_id: UUID,
    _: Viewer,
    reports: Reports,
    account_id: UUID,
    date_from: date,
    date_to: date,
) -> GeneralLedgerOut:
    """One account's lines over a period with a running balance. Up to 2,000
    lines (`truncated` beyond that; the CSV has them all)."""
    page = await reports.general_ledger(
        business_id, account_id, date_from=date_from, date_to=date_to
    )
    ledger = page.ledger
    return GeneralLedgerOut(
        account=_account_out(ledger.account),
        date_from=ledger.date_from,
        date_to=ledger.date_to,
        opening_balance=ledger.opening_balance,
        lines=[LedgerLineOut.model_validate(line) for line in ledger.lines],
        closing_balance=ledger.closing_balance,
        truncated=page.truncated,
    )


@router.get("/businesses/{business_id}/reports/general-ledger/export")
async def export_general_ledger(
    business_id: UUID,
    _: Viewer,
    reports: Reports,
    account_id: UUID,
    date_from: date,
    date_to: date,
    locale: Locale = "en",
) -> Response:
    """One account's general ledger as CSV, every line."""
    page = await reports.general_ledger(
        business_id, account_id, date_from=date_from, date_to=date_to, limit=None
    )
    return _csv(
        general_ledger_csv(page.ledger, locale=locale),
        f"general-ledger-{page.ledger.account.code}-{date_from}-{date_to}",
    )


# --- sales at the counter (TAKE_PAYMENTS) ----------------------------------------

_TAKE = RequirePermission(StaffPermission.TAKE_PAYMENTS)
_REFUND = RequirePermission(StaffPermission.REFUND_PAYMENTS)
Cashier = Annotated[Principal, Depends(_TAKE)]
Refunder = Annotated[Principal, Depends(_REFUND)]
Sales = Annotated[SalesService, Depends(get_sales_service)]
Members = Annotated[MembershipService, Depends(get_membership_service)]


async def _may_exceed_discount_limit(members: MembershipService, principal: Principal) -> bool:
    """A manager or the owner may give any discount; the front desk up to the limit."""
    try:
        await members.require_permission(principal, StaffPermission.MANAGE_BOOKKEEPING)
    except InsufficientRoleError:
        return False
    return True


def _document_out(document: TaxInvoice) -> SalesDocumentOut:
    return SalesDocumentOut(
        id=document.id,
        business_id=document.business_id,
        doc_type=str(document.doc_type),
        is_simplified_tax_invoice=document.is_simplified_tax_invoice,
        number=document.number,
        icv=document.icv,
        uuid=document.uuid,
        issued_at=document.issued_at,
        issue_date=document.issue_date,
        seller=SellerOut.model_validate(document.seller),
        lines=[InvoiceLineOut.model_validate(line) for line in document.lines],
        subtotal=document.subtotal,
        discount_total=document.discount_total,
        vat_total=document.vat_total,
        total=document.total,
        currency=document.currency,
        qr=document.qr,
        invoice_hash=document.invoice_hash,
        previous_invoice_hash=document.previous_invoice_hash,
        location_id=document.location_id,
        booking_id=document.booking_id,
        customer_id=document.customer_id,
        customer_name=document.customer_name,
        original_invoice_id=document.original_invoice_id,
        credit_reason=document.credit_reason,
    )


def _view_out(view: InvoiceView) -> InvoiceViewOut:
    return InvoiceViewOut(
        document=_document_out(view.invoice),
        payments=[
            SalePaymentOut(
                id=p.id,
                invoice_id=p.invoice_id,
                tender=str(p.tender),
                kind=str(p.kind),
                amount=p.amount,
                reference=p.reference,
                received_at=p.received_at,
            )
            for p in view.payments
        ],
        tips=[
            SaleTipOut(id=t.id, provider_id=t.provider_id, tender=str(t.tender), amount=t.amount)
            for t in view.tips
        ],
        credit_notes=[_document_out(note) for note in view.credit_notes],
        paid=view.paid,
        refunded=view.refunded,
        credited=view.credited,
        tips_total=view.tips_total,
        balance=view.balance,
        outstanding=view.outstanding,
    )


def _checkout_out(result: CheckoutResult) -> CheckoutOut:
    return CheckoutOut(invoice=_view_out(result.view), change_due=result.change_due)


def _tenders(items: list[TenderRequest]) -> list[TenderIn]:
    return [TenderIn(Tender(t.tender), t.amount, t.reference) for t in items]


def _tips(items: list[TipRequest]) -> list[TipIn]:
    return [TipIn(t.amount, Tender(t.tender), t.provider_id) for t in items]


def _drawer_out(view: DrawerView) -> DrawerOut:
    session_ = view.session
    return DrawerOut(
        id=session_.id,
        location_id=session_.location_id,
        status=str(session_.status),
        opened_at=session_.opened_at,
        opened_by=session_.opened_by,
        opening_float=session_.opening_float,
        expected=session_.expected_amount
        if session_.expected_amount is not None
        else view.expected,
        counted_amount=session_.counted_amount,
        difference=session_.difference,
        closed_at=session_.closed_at,
        note=session_.note,
        totals=view.totals,
        movements=[
            DrawerMovementOut(
                id=m.id,
                kind=str(m.kind),
                amount=m.amount,
                account_id=m.account_id,
                memo=m.memo,
                moved_at=m.moved_at,
            )
            for m in view.movements
        ],
    )


@router.get("/businesses/{business_id}/books-status", response_model=BooksStatusOut)
async def books_status(business_id: UUID, _: Cashier, books: Books) -> BooksStatusOut:
    """Whether the counter can issue invoices here, and the front desk's
    discount limit. Readable by anyone who takes payment; no amounts."""
    settings = await books.find_settings(business_id)
    if settings is None:
        return BooksStatusOut(
            set_up=False, vat_registered=False, discount_limit_pct=None, lock_date=None
        )
    return BooksStatusOut(
        set_up=True,
        vat_registered=settings.vat_applies_on(local_today(settings)),
        discount_limit_pct=settings.staff_discount_limit_pct,
        lock_date=settings.lock_date,
    )


@router.get("/bookings/{booking_id}/checkout", response_model=CheckoutQuoteOut)
async def checkout_quote(booking_id: UUID, _: Cashier, sales: Sales) -> CheckoutQuoteOut:
    """What checking this booking out comes to: its line with VAT, any deposit
    paid online, and what is left to pay."""
    quote = await sales.checkout_quote(booking_id)
    return CheckoutQuoteOut(
        booking_id=quote.booking.id,
        status=str(quote.booking.status),
        lines=[InvoiceLineOut.model_validate(line) for line in quote.lines],
        vat_applies=quote.vat_applies,
        total=quote.total,
        deposits=quote.deposits,
        to_pay=quote.to_pay,
        discount=quote.booking.discount,
        discount_limit_pct=quote.discount_limit_pct,
        invoice_id=quote.invoice_id,
    )


@router.post(
    "/bookings/{booking_id}/checkout",
    response_model=CheckoutOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(write_rate_limit)],
)
async def check_out_booking(
    booking_id: UUID,
    payload: CheckoutRequest,
    principal: Cashier,
    members: Members,
    sales: Sales,
    session: Session,
    guard: Annotated[IdempotencyGuard, Depends(idempotency_guard("POST /accounting/checkout"))],
) -> object:
    """Ends the visit in one step: applies the discount, completes the booking,
    issues its tax invoice (ZATCA QR included when VAT registered), sets any
    online deposit against it, and records the cash, card and tips taken.

    Cash needs the branch's drawer open (409 `cash_drawer_not_open`); cash over
    what is owed comes back as `change_due`. A discount over the business's
    limit needs a manager (403 `discount_needs_manager`). Studio and Chain plans
    (403 `plan_feature_required`). Send an `Idempotency-Key`."""
    may_exceed = await _may_exceed_discount_limit(members, principal)
    replay = await guard.begin({**payload.model_dump(mode="json"), "booking_id": str(booking_id)})
    if replay is not None:
        return replay
    result = await sales.checkout(
        booking_id,
        discount=payload.discount,
        tenders=_tenders(payload.tenders),
        tips=_tips(payload.tips),
        actor_id=principal.subject_id,
        may_exceed_discount_limit=may_exceed,
    )
    out = _checkout_out(result)
    await guard.complete(status_code=status.HTTP_201_CREATED, body=out.model_dump(mode="json"))
    await session.commit()
    return out


@router.post(
    "/businesses/{business_id}/sales",
    response_model=CheckoutOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(write_rate_limit)],
)
async def sell_walk_in(
    business_id: UUID,
    payload: WalkInSaleRequest,
    principal: Cashier,
    members: Members,
    sales: Sales,
    session: Session,
    guard: Annotated[IdempotencyGuard, Depends(idempotency_guard("POST /accounting/sales"))],
) -> object:
    """A sale with no booking, such as a walk-in from the queue: services at
    their catalog prices, an invoice, and the payment. Send an `Idempotency-Key`."""
    may_exceed = await _may_exceed_discount_limit(members, principal)
    replay = await guard.begin({**payload.model_dump(mode="json"), "business_id": str(business_id)})
    if replay is not None:
        return replay
    result = await sales.sell(
        business_id,
        location_id=payload.location_id,
        items=[WalkInItem(**item.model_dump()) for item in payload.items],
        customer_id=payload.customer_id,
        customer_name=payload.customer_name,
        tenders=_tenders(payload.tenders),
        tips=_tips(payload.tips),
        actor_id=principal.subject_id,
        may_exceed_discount_limit=may_exceed,
    )
    out = _checkout_out(result)
    await guard.complete(status_code=status.HTTP_201_CREATED, body=out.model_dump(mode="json"))
    await session.commit()
    return out


@router.get("/businesses/{business_id}/invoices/unpaid", response_model=Page[InvoiceViewOut])
async def list_unpaid_invoices(business_id: UUID, _: Cashier, sales: Sales) -> Page[InvoiceViewOut]:
    """Invoices with something still to pay, newest first, for the counter."""
    views = await sales.unpaid(business_id)
    return Page(items=[_view_out(v) for v in views], total=len(views))


@router.get("/invoices/{document_id}", response_model=InvoiceViewOut)
async def get_sales_document(document_id: UUID, _: Cashier, sales: Sales) -> InvoiceViewOut:
    """One invoice or credit note, ready to print: its lines, VAT, QR payload,
    and what has been paid, credited and given back against it."""
    return _view_out(await sales.view(document_id))


@router.post(
    "/invoices/{document_id}/payments",
    response_model=CheckoutOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(write_rate_limit)],
)
async def take_invoice_payment(
    document_id: UUID,
    payload: TakePaymentRequest,
    principal: Cashier,
    sales: Sales,
    session: Session,
    guard: Annotated[
        IdempotencyGuard, Depends(idempotency_guard("POST /accounting/invoices/payments"))
    ],
) -> object:
    """Takes payment against an invoice issued earlier, such as one the nightly
    sweep raised for a visit nobody checked out. Send an `Idempotency-Key`."""
    replay = await guard.begin({**payload.model_dump(mode="json"), "document_id": str(document_id)})
    if replay is not None:
        return replay
    result = await sales.take_payment(
        document_id,
        tenders=_tenders(payload.tenders),
        tips=_tips(payload.tips),
        actor_id=principal.subject_id,
    )
    out = _checkout_out(result)
    await guard.complete(status_code=status.HTTP_201_CREATED, body=out.model_dump(mode="json"))
    await session.commit()
    return out


@router.post(
    "/invoices/{document_id}/credit-notes",
    response_model=InvoiceViewOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(write_rate_limit)],
)
async def issue_credit_note(
    document_id: UUID,
    payload: CreditNoteRequest,
    principal: Refunder,
    sales: Sales,
    session: Session,
    guard: Annotated[
        IdempotencyGuard, Depends(idempotency_guard("POST /accounting/invoices/credit-notes"))
    ],
) -> object:
    """Credits part or all of an invoice with a numbered credit note, and
    optionally hands the money back (`refund_tender`). An issued invoice is
    never edited. Online deposits are refunded from the payment itself, which
    issues its own credit note. Send an `Idempotency-Key`."""
    replay = await guard.begin({**payload.model_dump(mode="json"), "document_id": str(document_id)})
    if replay is not None:
        return replay
    view = await sales.issue_credit_note(
        document_id,
        amount=payload.amount,
        reason=payload.reason,
        refund_tender=Tender(payload.refund_tender) if payload.refund_tender else None,
        actor_id=principal.subject_id,
    )
    out = _view_out(view)
    await guard.complete(status_code=status.HTTP_201_CREATED, body=out.model_dump(mode="json"))
    await session.commit()
    return out


@router.get("/businesses/{business_id}/invoices", response_model=Page[SalesDocumentOut])
async def list_sales_documents(
    business_id: UUID,
    _: Viewer,
    sales: Sales,
    date_from: date | None = None,
    date_to: date | None = None,
    doc_type: Literal["invoice", "credit_note"] | None = None,
    location_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[SalesDocumentOut]:
    """Every invoice and credit note, newest number first."""
    documents = await sales.list_documents(
        business_id,
        date_from=date_from,
        date_to=date_to,
        doc_type=DocumentType(doc_type) if doc_type else None,
        location_id=location_id,
        limit=limit,
        offset=offset,
    )
    return Page(items=[_document_out(d) for d in documents])


@router.get("/businesses/{business_id}/reports/sales-summary", response_model=SalesSummaryOut)
async def sales_summary_report(
    business_id: UUID, _: Viewer, sales: Sales, date_from: date, date_to: date
) -> SalesSummaryOut:
    """Sales over a period: invoices less credit notes, VAT, tips, and how
    customers paid."""
    totals = await sales.sales_summary(business_id, date_from=date_from, date_to=date_to)

    def amount(key: str) -> Decimal:
        return totals.get(key, Decimal("0.00"))

    return SalesSummaryOut(
        date_from=date_from,
        date_to=date_to,
        invoices=int(amount("invoice_count")),
        credit_notes=int(amount("credit_note_count")),
        net_sales=amount("invoice_subtotal") - amount("credit_note_subtotal"),
        discounts=amount("invoice_discount"),
        vat=amount("invoice_vat") - amount("credit_note_vat"),
        total=amount("invoice_total") - amount("credit_note_total"),
        tips=amount("tips"),
        by_tender={
            k.removeprefix("payment_"): v for k, v in totals.items() if k.startswith("payment_")
        },
        refunds_by_tender={
            k.removeprefix("refund_"): v for k, v in totals.items() if k.startswith("refund_")
        },
    )


# --- the cash drawer ---------------------------------------------------------------


@router.get("/businesses/{business_id}/cash-drawers/current", response_model=DrawerOut | None)
async def current_cash_drawer(
    business_id: UUID, location_id: UUID, _: Cashier, sales: Sales, books: Books
) -> DrawerOut | None:
    """The branch's open drawer with what it should hold now, or null."""
    await books.get_settings(business_id)
    view = await sales.current_drawer(location_id)
    return _drawer_out(view) if view and view.session.business_id == business_id else None


@router.post(
    "/businesses/{business_id}/cash-drawers",
    response_model=DrawerOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(write_rate_limit)],
)
async def open_cash_drawer(
    business_id: UUID,
    payload: OpenDrawerRequest,
    principal: Cashier,
    sales: Sales,
    session: Session,
) -> DrawerOut:
    """Opens a branch's till with its float. One open drawer per branch
    (409 `cash_drawer_already_open`)."""
    view = await sales.open_drawer(
        business_id,
        location_id=payload.location_id,
        opening_float=payload.opening_float,
        actor_id=principal.subject_id,
    )
    await session.commit()
    return _drawer_out(view)


@router.get("/cash-drawers/{session_id}", response_model=DrawerOut)
async def get_cash_drawer(session_id: UUID, _: Cashier, sales: Sales) -> DrawerOut:
    """One drawer session, with its cash totals and movements."""
    return _drawer_out(await sales.drawer(session_id))


@router.post(
    "/cash-drawers/{session_id}/movements",
    response_model=DrawerOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(write_rate_limit)],
)
async def move_drawer_cash(
    session_id: UUID,
    payload: DrawerMovementRequest,
    principal: Cashier,
    sales: Sales,
    session: Session,
) -> DrawerOut:
    """Cash taken to the bank, paid out for a small expense, or paid in."""
    view = await sales.move_cash(
        session_id,
        kind=DrawerMovementKind(payload.kind),
        amount=payload.amount,
        account_id=payload.account_id,
        memo=payload.memo,
        actor_id=principal.subject_id,
    )
    await session.commit()
    return _drawer_out(view)


@router.post(
    "/cash-drawers/{session_id}/close",
    response_model=DrawerOut,
    dependencies=[Depends(write_rate_limit)],
)
async def close_cash_drawer(
    session_id: UUID,
    payload: CloseDrawerRequest,
    principal: Cashier,
    sales: Sales,
    session: Session,
) -> DrawerOut:
    """Counts the till and closes it. Any difference from what it should hold
    is posted to cash over and short."""
    view = await sales.close_drawer(
        session_id,
        counted=payload.counted,
        denominations=payload.denominations,
        note=payload.note,
        actor_id=principal.subject_id,
    )
    await session.commit()
    return _drawer_out(view)


@router.get("/businesses/{business_id}/cash-drawers", response_model=Page[DrawerOut])
async def list_cash_drawers(
    business_id: UUID, _: Viewer, sales: Sales, location_id: UUID | None = None
) -> Page[DrawerOut]:
    """Past and present drawer sessions, newest first, with their differences."""
    views = await sales.list_drawers(business_id, location_id=location_id)
    return Page(items=[_drawer_out(v) for v in views])


# --- expenses and suppliers (MANAGE_BOOKKEEPING to change, VIEW_FINANCIALS to read) ---

Expenses = Annotated[ExpenseService, Depends(get_expense_service)]


def _expense_out(expense: Expense, unpaid_amount: Decimal) -> ExpenseOut:
    return ExpenseOut(
        id=expense.id,
        business_id=expense.business_id,
        expense_date=expense.expense_date,
        account_id=expense.account_id,
        description=expense.description,
        total=expense.total,
        vat=expense.vat,
        vat_reclaimable=expense.vat_reclaimable,
        net=expense.net,
        supplier_id=expense.supplier_id,
        location_id=expense.location_id,
        supplier_invoice_number=expense.supplier_invoice_number,
        due_date=expense.due_date,
        paid_from_account_id=expense.paid_from_account_id,
        status=str(expense.status),
        recurring_id=expense.recurring_id,
        void_reason=expense.void_reason,
        unpaid=unpaid_amount,
        created_at=expense.created_at,
    )


def _expense_detail(view: ExpenseView) -> ExpenseDetailOut:
    base = _expense_out(view.expense, view.unpaid)
    return ExpenseDetailOut(
        **base.model_dump(),
        payments=[ExpensePaymentOut.model_validate(p) for p in view.payments],
        receipts=[ExpenseReceiptOut.model_validate(r) for r in view.receipts],
    )


def _supplier_out(supplier: Supplier) -> SupplierOut:
    return SupplierOut(
        id=supplier.id,
        business_id=supplier.business_id,
        name_en=supplier.name_en,
        name_ar=supplier.name_ar,
        vat_number=supplier.vat_number,
        cr_number=supplier.cr_number,
        phone=supplier.phone,
        email=supplier.email,
        is_active=supplier.is_active,
        vat_registered=supplier.vat_registered,
    )


def _recurring_out(recurring: RecurringExpense) -> RecurringExpenseOut:
    return RecurringExpenseOut(
        id=recurring.id,
        account_id=recurring.account_id,
        description=recurring.description,
        total=recurring.total,
        vat=recurring.vat,
        frequency=str(recurring.frequency),
        day_of_month=recurring.day_of_month,
        next_run_on=recurring.next_run_on,
        end_on=recurring.end_on,
        active=recurring.active,
        supplier_id=recurring.supplier_id,
        paid_from_account_id=recurring.paid_from_account_id,
        location_id=recurring.location_id,
    )


@router.get("/businesses/{business_id}/suppliers", response_model=Page[SupplierOut])
async def list_suppliers(business_id: UUID, _: Viewer, expenses: Expenses) -> Page[SupplierOut]:
    """The business's suppliers, by name."""
    suppliers = await expenses.list_suppliers(business_id)
    return Page(items=[_supplier_out(s) for s in suppliers], total=len(suppliers))


@router.post(
    "/businesses/{business_id}/suppliers",
    response_model=SupplierOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(write_rate_limit)],
)
async def create_supplier(
    business_id: UUID,
    payload: SupplierRequest,
    _: Keeper,
    expenses: Expenses,
    session: Session,
) -> SupplierOut:
    """Adds a supplier. With a VAT number (15 digits, 422 `invalid_vat_number`),
    the VAT on their tax invoices can be reclaimed."""
    supplier = await expenses.create_supplier(business_id, **payload.model_dump())
    await session.commit()
    return _supplier_out(supplier)


@router.patch(
    "/suppliers/{supplier_id}", response_model=SupplierOut, dependencies=[Depends(write_rate_limit)]
)
async def update_supplier(
    supplier_id: UUID,
    payload: UpdateSupplierRequest,
    _: Keeper,
    expenses: Expenses,
    session: Session,
) -> SupplierOut:
    """Changes a supplier's details, or turns them off."""
    supplier = await expenses.update_supplier(
        supplier_id, changes=payload.model_dump(exclude_unset=True)
    )
    await session.commit()
    return _supplier_out(supplier)


@router.get("/businesses/{business_id}/expenses", response_model=Page[ExpenseOut])
async def list_expenses(
    business_id: UUID,
    _: Viewer,
    expenses: Expenses,
    date_from: date | None = None,
    date_to: date | None = None,
    supplier_id: UUID | None = None,
    account_id: UUID | None = None,
    unpaid_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[ExpenseOut]:
    """Expenses and bills, newest first, with what is still owed on each;
    `unpaid_only` for the bills to pay."""
    rows = await expenses.list_expenses(
        business_id,
        date_from=date_from,
        date_to=date_to,
        supplier_id=supplier_id,
        account_id=account_id,
        unpaid_only=unpaid_only,
        limit=limit,
        offset=offset,
    )
    return Page(items=[_expense_out(e, owed) for e, owed in rows])


@router.post(
    "/businesses/{business_id}/expenses",
    response_model=ExpenseDetailOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(write_rate_limit)],
)
async def record_expense(
    business_id: UUID,
    payload: ExpenseRequest,
    principal: Keeper,
    expenses: Expenses,
    session: Session,
    guard: Annotated[IdempotencyGuard, Depends(idempotency_guard("POST /accounting/expenses"))],
) -> object:
    """Records an expense, paid now or owed as a bill. Its VAT is reclaimed when
    the business and the supplier are both VAT registered and the supplier's
    invoice number is given; otherwise the VAT is part of the cost. Send an
    `Idempotency-Key`."""
    replay = await guard.begin({**payload.model_dump(mode="json"), "business_id": str(business_id)})
    if replay is not None:
        return replay
    view = await expenses.record_expense(
        business_id, **payload.model_dump(), actor_id=principal.subject_id
    )
    out = _expense_detail(view)
    await guard.complete(status_code=status.HTTP_201_CREATED, body=out.model_dump(mode="json"))
    await session.commit()
    return out


@router.get("/expenses/{expense_id}", response_model=ExpenseDetailOut)
async def get_expense(expense_id: UUID, _: Viewer, expenses: Expenses) -> ExpenseDetailOut:
    """One expense with its payments and receipt photos."""
    return _expense_detail(await expenses.view(expense_id))


@router.post(
    "/expenses/{expense_id}/payments",
    response_model=ExpenseDetailOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(write_rate_limit)],
)
async def pay_expense(
    expense_id: UUID,
    payload: PayExpenseRequest,
    principal: Keeper,
    expenses: Expenses,
    session: Session,
    guard: Annotated[
        IdempotencyGuard, Depends(idempotency_guard("POST /accounting/expenses/payments"))
    ],
) -> object:
    """Pays all or part of a bill (422 `expense_overpaid` beyond what is owed).
    Send an `Idempotency-Key`."""
    replay = await guard.begin({**payload.model_dump(mode="json"), "expense_id": str(expense_id)})
    if replay is not None:
        return replay
    view = await expenses.pay(expense_id, **payload.model_dump(), actor_id=principal.subject_id)
    out = _expense_detail(view)
    await guard.complete(status_code=status.HTTP_201_CREATED, body=out.model_dump(mode="json"))
    await session.commit()
    return out


@router.post(
    "/expenses/{expense_id}/void",
    response_model=ExpenseDetailOut,
    dependencies=[Depends(write_rate_limit)],
)
async def void_expense(
    expense_id: UUID,
    payload: VoidExpenseRequest,
    principal: Keeper,
    expenses: Expenses,
    session: Session,
) -> ExpenseDetailOut:
    """Voids an expense entered by mistake; its entry is reversed. A bill with
    payments cannot be voided (409 `expense_has_payments`)."""
    view = await expenses.void(expense_id, reason=payload.reason, actor_id=principal.subject_id)
    await session.commit()
    return _expense_detail(view)


@router.post(
    "/expenses/{expense_id}/receipts",
    response_model=ExpenseReceiptOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(write_rate_limit)],
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                media: {"schema": {"type": "string", "format": "binary"}}
                for media in ("image/jpeg", "image/png", "image/webp")
            },
        }
    },
)
async def upload_expense_receipt(
    expense_id: UUID,
    request: Request,
    _: Keeper,
    expenses: Expenses,
    session: Session,
) -> ExpenseReceiptOut:
    """Attaches a photo of the supplier's invoice: the raw image as the request
    body (JPEG, PNG or WebP), re-encoded before it is stored."""
    data = await _read_receipt(request, get_settings().media_max_upload_bytes)
    receipt = await expenses.add_receipt(expense_id, data)
    await session.commit()
    return ExpenseReceiptOut.model_validate(receipt)


async def _read_receipt(request: Request, limit: int) -> bytes:
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > limit:
        raise ReceiptTooLargeError(limit)
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise ReceiptTooLargeError(limit)
        chunks.append(chunk)
    return b"".join(chunks)


@router.get("/expense-receipts/{receipt_id}/{variant}")
async def read_expense_receipt(
    receipt_id: UUID,
    variant: Literal["large", "thumb"],
    _: Viewer,
    expenses: Expenses,
) -> Response:
    """A receipt photo as WebP. Sent with the bearer token, so the web app
    fetches it as a blob rather than through a public link."""
    data = await expenses.read_receipt(receipt_id, variant)
    return Response(
        content=data,
        media_type="image/webp",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.get(
    "/businesses/{business_id}/recurring-expenses", response_model=Page[RecurringExpenseOut]
)
async def list_recurring_expenses(
    business_id: UUID, _: Viewer, expenses: Expenses
) -> Page[RecurringExpenseOut]:
    """Expenses that post by themselves, such as rent."""
    items = await expenses.list_recurring(business_id)
    return Page(items=[_recurring_out(r) for r in items], total=len(items))


@router.post(
    "/businesses/{business_id}/recurring-expenses",
    response_model=RecurringExpenseOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(write_rate_limit)],
)
async def create_recurring_expense(
    business_id: UUID,
    payload: RecurringExpenseRequest,
    _: Keeper,
    expenses: Expenses,
    session: Session,
) -> RecurringExpenseOut:
    """Sets up an expense that repeats monthly, quarterly or yearly from
    `starts_on`. The daily sweep posts each occurrence once, on its day."""
    fields = payload.model_dump()
    fields["frequency"] = RecurrenceFrequency(fields["frequency"])
    recurring = await expenses.create_recurring(business_id, **fields)
    await session.commit()
    return _recurring_out(recurring)


@router.patch(
    "/recurring-expenses/{recurring_id}",
    response_model=RecurringExpenseOut,
    dependencies=[Depends(write_rate_limit)],
)
async def update_recurring_expense(
    recurring_id: UUID,
    payload: UpdateRecurringExpenseRequest,
    _: Keeper,
    expenses: Expenses,
    session: Session,
) -> RecurringExpenseOut:
    """Changes a recurring expense's amount or end, or stops it."""
    recurring = await expenses.update_recurring(
        recurring_id, changes=payload.model_dump(exclude_unset=True)
    )
    await session.commit()
    return _recurring_out(recurring)


@router.get(
    "/businesses/{business_id}/reports/expenses-by-category",
    response_model=ExpensesByCategoryOut,
)
async def expenses_by_category_report(
    business_id: UUID, _: Viewer, expenses: Expenses, date_from: date, date_to: date
) -> ExpensesByCategoryOut:
    """Recorded expenses over a period, by account, largest first."""
    totals = await expenses.by_category(business_id, date_from=date_from, date_to=date_to)
    return ExpensesByCategoryOut(
        date_from=date_from,
        date_to=date_to,
        categories=[
            ExpenseCategoryOut(
                account_id=t.account.id,
                code=t.account.code,
                name_en=t.account.name_en,
                name_ar=t.account.name_ar,
                cost=t.cost,
                vat_reclaimed=t.vat,
                count=t.count,
            )
            for t in totals
        ],
        total_cost=sum((t.cost for t in totals), Decimal("0.00")),
        total_vat_reclaimed=sum((t.vat for t in totals), Decimal("0.00")),
    )


# --- VAT ------------------------------------------------------------------------------

Vat = Annotated[VatService, Depends(get_vat_service)]


def _preview_out(figures: VatReturnFigures) -> VatReturnPreviewOut:
    return VatReturnPreviewOut(
        period_start=figures.period_start,
        period_end=figures.period_end,
        boxes=[VatBoxOut.model_validate(box) for box in figures.boxes],
        output_vat=figures.output_vat,
        input_vat=figures.input_vat,
        net_vat=figures.net_vat,
        credit_brought=figures.credit_brought,
        credit_used=figures.credit_used,
        payable=figures.payable,
        carried_forward=figures.carried_forward,
    )


@router.get("/businesses/{business_id}/vat/returns/preview", response_model=VatReturnPreviewOut)
async def preview_vat_return(
    business_id: UUID, _: Viewer, vat: Vat, period_start: date
) -> VatReturnPreviewOut:
    """The KSA VAT return boxes for a period, from the books: what to enter on
    ZATCA's portal. `period_start` is the first day of a month (monthly filers)
    or of a quarter. 409 `vat_not_registered` for a business that is not."""
    return _preview_out(await vat.preview(business_id, period_start=period_start))


@router.get("/businesses/{business_id}/vat/returns", response_model=Page[VatReturnOut])
async def list_vat_returns(business_id: UUID, _: Viewer, vat: Vat) -> Page[VatReturnOut]:
    """Returns filed, newest period first."""
    returns = await vat.list_returns(business_id)
    return Page(items=[VatReturnOut.model_validate(r) for r in returns], total=len(returns))


@router.post(
    "/businesses/{business_id}/vat/returns",
    response_model=VatReturnOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(write_rate_limit)],
)
async def file_vat_return(
    business_id: UUID,
    payload: FileVatReturnRequest,
    principal: Closer,
    vat: Vat,
    session: Session,
) -> VatReturnOut:
    """Records the return as filed on ZATCA's portal: keeps its boxes, clears the
    period's VAT into what is owed (or refundable), and closes the books through
    the period's end. Owner only. Once per period (409 `vat_return_already_filed`),
    after it ends (422 `vat_period_not_over`)."""
    filed = await vat.file(
        business_id, period_start=payload.period_start, actor_id=principal.subject_id
    )
    await session.commit()
    return VatReturnOut.model_validate(filed)


@router.post(
    "/vat/returns/{return_id}/payment",
    response_model=VatReturnOut,
    dependencies=[Depends(write_rate_limit)],
)
async def pay_vat_return(
    return_id: UUID,
    payload: PayVatRequest,
    principal: Keeper,
    vat: Vat,
    session: Session,
) -> VatReturnOut:
    """Records paying a filed return's VAT to ZATCA from a bank or cash account."""
    paid = await vat.pay(
        return_id,
        paid_on=payload.paid_on,
        paid_from_account_id=payload.paid_from_account_id,
        actor_id=principal.subject_id,
    )
    await session.commit()
    return VatReturnOut.model_validate(paid)


@router.get("/businesses/{business_id}/vat/threshold", response_model=VatThresholdOut)
async def vat_threshold(business_id: UUID, _: Viewer, vat: Vat) -> VatThresholdOut:
    """The last 12 months' taxable supplies against ZATCA's thresholds: SAR
    187,500 to register voluntarily, SAR 375,000 to have to."""
    supplies, standing, registered = await vat.threshold(business_id)
    return VatThresholdOut(
        taxable_supplies=supplies,
        voluntary_threshold=VAT_VOLUNTARY_THRESHOLD,
        mandatory_threshold=VAT_MANDATORY_THRESHOLD,
        status=standing.value,
        vat_registered=registered,
    )


# --- provider commission ------------------------------------------------------------

Commissions = Annotated[CommissionService, Depends(get_commission_service)]


def _statement_out(statement: ProviderStatement) -> ProviderStatementOut:
    return ProviderStatementOut(
        provider_id=statement.provider_id,
        through=statement.through,
        accruals=[CommissionAccrualOut.model_validate(a) for a in statement.accruals],
        tips=[
            SaleTipOut(id=t.id, provider_id=t.provider_id, tender=str(t.tender), amount=t.amount)
            for t in statement.tips
        ],
        commission=statement.commission,
        tips_total=statement.tips_total,
        total=statement.total,
    )


@router.get(
    "/businesses/{business_id}/providers/{provider_id}/commission-rules",
    response_model=list[CommissionRuleOut],
)
async def list_commission_rules(
    business_id: UUID, provider_id: UUID, _: Viewer, commissions: Commissions
) -> list[CommissionRuleOut]:
    """A provider's commission rules, past and present."""
    rules = await commissions.rules(business_id, provider_id)
    return [CommissionRuleOut.model_validate(r) for r in rules]


@router.put(
    "/businesses/{business_id}/providers/{provider_id}/commission-rules",
    response_model=list[CommissionRuleOut],
    dependencies=[Depends(write_rate_limit)],
)
async def set_commission_rules(
    business_id: UUID,
    provider_id: UUID,
    payload: SetCommissionRulesRequest,
    _: Keeper,
    commissions: Commissions,
    session: Session,
) -> list[CommissionRuleOut]:
    """Sets a provider's commission from a date: a percent of each line's net
    (VAT and discount excluded) or a fixed amount per service, with optional
    per-service overrides. An empty list stops commission from that date."""
    rules = await commissions.set_rules(
        business_id,
        provider_id,
        rules=[
            RuleIn(
                basis=CommissionBasis(rule.basis),
                service_id=rule.service_id,
                rate_pct=rule.rate_pct,
                fixed_amount=rule.fixed_amount,
            )
            for rule in payload.rules
        ],
        effective_from=payload.effective_from,
    )
    await session.commit()
    return [CommissionRuleOut.model_validate(r) for r in rules]


@router.get("/businesses/{business_id}/provider-statements", response_model=ProviderStatementOut)
async def provider_statement(
    business_id: UUID,
    provider_id: UUID,
    through: date,
    _: Viewer,
    commissions: Commissions,
) -> ProviderStatementOut:
    """What is owed to a provider through a date and not yet paid: each
    commission line and each tip."""
    return _statement_out(await commissions.statement(business_id, provider_id, through=through))


@router.get("/businesses/{business_id}/provider-payouts", response_model=Page[ProviderPayoutOut])
async def list_provider_payouts(
    business_id: UUID,
    _: Viewer,
    commissions: Commissions,
    provider_id: UUID | None = None,
) -> Page[ProviderPayoutOut]:
    """Payouts to providers, newest first."""
    payouts = await commissions.payouts(business_id, provider_id=provider_id)
    return Page(items=[ProviderPayoutOut.model_validate(p) for p in payouts])


@router.post(
    "/businesses/{business_id}/provider-payouts",
    response_model=ProviderPayoutOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(write_rate_limit)],
)
async def pay_provider(
    business_id: UUID,
    payload: PayProviderRequest,
    principal: Keeper,
    commissions: Commissions,
    session: Session,
    guard: Annotated[
        IdempotencyGuard, Depends(idempotency_guard("POST /accounting/provider-payouts"))
    ],
) -> object:
    """Pays a provider everything owed through a date, commission and tips,
    from cash or the bank. Each item is paid once (409 `nothing_to_pay_out`
    when nothing is left). Send an `Idempotency-Key`."""
    replay = await guard.begin({**payload.model_dump(mode="json"), "business_id": str(business_id)})
    if replay is not None:
        return replay
    payout = await commissions.pay(
        business_id,
        payload.provider_id,
        through=payload.through,
        paid_from_account_id=payload.paid_from_account_id,
        paid_on=payload.paid_on,
        actor_id=principal.subject_id,
    )
    out = ProviderPayoutOut.model_validate(payout)
    await guard.complete(status_code=status.HTTP_201_CREATED, body=out.model_dump(mode="json"))
    await session.commit()
    return out


@router.get(
    "/businesses/{business_id}/reports/provider-commissions",
    response_model=list[ProviderCommissionTotalOut],
)
async def provider_commissions_report(
    business_id: UUID, _: Viewer, commissions: Commissions, date_from: date, date_to: date
) -> list[ProviderCommissionTotalOut]:
    """Commission accrued per provider over a period, net of credit notes."""
    rows = await commissions.totals(business_id, date_from=date_from, date_to=date_to)
    return [
        ProviderCommissionTotalOut(provider_id=provider_id, commission=amount, lines=lines)
        for provider_id, amount, lines in rows
    ]
