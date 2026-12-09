"""accounting · PERSISTENCE layer — queries and domain<->row mapping.

Layer rule: models + `app.db` + this module's domain. Must not import service,
router, or fastapi.

Reports are SQL aggregates over `journal_lines` (ADR-0020: numbers come from
SQL). The module owns the journal, so it may sum it itself; no other module's
tables are read here.
"""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import Select, and_, case, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db.repository import TenantScopedRepository
from app.modules.accounting.commissions import CommissionRule
from app.modules.accounting.domain import (
    ZERO,
    Account,
    AccountGroup,
    AccountingSettings,
    CashFlowActivity,
    JournalEntry,
    JournalLine,
    SourceType,
    TaxCode,
    to_fils,
)
from app.modules.accounting.expenses import (
    Expense,
    ExpenseStatus,
    RecurringExpense,
    Supplier,
)
from app.modules.accounting.invoicing import (
    CashDrawerSession,
    DocumentType,
    DrawerStatus,
    InvoiceLine,
    PaymentKind,
    Seller,
    TaxInvoice,
    Tender,
)
from app.modules.accounting.models import (
    AccountingSettingsRecord,
    CashDrawerMovementRecord,
    CashDrawerSessionRecord,
    DocumentSequenceRecord,
    ExpensePaymentRecord,
    ExpenseReceiptRecord,
    ExpenseRecord,
    JournalEntryRecord,
    JournalLineRecord,
    LedgerAccountRecord,
    PeriodCloseRecord,
    ProviderCommissionAccrualRecord,
    ProviderCommissionRuleRecord,
    ProviderPayoutItemRecord,
    ProviderPayoutRecord,
    RecurringExpenseRecord,
    SalePaymentRecord,
    SaleTipRecord,
    SupplierRecord,
    TaxInvoiceLineRecord,
    TaxInvoiceRecord,
    VatReturnRecord,
)
from app.modules.accounting.reports import AccountTotals, CashMovement
from app.modules.accounting.vat import TaggedTotal, VatReturn, VatReturnStatus, VatSide


def _fils(value: object) -> Decimal:
    """A SQL sum as an amount: `coalesce(sum(...), 0)` comes back as a bare 0."""
    return to_fils(Decimal(str(value)))


# --- settings ----------------------------------------------------------------

_SETTINGS_FIELDS = (
    "books_start_date",
    "fiscal_year_start_month",
    "legal_name_en",
    "legal_name_ar",
    "cr_number",
    "vat_registered",
    "vat_number",
    "vat_effective_from",
    "vat_filing_frequency",
    "building_number",
    "street",
    "district",
    "city",
    "postal_code",
    "additional_number",
    "invoice_prefix",
    "credit_note_prefix",
    "lock_date",
    "tips_policy",
    "staff_discount_limit_pct",
)


def _settings_to_domain(record: AccountingSettingsRecord) -> AccountingSettings:
    return AccountingSettings(
        id=record.id,
        tenant_id=record.tenant_id,
        business_id=record.business_id,
        **{name: getattr(record, name) for name in _SETTINGS_FIELDS},
    )


class AccountingSettingsRepository(TenantScopedRepository[AccountingSettingsRecord]):
    model = AccountingSettingsRecord

    async def get_for_business(self, business_id: UUID) -> AccountingSettings | None:
        stmt = self._scope(
            select(AccountingSettingsRecord).where(
                AccountingSettingsRecord.business_id == business_id
            )
        )
        record = (await self.session.execute(stmt)).scalar_one_or_none()
        return _settings_to_domain(record) if record else None

    async def lock_for_business(
        self, business_id: UUID, *, share: bool = False
    ) -> AccountingSettings | None:
        """Reads the settings row under a row lock.

        Posting takes it FOR SHARE and closing FOR UPDATE, so a close waits for
        posts in flight and a post cannot land between a close's check and its
        commit, while posts never wait for each other.
        """
        stmt = self._scope(
            select(AccountingSettingsRecord)
            .where(AccountingSettingsRecord.business_id == business_id)
            .with_for_update(read=share)
        )
        record = (await self.session.execute(stmt)).scalar_one_or_none()
        return _settings_to_domain(record) if record else None

    async def add_settings(self, settings: AccountingSettings) -> AccountingSettings:
        record = AccountingSettingsRecord(
            id=settings.id,
            tenant_id=settings.tenant_id,
            business_id=settings.business_id,
            **{name: getattr(settings, name) for name in _SETTINGS_FIELDS},
        )
        self.add(record)
        await self.session.flush()
        return _settings_to_domain(record)

    async def save(self, settings: AccountingSettings) -> AccountingSettings:
        record = await super().get(settings.id)
        if record is None:
            raise ValueError(f"Accounting settings {settings.id} vanished mid-transaction.")
        for name in _SETTINGS_FIELDS:
            setattr(record, name, getattr(settings, name))
        await self.session.flush()
        return _settings_to_domain(record)


# --- accounts ----------------------------------------------------------------


def _account_to_domain(record: LedgerAccountRecord) -> Account:
    return Account(
        id=record.id,
        tenant_id=record.tenant_id,
        business_id=record.business_id,
        code=record.code,
        name_en=record.name_en,
        name_ar=record.name_ar,
        group=record.group,
        system_key=record.system_key,
        is_cash=record.is_cash,
        is_active=record.is_active,
        description=record.description,
    )


class LedgerAccountRepository(TenantScopedRepository[LedgerAccountRecord]):
    model = LedgerAccountRecord

    async def add_account(self, account: Account) -> Account:
        record = LedgerAccountRecord(
            id=account.id,
            tenant_id=account.tenant_id,
            business_id=account.business_id,
            code=account.code,
            name_en=account.name_en,
            name_ar=account.name_ar,
            group=account.group,
            system_key=account.system_key,
            is_cash=account.is_cash,
            is_active=account.is_active,
            description=account.description,
        )
        self.add(record)
        await self.session.flush()
        return _account_to_domain(record)

    async def add_many(self, accounts: list[Account]) -> None:
        for account in accounts:
            self.add(
                LedgerAccountRecord(
                    id=account.id,
                    tenant_id=account.tenant_id,
                    business_id=account.business_id,
                    code=account.code,
                    name_en=account.name_en,
                    name_ar=account.name_ar,
                    group=account.group,
                    system_key=account.system_key,
                    is_cash=account.is_cash,
                    is_active=account.is_active,
                )
            )
        await self.session.flush()

    async def get_account(self, account_id: UUID) -> Account | None:
        record = await super().get(account_id)
        return _account_to_domain(record) if record else None

    async def find_by_code(self, business_id: UUID, code: str) -> Account | None:
        stmt = self._scope(
            select(LedgerAccountRecord).where(
                LedgerAccountRecord.business_id == business_id, LedgerAccountRecord.code == code
            )
        )
        record = (await self.session.execute(stmt)).scalar_one_or_none()
        return _account_to_domain(record) if record else None

    async def list_for_business(
        self, business_id: UUID, *, include_inactive: bool = True
    ) -> list[Account]:
        stmt = self._scope(
            select(LedgerAccountRecord).where(LedgerAccountRecord.business_id == business_id)
        ).order_by(LedgerAccountRecord.code)
        if not include_inactive:
            stmt = stmt.where(LedgerAccountRecord.is_active.is_(True))
        rows = (await self.session.execute(stmt)).scalars().all()
        return [_account_to_domain(r) for r in rows]

    async def by_system_key(self, business_id: UUID) -> dict[str, Account]:
        stmt = self._scope(
            select(LedgerAccountRecord).where(
                LedgerAccountRecord.business_id == business_id,
                LedgerAccountRecord.system_key.is_not(None),
            )
        )
        rows = (await self.session.execute(stmt)).scalars().all()
        return {r.system_key: _account_to_domain(r) for r in rows if r.system_key}

    async def save(self, account: Account) -> Account:
        record = await super().get(account.id)
        if record is None:
            raise ValueError(f"Account {account.id} vanished mid-transaction.")
        record.code = account.code
        record.name_en = account.name_en
        record.name_ar = account.name_ar
        record.group = account.group
        record.is_active = account.is_active
        record.description = account.description
        await self.session.flush()
        return _account_to_domain(record)

    async def has_entries(self, account_id: UUID) -> bool:
        stmt = (
            select(JournalLineRecord.id)
            .where(
                JournalLineRecord.tenant_id == self.tenant_id,
                JournalLineRecord.account_id == account_id,
            )
            .limit(1)
        )
        return (await self.session.execute(stmt)).first() is not None


# --- journal -----------------------------------------------------------------


def _entry_to_domain(record: JournalEntryRecord, lines: list[JournalLineRecord]) -> JournalEntry:
    return JournalEntry(
        id=record.id,
        tenant_id=record.tenant_id,
        business_id=record.business_id,
        posting_date=record.posting_date,
        source_date=record.source_date,
        source_type=record.source_type,
        source_id=record.source_id,
        kind=record.kind,
        memo=record.memo,
        currency=record.currency,
        cash_flow_activity=record.cash_flow_activity,
        reverses_entry_id=record.reverses_entry_id,
        location_id=record.location_id,
        created_by=record.created_by,
        created_at=record.created_at,
        lines=[
            JournalLine(
                account_id=line.account_id,
                debit=line.debit,
                credit=line.credit,
                memo=line.memo,
                location_id=line.location_id,
                provider_id=line.provider_id,
                supplier_id=line.supplier_id,
                customer_id=line.customer_id,
                tax_code=line.tax_code,
                tax_role=line.tax_role,
            )
            for line in sorted(lines, key=lambda line: line.line_no)
        ],
    )


class JournalRepository(TenantScopedRepository[JournalEntryRecord]):
    model = JournalEntryRecord

    async def insert_entry(self, entry: JournalEntry) -> bool:
        """Inserts the entry and its lines. False when an entry with the same
        `(business, source_type, source_id, kind)` already exists: the database
        decides, so two deliveries of one event cannot both post."""
        if entry.tenant_id != self.tenant_id:
            raise ValueError("Entry belongs to another tenant.")
        stmt = (
            insert(JournalEntryRecord)
            .values(
                id=entry.id,
                tenant_id=entry.tenant_id,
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
                location_id=entry.location_id,
                created_by=entry.created_by,
            )
            .on_conflict_do_nothing(constraint="uq_journal_entries_source")
            .returning(JournalEntryRecord.id)
        )
        inserted = (await self.session.execute(stmt)).scalar_one_or_none()
        if inserted is None:
            return False
        for number, line in enumerate(entry.lines, start=1):
            self.session.add(
                JournalLineRecord(
                    tenant_id=entry.tenant_id,
                    entry_id=entry.id,
                    business_id=entry.business_id,
                    account_id=line.account_id,
                    line_no=number,
                    posting_date=entry.posting_date,
                    debit=line.debit,
                    credit=line.credit,
                    memo=line.memo,
                    location_id=line.location_id or entry.location_id,
                    provider_id=line.provider_id,
                    supplier_id=line.supplier_id,
                    customer_id=line.customer_id,
                    tax_code=line.tax_code,
                    tax_role=line.tax_role,
                )
            )
        await self.session.flush()
        return True

    async def _with_lines(self, records: list[JournalEntryRecord]) -> list[JournalEntry]:
        if not records:
            return []
        stmt = select(JournalLineRecord).where(
            JournalLineRecord.tenant_id == self.tenant_id,
            JournalLineRecord.entry_id.in_([r.id for r in records]),
        )
        lines: dict[UUID, list[JournalLineRecord]] = {}
        for line in (await self.session.execute(stmt)).scalars().all():
            lines.setdefault(line.entry_id, []).append(line)
        return [_entry_to_domain(r, lines.get(r.id, [])) for r in records]

    async def get_entry(self, entry_id: UUID) -> JournalEntry | None:
        record = await super().get(entry_id)
        if record is None:
            return None
        return (await self._with_lines([record]))[0]

    async def find_by_source(
        self, business_id: UUID, source_type: SourceType, source_id: UUID, kind: str
    ) -> JournalEntry | None:
        stmt = self._scope(
            select(JournalEntryRecord).where(
                JournalEntryRecord.business_id == business_id,
                JournalEntryRecord.source_type == source_type,
                JournalEntryRecord.source_id == source_id,
                JournalEntryRecord.kind == kind,
            )
        )
        record = (await self.session.execute(stmt)).scalar_one_or_none()
        if record is None:
            return None
        return (await self._with_lines([record]))[0]

    async def list_for_source(
        self, business_id: UUID, source_type: SourceType, source_id: UUID
    ) -> list[JournalEntry]:
        stmt = self._scope(
            select(JournalEntryRecord).where(
                JournalEntryRecord.business_id == business_id,
                JournalEntryRecord.source_type == source_type,
                JournalEntryRecord.source_id == source_id,
            )
        ).order_by(JournalEntryRecord.created_at)
        return await self._with_lines(list((await self.session.execute(stmt)).scalars().all()))

    async def is_reversed(self, entry_id: UUID) -> bool:
        stmt = self._scope(
            select(JournalEntryRecord.id).where(JournalEntryRecord.reverses_entry_id == entry_id)
        ).limit(1)
        return (await self.session.execute(stmt)).first() is not None

    async def reversed_ids(self, entry_ids: list[UUID]) -> set[UUID]:
        if not entry_ids:
            return set()
        stmt = self._scope(
            select(JournalEntryRecord.reverses_entry_id).where(
                JournalEntryRecord.reverses_entry_id.in_(entry_ids)
            )
        )
        return {row for row in (await self.session.execute(stmt)).scalars().all() if row}

    async def active_opening_entry(self, business_id: UUID) -> JournalEntry | None:
        """The opening-balance entry that has not been reversed, if any."""
        reversed_ids = (
            select(JournalEntryRecord.reverses_entry_id)
            .where(
                JournalEntryRecord.tenant_id == self.tenant_id,
                JournalEntryRecord.reverses_entry_id.is_not(None),
            )
            .scalar_subquery()
        )
        stmt = self._scope(
            select(JournalEntryRecord).where(
                JournalEntryRecord.business_id == business_id,
                JournalEntryRecord.source_type == SourceType.OPENING_BALANCE,
                JournalEntryRecord.id.not_in(reversed_ids),
            )
        ).limit(1)
        record = (await self.session.execute(stmt)).scalar_one_or_none()
        return (await self._with_lines([record]))[0] if record else None

    async def list_entries(
        self,
        business_id: UUID,
        *,
        date_from: date | None,
        date_to: date | None,
        source_type: SourceType | None,
        account_id: UUID | None,
        limit: int,
        offset: int,
    ) -> list[JournalEntry]:
        stmt = self._scope(
            select(JournalEntryRecord).where(JournalEntryRecord.business_id == business_id)
        )
        if date_from is not None:
            stmt = stmt.where(JournalEntryRecord.posting_date >= date_from)
        if date_to is not None:
            stmt = stmt.where(JournalEntryRecord.posting_date <= date_to)
        if source_type is not None:
            stmt = stmt.where(JournalEntryRecord.source_type == source_type)
        if account_id is not None:
            stmt = stmt.where(
                JournalEntryRecord.id.in_(
                    select(JournalLineRecord.entry_id).where(
                        JournalLineRecord.tenant_id == self.tenant_id,
                        JournalLineRecord.account_id == account_id,
                    )
                )
            )
        stmt = (
            stmt.order_by(
                JournalEntryRecord.posting_date.desc(), JournalEntryRecord.created_at.desc()
            )
            .limit(limit)
            .offset(offset)
        )
        return await self._with_lines(list((await self.session.execute(stmt)).scalars().all()))

    async def has_any(self, business_id: UUID) -> bool:
        stmt = self._scope(
            select(JournalEntryRecord.id).where(JournalEntryRecord.business_id == business_id)
        ).limit(1)
        return (await self.session.execute(stmt)).first() is not None


# --- period closes -----------------------------------------------------------


class PeriodCloseRepository(TenantScopedRepository[PeriodCloseRecord]):
    model = PeriodCloseRecord

    async def add_close(self, record: PeriodCloseRecord) -> PeriodCloseRecord:
        self.add(record)
        await self.session.flush()
        return record

    async def latest_open(self, business_id: UUID) -> PeriodCloseRecord | None:
        """The most recent close that has not been reopened."""
        stmt = (
            self._scope(
                select(PeriodCloseRecord).where(
                    PeriodCloseRecord.business_id == business_id,
                    PeriodCloseRecord.reopened_at.is_(None),
                )
            )
            .order_by(PeriodCloseRecord.closed_at.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_for_business(self, business_id: UUID, *, limit: int) -> list[PeriodCloseRecord]:
        stmt = (
            self._scope(
                select(PeriodCloseRecord).where(PeriodCloseRecord.business_id == business_id)
            )
            .order_by(PeriodCloseRecord.closed_at.desc())
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())


# --- reports -------------------------------------------------------------------


class ReportRepository:
    """Sums of the journal, per account. Tenant-filtered explicitly, as well as by RLS."""

    def __init__(self, session: AsyncSession, tenant_id: UUID) -> None:
        self.session = session
        self.tenant_id = tenant_id

    def _lines(self, business_id: UUID) -> Select:
        return select(
            JournalLineRecord.account_id,
            func.coalesce(func.sum(JournalLineRecord.debit), 0),
            func.coalesce(func.sum(JournalLineRecord.credit), 0),
        ).where(
            JournalLineRecord.tenant_id == self.tenant_id,
            JournalLineRecord.business_id == business_id,
        )

    async def account_totals(
        self,
        business_id: UUID,
        accounts: list[Account],
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        location_id: UUID | None = None,
    ) -> list[AccountTotals]:
        stmt = self._lines(business_id)
        if date_from is not None:
            stmt = stmt.where(JournalLineRecord.posting_date >= date_from)
        if date_to is not None:
            stmt = stmt.where(JournalLineRecord.posting_date <= date_to)
        if location_id is not None:
            stmt = stmt.where(JournalLineRecord.location_id == location_id)
        stmt = stmt.group_by(JournalLineRecord.account_id)
        sums = {row[0]: (_fils(row[1]), _fils(row[2])) for row in await self.session.execute(stmt)}
        return [
            AccountTotals(account, *sums.get(account.id, (ZERO, ZERO)))
            for account in accounts
            if account.id in sums
        ]

    async def cash_movements(
        self, business_id: UUID, *, date_from: date, date_to: date
    ) -> list[CashMovement]:
        """Net cash each entry moved, summed by the entry's activity and source.

        Per entry first, so an entry that moved money between two cash accounts
        nets to zero instead of showing as both an inflow and an outflow.
        """
        per_entry = (
            select(
                JournalEntryRecord.cash_flow_activity.label("activity"),
                JournalEntryRecord.source_type.label("source_type"),
                func.sum(JournalLineRecord.debit - JournalLineRecord.credit).label("net"),
            )
            .join(JournalEntryRecord, JournalEntryRecord.id == JournalLineRecord.entry_id)
            .join(LedgerAccountRecord, LedgerAccountRecord.id == JournalLineRecord.account_id)
            .where(
                JournalLineRecord.tenant_id == self.tenant_id,
                JournalLineRecord.business_id == business_id,
                LedgerAccountRecord.is_cash.is_(True),
                JournalLineRecord.posting_date >= date_from,
                JournalLineRecord.posting_date <= date_to,
            )
            .group_by(
                JournalLineRecord.entry_id,
                JournalEntryRecord.cash_flow_activity,
                JournalEntryRecord.source_type,
            )
            .subquery()
        )
        stmt = select(
            per_entry.c.activity,
            per_entry.c.source_type,
            func.coalesce(func.sum(case((per_entry.c.net > 0, per_entry.c.net), else_=0)), 0),
            func.coalesce(func.sum(case((per_entry.c.net < 0, -per_entry.c.net), else_=0)), 0),
        ).group_by(per_entry.c.activity, per_entry.c.source_type)
        return [
            CashMovement(
                activity=CashFlowActivity(row[0]),
                source_type=SourceType(row[1]),
                inflow=_fils(row[2]),
                outflow=_fils(row[3]),
            )
            for row in await self.session.execute(stmt)
        ]

    async def cash_balance(self, business_id: UUID, *, before: date) -> Decimal:
        stmt = (
            select(func.coalesce(func.sum(JournalLineRecord.debit - JournalLineRecord.credit), 0))
            .join(LedgerAccountRecord, LedgerAccountRecord.id == JournalLineRecord.account_id)
            .where(
                JournalLineRecord.tenant_id == self.tenant_id,
                JournalLineRecord.business_id == business_id,
                LedgerAccountRecord.is_cash.is_(True),
                JournalLineRecord.posting_date < before,
            )
        )
        return _fils((await self.session.execute(stmt)).scalar_one())

    async def account_sum_before(
        self, business_id: UUID, account_id: UUID, *, before: date
    ) -> tuple[Decimal, Decimal]:
        stmt = (
            self._lines(business_id)
            .where(
                JournalLineRecord.account_id == account_id, JournalLineRecord.posting_date < before
            )
            .group_by(JournalLineRecord.account_id)
        )
        row = (await self.session.execute(stmt)).first()
        return (_fils(row[1]), _fils(row[2])) if row else (ZERO, ZERO)

    async def ledger_lines(
        self,
        business_id: UUID,
        account_id: UUID,
        *,
        date_from: date,
        date_to: date,
        limit: int | None,
        offset: int = 0,
    ) -> list[tuple]:
        """One account's lines in order, with the entry they belong to."""
        stmt = (
            select(
                JournalLineRecord.entry_id,
                JournalLineRecord.posting_date,
                JournalEntryRecord.source_type,
                JournalEntryRecord.kind,
                func.coalesce(JournalLineRecord.memo, JournalEntryRecord.memo),
                JournalLineRecord.debit,
                JournalLineRecord.credit,
            )
            .join(JournalEntryRecord, JournalEntryRecord.id == JournalLineRecord.entry_id)
            .where(
                JournalLineRecord.tenant_id == self.tenant_id,
                JournalLineRecord.business_id == business_id,
                JournalLineRecord.account_id == account_id,
                and_(
                    JournalLineRecord.posting_date >= date_from,
                    JournalLineRecord.posting_date <= date_to,
                ),
            )
            .order_by(
                JournalLineRecord.posting_date,
                JournalEntryRecord.created_at,
                JournalLineRecord.line_no,
            )
            .limit(limit)
            .offset(offset)
        )
        return [tuple(row) for row in await self.session.execute(stmt)]


# --- sales --------------------------------------------------------------------------


def _invoice_to_domain(record: TaxInvoiceRecord, lines: list[TaxInvoiceLineRecord]) -> TaxInvoice:
    return TaxInvoice(
        id=record.id,
        tenant_id=record.tenant_id,
        business_id=record.business_id,
        doc_type=record.doc_type,
        number=record.number,
        icv=record.icv,
        uuid=record.document_uuid,
        issued_at=record.issued_at,
        issue_date=record.issue_date,
        seller=Seller(
            name_en=record.seller_name_en,
            name_ar=record.seller_name_ar,
            vat_registered=record.seller_vat_registered,
            vat_number=record.seller_vat_number,
            cr_number=record.seller_cr_number,
            address=record.seller_address,
        ),
        lines=[
            InvoiceLine(
                description_en=line.description_en,
                description_ar=line.description_ar,
                quantity=line.quantity,
                unit_price=line.unit_price,
                discount=line.discount,
                net=line.net,
                vat_rate=line.vat_rate,
                vat=line.vat,
                total=line.total,
                service_id=line.service_id,
                provider_id=line.provider_id,
            )
            for line in sorted(lines, key=lambda line: line.line_no)
        ],
        location_id=record.location_id,
        booking_id=record.booking_id,
        customer_id=record.customer_id,
        customer_name=record.customer_name,
        previous_invoice_hash=record.previous_invoice_hash,
        invoice_hash=record.invoice_hash,
        qr=record.qr_tlv_base64,
        original_invoice_id=record.original_invoice_id,
        credit_reason=record.credit_reason,
        issued_by=record.issued_by,
        currency=record.currency,
        created_at=record.created_at,
    )


class SalesRepository(TenantScopedRepository[TaxInvoiceRecord]):
    model = TaxInvoiceRecord

    async def next_number(self, business_id: UUID, series: str = "default") -> tuple[int, str]:
        """Takes the next counter value and the previous document's hash.

        Locks the sequence row until the transaction ends, creating it on first
        use; a rolled-back issue gives its number back with everything else.
        """
        await self.session.execute(
            insert(DocumentSequenceRecord)
            .values(
                id=uuid4(),
                tenant_id=self.tenant_id,
                business_id=business_id,
                series=series,
                next_icv=1,
            )
            .on_conflict_do_nothing(constraint="uq_document_sequences_business_series")
        )
        stmt = (
            select(DocumentSequenceRecord)
            .where(
                DocumentSequenceRecord.tenant_id == self.tenant_id,
                DocumentSequenceRecord.business_id == business_id,
                DocumentSequenceRecord.series == series,
            )
            .with_for_update()
        )
        record = (await self.session.execute(stmt)).scalar_one()
        return record.next_icv, record.last_invoice_hash or ""

    async def advance_number(
        self, business_id: UUID, *, icv: int, invoice_hash: str, series: str = "default"
    ) -> None:
        stmt = select(DocumentSequenceRecord).where(
            DocumentSequenceRecord.tenant_id == self.tenant_id,
            DocumentSequenceRecord.business_id == business_id,
            DocumentSequenceRecord.series == series,
        )
        record = (await self.session.execute(stmt)).scalar_one()
        if record.next_icv != icv:
            raise ValueError("The document counter moved while this document was issued.")
        record.next_icv = icv + 1
        record.last_invoice_hash = invoice_hash
        await self.session.flush()

    async def add_invoice(self, invoice: TaxInvoice, *, hash_basis: str) -> None:
        self.add(
            TaxInvoiceRecord(
                id=invoice.id,
                tenant_id=invoice.tenant_id,
                business_id=invoice.business_id,
                doc_type=invoice.doc_type,
                number=invoice.number,
                icv=invoice.icv,
                document_uuid=invoice.uuid,
                issued_at=invoice.issued_at,
                issue_date=invoice.issue_date,
                location_id=invoice.location_id,
                booking_id=invoice.booking_id,
                customer_id=invoice.customer_id,
                customer_name=invoice.customer_name,
                seller_name_en=invoice.seller.name_en,
                seller_name_ar=invoice.seller.name_ar,
                seller_vat_registered=invoice.seller.vat_registered,
                seller_vat_number=invoice.seller.vat_number,
                seller_cr_number=invoice.seller.cr_number,
                seller_address=invoice.seller.address,
                subtotal=invoice.subtotal,
                discount_total=invoice.discount_total,
                vat_total=invoice.vat_total,
                total=invoice.total,
                currency=invoice.currency,
                previous_invoice_hash=invoice.previous_invoice_hash,
                invoice_hash=invoice.invoice_hash,
                hash_basis=hash_basis,
                qr_tlv_base64=invoice.qr,
                original_invoice_id=invoice.original_invoice_id,
                credit_reason=invoice.credit_reason,
                issued_by=invoice.issued_by,
            )
        )
        await self.session.flush()
        for number, line in enumerate(invoice.lines, start=1):
            self.session.add(
                TaxInvoiceLineRecord(
                    tenant_id=invoice.tenant_id,
                    invoice_id=invoice.id,
                    line_no=number,
                    description_en=line.description_en,
                    description_ar=line.description_ar,
                    quantity=line.quantity,
                    unit_price=line.unit_price,
                    discount=line.discount,
                    net=line.net,
                    vat_rate=line.vat_rate,
                    vat=line.vat,
                    total=line.total,
                    service_id=line.service_id,
                    provider_id=line.provider_id,
                )
            )
        await self.session.flush()

    async def _hydrate(self, records: list[TaxInvoiceRecord]) -> list[TaxInvoice]:
        if not records:
            return []
        stmt = select(TaxInvoiceLineRecord).where(
            TaxInvoiceLineRecord.tenant_id == self.tenant_id,
            TaxInvoiceLineRecord.invoice_id.in_([r.id for r in records]),
        )
        lines: dict[UUID, list[TaxInvoiceLineRecord]] = {}
        for line in (await self.session.execute(stmt)).scalars().all():
            lines.setdefault(line.invoice_id, []).append(line)
        return [_invoice_to_domain(r, lines.get(r.id, [])) for r in records]

    async def get_invoice(self, invoice_id: UUID) -> TaxInvoice | None:
        record = await super().get(invoice_id)
        return (await self._hydrate([record]))[0] if record else None

    async def invoice_for_booking(self, booking_id: UUID) -> TaxInvoice | None:
        stmt = self._scope(
            select(TaxInvoiceRecord).where(
                TaxInvoiceRecord.booking_id == booking_id,
                TaxInvoiceRecord.doc_type == DocumentType.INVOICE,
            )
        )
        record = (await self.session.execute(stmt)).scalar_one_or_none()
        return (await self._hydrate([record]))[0] if record else None

    async def invoiced_booking_ids(self, booking_ids: list[UUID]) -> set[UUID]:
        if not booking_ids:
            return set()
        stmt = self._scope(
            select(TaxInvoiceRecord.booking_id).where(
                TaxInvoiceRecord.booking_id.in_(booking_ids),
                TaxInvoiceRecord.doc_type == DocumentType.INVOICE,
            )
        )
        return {row for row in (await self.session.execute(stmt)).scalars().all() if row}

    async def credit_notes_for(self, invoice_id: UUID) -> list[TaxInvoice]:
        stmt = self._scope(
            select(TaxInvoiceRecord).where(TaxInvoiceRecord.original_invoice_id == invoice_id)
        ).order_by(TaxInvoiceRecord.icv)
        return await self._hydrate(list((await self.session.execute(stmt)).scalars().all()))

    async def list_documents(
        self,
        business_id: UUID,
        *,
        date_from: date | None,
        date_to: date | None,
        doc_type: DocumentType | None,
        location_id: UUID | None,
        limit: int,
        offset: int,
    ) -> list[TaxInvoice]:
        stmt = self._scope(
            select(TaxInvoiceRecord).where(TaxInvoiceRecord.business_id == business_id)
        )
        if date_from is not None:
            stmt = stmt.where(TaxInvoiceRecord.issue_date >= date_from)
        if date_to is not None:
            stmt = stmt.where(TaxInvoiceRecord.issue_date <= date_to)
        if doc_type is not None:
            stmt = stmt.where(TaxInvoiceRecord.doc_type == doc_type)
        if location_id is not None:
            stmt = stmt.where(TaxInvoiceRecord.location_id == location_id)
        stmt = stmt.order_by(TaxInvoiceRecord.icv.desc()).limit(limit).offset(offset)
        return await self._hydrate(list((await self.session.execute(stmt)).scalars().all()))

    async def unpaid_invoice_ids(self, business_id: UUID, *, limit: int) -> list[UUID]:
        """Invoices whose payments and credit notes do not yet cover their total."""
        paid = (
            select(func.coalesce(func.sum(SalePaymentRecord.amount), 0))
            .where(
                SalePaymentRecord.invoice_id == TaxInvoiceRecord.id,
                SalePaymentRecord.kind == PaymentKind.PAYMENT,
            )
            .correlate(TaxInvoiceRecord)
            .scalar_subquery()
        )
        credit = aliased(TaxInvoiceRecord)
        credited = (
            select(func.coalesce(func.sum(credit.total), 0))
            .where(credit.original_invoice_id == TaxInvoiceRecord.id)
            .correlate(TaxInvoiceRecord)
            .scalar_subquery()
        )
        stmt = (
            self._scope(
                select(TaxInvoiceRecord.id).where(
                    TaxInvoiceRecord.business_id == business_id,
                    TaxInvoiceRecord.doc_type == DocumentType.INVOICE,
                    TaxInvoiceRecord.total > paid + credited,
                )
            )
            .order_by(TaxInvoiceRecord.icv.desc())
            .limit(limit)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    # payments and tips

    async def add_payment(self, record: SalePaymentRecord) -> SalePaymentRecord:
        self.session.add(record)
        await self.session.flush()
        return record

    async def payments_for(self, invoice_id: UUID) -> list[SalePaymentRecord]:
        stmt = (
            select(SalePaymentRecord)
            .where(
                SalePaymentRecord.tenant_id == self.tenant_id,
                SalePaymentRecord.invoice_id == invoice_id,
            )
            .order_by(SalePaymentRecord.received_at)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def applied_online(self, payment_ids: list[UUID]) -> dict[UUID, Decimal]:
        """How much of each online payment is already applied to invoices."""
        if not payment_ids:
            return {}
        stmt = (
            select(SalePaymentRecord.payment_id, func.sum(SalePaymentRecord.amount))
            .where(
                SalePaymentRecord.tenant_id == self.tenant_id,
                SalePaymentRecord.payment_id.in_(payment_ids),
                SalePaymentRecord.kind == PaymentKind.PAYMENT,
            )
            .group_by(SalePaymentRecord.payment_id)
        )
        return {row[0]: _fils(row[1]) for row in await self.session.execute(stmt)}

    async def online_refund_recorded(self, refund_id: UUID) -> bool:
        stmt = select(SalePaymentRecord.id).where(
            SalePaymentRecord.tenant_id == self.tenant_id,
            SalePaymentRecord.payment_id == refund_id,
            SalePaymentRecord.kind == PaymentKind.REFUND,
        )
        return (await self.session.execute(stmt.limit(1))).first() is not None

    async def add_tip(self, record: SaleTipRecord) -> SaleTipRecord:
        self.session.add(record)
        await self.session.flush()
        return record

    async def tips_for(self, invoice_id: UUID) -> list[SaleTipRecord]:
        stmt = select(SaleTipRecord).where(
            SaleTipRecord.tenant_id == self.tenant_id, SaleTipRecord.invoice_id == invoice_id
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def sales_totals(
        self, business_id: UUID, *, date_from: date, date_to: date
    ) -> dict[str, Decimal]:
        """Documents issued in a range, summed by type, and payments by tender."""
        docs = (
            select(
                TaxInvoiceRecord.doc_type,
                func.coalesce(func.sum(TaxInvoiceRecord.subtotal), 0),
                func.coalesce(func.sum(TaxInvoiceRecord.discount_total), 0),
                func.coalesce(func.sum(TaxInvoiceRecord.vat_total), 0),
                func.coalesce(func.sum(TaxInvoiceRecord.total), 0),
                func.count(TaxInvoiceRecord.id),
            )
            .where(
                TaxInvoiceRecord.tenant_id == self.tenant_id,
                TaxInvoiceRecord.business_id == business_id,
                TaxInvoiceRecord.issue_date >= date_from,
                TaxInvoiceRecord.issue_date <= date_to,
            )
            .group_by(TaxInvoiceRecord.doc_type)
        )
        totals: dict[str, Decimal] = {}
        for doc_type, subtotal, discount, vat, total, count in await self.session.execute(docs):
            prefix = str(doc_type)
            totals[f"{prefix}_subtotal"] = _fils(subtotal)
            totals[f"{prefix}_discount"] = _fils(discount)
            totals[f"{prefix}_vat"] = _fils(vat)
            totals[f"{prefix}_total"] = _fils(total)
            totals[f"{prefix}_count"] = Decimal(count)
        tenders = (
            select(
                SalePaymentRecord.tender, SalePaymentRecord.kind, func.sum(SalePaymentRecord.amount)
            )
            .where(
                SalePaymentRecord.tenant_id == self.tenant_id,
                SalePaymentRecord.business_id == business_id,
                func.date(SalePaymentRecord.received_at) >= date_from,
                func.date(SalePaymentRecord.received_at) <= date_to,
            )
            .group_by(SalePaymentRecord.tender, SalePaymentRecord.kind)
        )
        for tender, kind, amount in await self.session.execute(tenders):
            totals[f"{kind}_{tender}"] = _fils(amount)
        tips = select(func.coalesce(func.sum(SaleTipRecord.amount), 0)).where(
            SaleTipRecord.tenant_id == self.tenant_id,
            SaleTipRecord.business_id == business_id,
            func.date(SaleTipRecord.received_at) >= date_from,
            func.date(SaleTipRecord.received_at) <= date_to,
        )
        totals["tips"] = _fils((await self.session.execute(tips)).scalar_one())
        return totals


# --- cash drawer ---------------------------------------------------------------------


def _session_to_domain(record: CashDrawerSessionRecord) -> CashDrawerSession:
    return CashDrawerSession(
        id=record.id,
        tenant_id=record.tenant_id,
        business_id=record.business_id,
        location_id=record.location_id,
        opened_by=record.opened_by,
        opened_at=record.opened_at,
        opening_float=record.opening_float,
        status=record.status,
        closed_by=record.closed_by,
        closed_at=record.closed_at,
        expected_amount=record.expected_amount,
        counted_amount=record.counted_amount,
        denominations=record.denominations,
        note=record.note,
    )


class CashDrawerRepository(TenantScopedRepository[CashDrawerSessionRecord]):
    model = CashDrawerSessionRecord

    async def open_session(self, session_: CashDrawerSession) -> CashDrawerSession:
        record = CashDrawerSessionRecord(
            id=session_.id,
            tenant_id=session_.tenant_id,
            business_id=session_.business_id,
            location_id=session_.location_id,
            status=session_.status,
            opened_by=session_.opened_by,
            opened_at=session_.opened_at,
            opening_float=session_.opening_float,
        )
        self.add(record)
        await self.session.flush()
        return _session_to_domain(record)

    async def get_session(
        self, session_id: UUID, *, lock: bool = False
    ) -> CashDrawerSession | None:
        stmt = self._scope(
            select(CashDrawerSessionRecord).where(CashDrawerSessionRecord.id == session_id)
        )
        if lock:
            stmt = stmt.with_for_update()
        record = (await self.session.execute(stmt)).scalar_one_or_none()
        return _session_to_domain(record) if record else None

    async def open_for_location(self, location_id: UUID) -> CashDrawerSession | None:
        stmt = self._scope(
            select(CashDrawerSessionRecord).where(
                CashDrawerSessionRecord.location_id == location_id,
                CashDrawerSessionRecord.status == DrawerStatus.OPEN,
            )
        )
        record = (await self.session.execute(stmt)).scalar_one_or_none()
        return _session_to_domain(record) if record else None

    async def list_sessions(
        self, business_id: UUID, *, location_id: UUID | None, limit: int
    ) -> list[CashDrawerSession]:
        stmt = self._scope(
            select(CashDrawerSessionRecord).where(
                CashDrawerSessionRecord.business_id == business_id
            )
        )
        if location_id is not None:
            stmt = stmt.where(CashDrawerSessionRecord.location_id == location_id)
        stmt = stmt.order_by(CashDrawerSessionRecord.opened_at.desc()).limit(limit)
        return [_session_to_domain(r) for r in (await self.session.execute(stmt)).scalars().all()]

    async def save(self, session_: CashDrawerSession) -> CashDrawerSession:
        record = await super().get(session_.id)
        if record is None:
            raise ValueError(f"Cash drawer session {session_.id} vanished mid-transaction.")
        record.status = session_.status
        record.closed_by = session_.closed_by
        record.closed_at = session_.closed_at
        record.expected_amount = session_.expected_amount
        record.counted_amount = session_.counted_amount
        record.denominations = session_.denominations
        record.note = session_.note
        await self.session.flush()
        return _session_to_domain(record)

    async def add_movement(self, record: CashDrawerMovementRecord) -> CashDrawerMovementRecord:
        self.session.add(record)
        await self.session.flush()
        return record

    async def movements(self, session_id: UUID) -> list[CashDrawerMovementRecord]:
        stmt = (
            select(CashDrawerMovementRecord)
            .where(
                CashDrawerMovementRecord.tenant_id == self.tenant_id,
                CashDrawerMovementRecord.session_id == session_id,
            )
            .order_by(CashDrawerMovementRecord.moved_at)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def cash_totals(self, session_id: UUID) -> dict[str, Decimal]:
        """Cash the till took and gave back in this session, by kind."""
        payments = (
            select(SalePaymentRecord.kind, func.sum(SalePaymentRecord.amount))
            .where(
                SalePaymentRecord.tenant_id == self.tenant_id,
                SalePaymentRecord.drawer_session_id == session_id,
                SalePaymentRecord.tender == Tender.CASH,
            )
            .group_by(SalePaymentRecord.kind)
        )
        totals = {
            f"sale_{kind}": _fils(amount) for kind, amount in await self.session.execute(payments)
        }
        tips = select(func.coalesce(func.sum(SaleTipRecord.amount), 0)).where(
            SaleTipRecord.tenant_id == self.tenant_id,
            SaleTipRecord.drawer_session_id == session_id,
            SaleTipRecord.tender == Tender.CASH,
        )
        totals["tips"] = _fils((await self.session.execute(tips)).scalar_one())
        moves = (
            select(CashDrawerMovementRecord.kind, func.sum(CashDrawerMovementRecord.amount))
            .where(
                CashDrawerMovementRecord.tenant_id == self.tenant_id,
                CashDrawerMovementRecord.session_id == session_id,
            )
            .group_by(CashDrawerMovementRecord.kind)
        )
        for kind, amount in await self.session.execute(moves):
            totals[str(kind)] = _fils(amount)
        return totals


# --- expenses --------------------------------------------------------------------

_SUPPLIER_FIELDS = ("name_en", "name_ar", "vat_number", "cr_number", "phone", "email", "is_active")
_EXPENSE_FIELDS = (
    "expense_date",
    "account_id",
    "description",
    "total",
    "vat",
    "vat_reclaimable",
    "supplier_id",
    "location_id",
    "supplier_invoice_number",
    "due_date",
    "paid_from_account_id",
    "status",
    "recurring_id",
    "occurrence_date",
    "created_by",
    "voided_at",
    "void_reason",
)
_RECURRING_FIELDS = (
    "account_id",
    "description",
    "total",
    "frequency",
    "day_of_month",
    "next_run_on",
    "supplier_id",
    "location_id",
    "vat",
    "supplier_invoice_number",
    "paid_from_account_id",
    "end_on",
    "active",
)


def _copy(source: object, names: tuple[str, ...]) -> dict[str, object]:
    return {name: getattr(source, name) for name in names}


def _supplier(record: SupplierRecord) -> Supplier:
    return Supplier(
        id=record.id,
        tenant_id=record.tenant_id,
        business_id=record.business_id,
        **_copy(record, _SUPPLIER_FIELDS),  # type: ignore[arg-type]
    )


def _expense(record: ExpenseRecord) -> Expense:
    return Expense(
        id=record.id,
        tenant_id=record.tenant_id,
        business_id=record.business_id,
        created_at=record.created_at,
        **_copy(record, _EXPENSE_FIELDS),  # type: ignore[arg-type]
    )


def _recurring(record: RecurringExpenseRecord) -> RecurringExpense:
    return RecurringExpense(
        id=record.id,
        tenant_id=record.tenant_id,
        business_id=record.business_id,
        **_copy(record, _RECURRING_FIELDS),  # type: ignore[arg-type]
    )


class ExpenseRepository(TenantScopedRepository[ExpenseRecord]):
    model = ExpenseRecord

    # suppliers

    async def add_supplier(self, supplier: Supplier) -> Supplier:
        record = SupplierRecord(
            id=supplier.id,
            tenant_id=supplier.tenant_id,
            business_id=supplier.business_id,
            **_copy(supplier, _SUPPLIER_FIELDS),
        )
        self.session.add(record)
        await self.session.flush()
        return _supplier(record)

    async def get_supplier(self, supplier_id: UUID) -> Supplier | None:
        stmt = select(SupplierRecord).where(
            SupplierRecord.tenant_id == self.tenant_id, SupplierRecord.id == supplier_id
        )
        record = (await self.session.execute(stmt)).scalar_one_or_none()
        return _supplier(record) if record else None

    async def save_supplier(self, supplier: Supplier) -> Supplier:
        stmt = select(SupplierRecord).where(
            SupplierRecord.tenant_id == self.tenant_id, SupplierRecord.id == supplier.id
        )
        record = (await self.session.execute(stmt)).scalar_one()
        for name in _SUPPLIER_FIELDS:
            setattr(record, name, getattr(supplier, name))
        await self.session.flush()
        return _supplier(record)

    async def list_suppliers(self, business_id: UUID) -> list[Supplier]:
        stmt = (
            select(SupplierRecord)
            .where(
                SupplierRecord.tenant_id == self.tenant_id,
                SupplierRecord.business_id == business_id,
            )
            .order_by(SupplierRecord.name_en)
        )
        return [_supplier(r) for r in (await self.session.execute(stmt)).scalars().all()]

    # expenses

    async def add_expense(self, expense: Expense) -> Expense:
        record = ExpenseRecord(
            id=expense.id,
            tenant_id=expense.tenant_id,
            business_id=expense.business_id,
            **_copy(expense, _EXPENSE_FIELDS),
        )
        self.add(record)
        await self.session.flush()
        return _expense(record)

    async def get_expense(self, expense_id: UUID) -> Expense | None:
        record = await super().get(expense_id)
        return _expense(record) if record else None

    async def save_expense(self, expense: Expense) -> Expense:
        record = await super().get(expense.id)
        if record is None:
            raise ValueError(f"Expense {expense.id} vanished mid-transaction.")
        record.status = expense.status
        record.voided_at = expense.voided_at
        record.void_reason = expense.void_reason
        await self.session.flush()
        return _expense(record)

    async def list_expenses(
        self,
        business_id: UUID,
        *,
        date_from: date | None,
        date_to: date | None,
        supplier_id: UUID | None,
        account_id: UUID | None,
        unpaid_only: bool,
        limit: int,
        offset: int,
    ) -> list[Expense]:
        stmt = self._scope(select(ExpenseRecord).where(ExpenseRecord.business_id == business_id))
        if date_from is not None:
            stmt = stmt.where(ExpenseRecord.expense_date >= date_from)
        if date_to is not None:
            stmt = stmt.where(ExpenseRecord.expense_date <= date_to)
        if supplier_id is not None:
            stmt = stmt.where(ExpenseRecord.supplier_id == supplier_id)
        if account_id is not None:
            stmt = stmt.where(ExpenseRecord.account_id == account_id)
        if unpaid_only:
            paid = (
                select(func.coalesce(func.sum(ExpensePaymentRecord.amount), 0))
                .where(ExpensePaymentRecord.expense_id == ExpenseRecord.id)
                .correlate(ExpenseRecord)
                .scalar_subquery()
            )
            stmt = stmt.where(
                ExpenseRecord.paid_from_account_id.is_(None),
                ExpenseRecord.status == ExpenseStatus.RECORDED,
                ExpenseRecord.total > paid,
            )
        stmt = (
            stmt.order_by(ExpenseRecord.expense_date.desc(), ExpenseRecord.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return [_expense(r) for r in (await self.session.execute(stmt)).scalars().all()]

    async def occurrence_exists(self, recurring_id: UUID, occurrence: date) -> bool:
        stmt = self._scope(
            select(ExpenseRecord.id).where(
                ExpenseRecord.recurring_id == recurring_id,
                ExpenseRecord.occurrence_date == occurrence,
            )
        )
        return (await self.session.execute(stmt.limit(1))).first() is not None

    # payments

    async def add_payment(self, record: ExpensePaymentRecord) -> ExpensePaymentRecord:
        self.session.add(record)
        await self.session.flush()
        return record

    async def payments_for(self, expense_id: UUID) -> list[ExpensePaymentRecord]:
        stmt = (
            select(ExpensePaymentRecord)
            .where(
                ExpensePaymentRecord.tenant_id == self.tenant_id,
                ExpensePaymentRecord.expense_id == expense_id,
            )
            .order_by(ExpensePaymentRecord.paid_on)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def paid_totals(self, expense_ids: list[UUID]) -> dict[UUID, Decimal]:
        if not expense_ids:
            return {}
        stmt = (
            select(ExpensePaymentRecord.expense_id, func.sum(ExpensePaymentRecord.amount))
            .where(
                ExpensePaymentRecord.tenant_id == self.tenant_id,
                ExpensePaymentRecord.expense_id.in_(expense_ids),
            )
            .group_by(ExpensePaymentRecord.expense_id)
        )
        return {row[0]: _fils(row[1]) for row in await self.session.execute(stmt)}

    # receipts

    async def add_receipt(self, record: ExpenseReceiptRecord) -> ExpenseReceiptRecord:
        self.session.add(record)
        await self.session.flush()
        return record

    async def receipts_for(self, expense_id: UUID) -> list[ExpenseReceiptRecord]:
        stmt = (
            select(ExpenseReceiptRecord)
            .where(
                ExpenseReceiptRecord.tenant_id == self.tenant_id,
                ExpenseReceiptRecord.expense_id == expense_id,
            )
            .order_by(ExpenseReceiptRecord.created_at)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def get_receipt(self, receipt_id: UUID) -> ExpenseReceiptRecord | None:
        stmt = select(ExpenseReceiptRecord).where(
            ExpenseReceiptRecord.tenant_id == self.tenant_id, ExpenseReceiptRecord.id == receipt_id
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    # recurring

    async def add_recurring(self, recurring: RecurringExpense) -> RecurringExpense:
        record = RecurringExpenseRecord(
            id=recurring.id,
            tenant_id=recurring.tenant_id,
            business_id=recurring.business_id,
            **_copy(recurring, _RECURRING_FIELDS),
        )
        self.session.add(record)
        await self.session.flush()
        return _recurring(record)

    async def get_recurring(
        self, recurring_id: UUID, *, lock: bool = False
    ) -> RecurringExpense | None:
        stmt = select(RecurringExpenseRecord).where(
            RecurringExpenseRecord.tenant_id == self.tenant_id,
            RecurringExpenseRecord.id == recurring_id,
        )
        if lock:
            stmt = stmt.with_for_update()
        record = (await self.session.execute(stmt)).scalar_one_or_none()
        return _recurring(record) if record else None

    async def save_recurring(self, recurring: RecurringExpense) -> RecurringExpense:
        stmt = select(RecurringExpenseRecord).where(
            RecurringExpenseRecord.tenant_id == self.tenant_id,
            RecurringExpenseRecord.id == recurring.id,
        )
        record = (await self.session.execute(stmt)).scalar_one()
        for name in _RECURRING_FIELDS:
            setattr(record, name, getattr(recurring, name))
        await self.session.flush()
        return _recurring(record)

    async def list_recurring(
        self, business_id: UUID, *, due_by: date | None = None
    ) -> list[RecurringExpense]:
        stmt = select(RecurringExpenseRecord).where(
            RecurringExpenseRecord.tenant_id == self.tenant_id,
            RecurringExpenseRecord.business_id == business_id,
        )
        if due_by is not None:
            stmt = stmt.where(
                RecurringExpenseRecord.active.is_(True),
                RecurringExpenseRecord.next_run_on <= due_by,
            )
        stmt = stmt.order_by(RecurringExpenseRecord.next_run_on)
        return [_recurring(r) for r in (await self.session.execute(stmt)).scalars().all()]

    async def expenses_by_account(
        self, business_id: UUID, *, date_from: date, date_to: date
    ) -> list[tuple[UUID, Decimal, Decimal, int]]:
        """Recorded expenses in a range: (account, cost, reclaimable VAT, count)."""
        cost = case(
            (ExpenseRecord.vat_reclaimable.is_(True), ExpenseRecord.total - ExpenseRecord.vat),
            else_=ExpenseRecord.total,
        )
        vat = case((ExpenseRecord.vat_reclaimable.is_(True), ExpenseRecord.vat), else_=0)
        stmt = (
            select(ExpenseRecord.account_id, func.sum(cost), func.sum(vat), func.count())
            .where(
                ExpenseRecord.tenant_id == self.tenant_id,
                ExpenseRecord.business_id == business_id,
                ExpenseRecord.status == ExpenseStatus.RECORDED,
                ExpenseRecord.expense_date >= date_from,
                ExpenseRecord.expense_date <= date_to,
            )
            .group_by(ExpenseRecord.account_id)
        )
        return [
            (row[0], _fils(row[1]), _fils(row[2]), int(row[3]))
            for row in await self.session.execute(stmt)
        ]


# --- VAT -----------------------------------------------------------------------------

_SALES_GROUPS = (
    AccountGroup.REVENUE,
    AccountGroup.CONTRA_REVENUE,
    AccountGroup.CURRENT_LIABILITY,
    AccountGroup.NON_CURRENT_LIABILITY,
)


def _vat_return(record: VatReturnRecord) -> VatReturn:
    return VatReturn(
        id=record.id,
        tenant_id=record.tenant_id,
        business_id=record.business_id,
        period_start=record.period_start,
        period_end=record.period_end,
        figures=record.figures,
        output_vat=record.output_vat,
        input_vat=record.input_vat,
        net_vat=record.net_vat,
        credit_used=record.credit_used,
        payable=record.payable,
        carried_forward=record.carried_forward,
        status=record.status,
        filed_by=record.filed_by,
        filed_at=record.filed_at,
        paid_at=record.paid_at,
    )


class VatRepository(TenantScopedRepository[VatReturnRecord]):
    model = VatReturnRecord

    async def tagged_totals(
        self, business_id: UUID, *, date_from: date, date_to: date
    ) -> list[TaggedTotal]:
        """Standard-rated base and tax lines in a period, by side and kind."""
        is_sales = LedgerAccountRecord.group.in_(_SALES_GROUPS)
        is_adjustment = case(
            (is_sales, JournalEntryRecord.source_type == SourceType.CREDIT_NOTE),
            else_=JournalEntryRecord.source_type == SourceType.REVERSAL,
        )
        amount = case(
            (is_sales, JournalLineRecord.credit - JournalLineRecord.debit),
            else_=JournalLineRecord.debit - JournalLineRecord.credit,
        )
        stmt = (
            select(is_sales, JournalLineRecord.tax_role, is_adjustment, func.sum(amount))
            .join(LedgerAccountRecord, LedgerAccountRecord.id == JournalLineRecord.account_id)
            .join(JournalEntryRecord, JournalEntryRecord.id == JournalLineRecord.entry_id)
            .where(
                JournalLineRecord.tenant_id == self.tenant_id,
                JournalLineRecord.business_id == business_id,
                JournalLineRecord.tax_code == TaxCode.STANDARD,
                JournalLineRecord.posting_date >= date_from,
                JournalLineRecord.posting_date <= date_to,
                # The return's own settlement moves VAT between accounts; it
                # is not a supply.
                JournalEntryRecord.source_type != SourceType.VAT_SETTLEMENT,
            )
            .group_by(is_sales, JournalLineRecord.tax_role, is_adjustment)
        )
        return [
            TaggedTotal(
                side=VatSide.SALES if row[0] else VatSide.PURCHASES,
                role=str(row[1]),
                is_adjustment=bool(row[2]),
                amount=_fils(row[3]),
            )
            for row in await self.session.execute(stmt)
        ]

    async def revenue_between(
        self, business_id: UUID, *, date_from: date, date_to: date
    ) -> Decimal:
        """Revenue net of discounts and returns, for the registration threshold."""
        stmt = (
            select(func.coalesce(func.sum(JournalLineRecord.credit - JournalLineRecord.debit), 0))
            .join(LedgerAccountRecord, LedgerAccountRecord.id == JournalLineRecord.account_id)
            .where(
                JournalLineRecord.tenant_id == self.tenant_id,
                JournalLineRecord.business_id == business_id,
                LedgerAccountRecord.group.in_((AccountGroup.REVENUE, AccountGroup.CONTRA_REVENUE)),
                JournalLineRecord.posting_date >= date_from,
                JournalLineRecord.posting_date <= date_to,
            )
        )
        return _fils((await self.session.execute(stmt)).scalar_one())

    async def add_return(self, vat_return: VatReturn) -> VatReturn:
        record = VatReturnRecord(
            id=vat_return.id,
            tenant_id=vat_return.tenant_id,
            business_id=vat_return.business_id,
            period_start=vat_return.period_start,
            period_end=vat_return.period_end,
            status=vat_return.status,
            figures=vat_return.figures,
            output_vat=vat_return.output_vat,
            input_vat=vat_return.input_vat,
            net_vat=vat_return.net_vat,
            credit_used=vat_return.credit_used,
            payable=vat_return.payable,
            carried_forward=vat_return.carried_forward,
            filed_by=vat_return.filed_by,
            filed_at=vat_return.filed_at,
        )
        self.add(record)
        await self.session.flush()
        return _vat_return(record)

    async def get_return(self, return_id: UUID) -> VatReturn | None:
        record = await super().get(return_id)
        return _vat_return(record) if record else None

    async def find_return(self, business_id: UUID, period_start: date) -> VatReturn | None:
        stmt = self._scope(
            select(VatReturnRecord).where(
                VatReturnRecord.business_id == business_id,
                VatReturnRecord.period_start == period_start,
            )
        )
        record = (await self.session.execute(stmt)).scalar_one_or_none()
        return _vat_return(record) if record else None

    async def mark_paid(self, return_id: UUID, *, at: datetime) -> VatReturn:
        record = await super().get(return_id)
        if record is None:
            raise ValueError(f"VAT return {return_id} vanished mid-transaction.")
        record.status = VatReturnStatus.PAID
        record.paid_at = at
        await self.session.flush()
        return _vat_return(record)

    async def list_returns(self, business_id: UUID) -> list[VatReturn]:
        stmt = self._scope(
            select(VatReturnRecord).where(VatReturnRecord.business_id == business_id)
        ).order_by(VatReturnRecord.period_start.desc())
        return [_vat_return(r) for r in (await self.session.execute(stmt)).scalars().all()]


# --- provider commission ---------------------------------------------------------------


def _rule(record: ProviderCommissionRuleRecord) -> CommissionRule:
    return CommissionRule(
        id=record.id,
        tenant_id=record.tenant_id,
        business_id=record.business_id,
        provider_id=record.provider_id,
        basis=record.basis,
        effective_from=record.effective_from,
        service_id=record.service_id,
        rate_pct=record.rate_pct,
        fixed_amount=record.fixed_amount,
        superseded_on=record.superseded_on,
    )


class CommissionRepository(TenantScopedRepository[ProviderCommissionRuleRecord]):
    model = ProviderCommissionRuleRecord

    async def rules_for(self, business_id: UUID, provider_id: UUID) -> list[CommissionRule]:
        stmt = self._scope(
            select(ProviderCommissionRuleRecord).where(
                ProviderCommissionRuleRecord.business_id == business_id,
                ProviderCommissionRuleRecord.provider_id == provider_id,
            )
        ).order_by(ProviderCommissionRuleRecord.effective_from)
        return [_rule(r) for r in (await self.session.execute(stmt)).scalars().all()]

    async def replace_rules(
        self, business_id: UUID, provider_id: UUID, rules: list[CommissionRule], *, from_day: date
    ) -> None:
        """Supersedes the rules in force from `from_day` and adds `rules`."""
        stmt = self._scope(
            select(ProviderCommissionRuleRecord).where(
                ProviderCommissionRuleRecord.business_id == business_id,
                ProviderCommissionRuleRecord.provider_id == provider_id,
                ProviderCommissionRuleRecord.superseded_on.is_(None),
            )
        )
        for record in (await self.session.execute(stmt)).scalars().all():
            if record.effective_from >= from_day:
                # Not yet in force: replaced outright, as if never set.
                record.superseded_on = record.effective_from
            else:
                record.superseded_on = from_day
        for rule in rules:
            self.add(
                ProviderCommissionRuleRecord(
                    id=rule.id,
                    tenant_id=rule.tenant_id,
                    business_id=rule.business_id,
                    provider_id=rule.provider_id,
                    service_id=rule.service_id,
                    basis=rule.basis,
                    rate_pct=rule.rate_pct,
                    fixed_amount=rule.fixed_amount,
                    effective_from=rule.effective_from,
                )
            )
        await self.session.flush()

    async def accruals_for_document(
        self, document_id: UUID
    ) -> list[ProviderCommissionAccrualRecord]:
        stmt = select(ProviderCommissionAccrualRecord).where(
            ProviderCommissionAccrualRecord.tenant_id == self.tenant_id,
            ProviderCommissionAccrualRecord.document_id == document_id,
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def add_accrual(
        self, record: ProviderCommissionAccrualRecord
    ) -> ProviderCommissionAccrualRecord | None:
        """Inserts once per document line; None if that line already accrued."""
        stmt = (
            insert(ProviderCommissionAccrualRecord)
            .values(
                id=record.id,
                tenant_id=record.tenant_id,
                business_id=record.business_id,
                provider_id=record.provider_id,
                document_id=record.document_id,
                line_no=record.line_no,
                rule_id=record.rule_id,
                base_amount=record.base_amount,
                amount=record.amount,
                accrued_on=record.accrued_on,
            )
            .on_conflict_do_nothing(constraint="uq_provider_commission_accruals_line")
            .returning(ProviderCommissionAccrualRecord.id)
        )
        inserted = (await self.session.execute(stmt)).scalar_one_or_none()
        return record if inserted else None

    async def unpaid_accruals(
        self, business_id: UUID, provider_id: UUID, *, through: date
    ) -> list[ProviderCommissionAccrualRecord]:
        paid = select(ProviderPayoutItemRecord.accrual_id).where(
            ProviderPayoutItemRecord.tenant_id == self.tenant_id,
            ProviderPayoutItemRecord.accrual_id.is_not(None),
        )
        stmt = (
            select(ProviderCommissionAccrualRecord)
            .where(
                ProviderCommissionAccrualRecord.tenant_id == self.tenant_id,
                ProviderCommissionAccrualRecord.business_id == business_id,
                ProviderCommissionAccrualRecord.provider_id == provider_id,
                ProviderCommissionAccrualRecord.accrued_on <= through,
                ProviderCommissionAccrualRecord.id.not_in(paid),
            )
            .order_by(ProviderCommissionAccrualRecord.accrued_on)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def unpaid_tips(
        self, business_id: UUID, provider_id: UUID, *, through: date
    ) -> list[SaleTipRecord]:
        paid = select(ProviderPayoutItemRecord.tip_id).where(
            ProviderPayoutItemRecord.tenant_id == self.tenant_id,
            ProviderPayoutItemRecord.tip_id.is_not(None),
        )
        stmt = (
            select(SaleTipRecord)
            .where(
                SaleTipRecord.tenant_id == self.tenant_id,
                SaleTipRecord.business_id == business_id,
                SaleTipRecord.provider_id == provider_id,
                func.date(SaleTipRecord.received_at) <= through,
                SaleTipRecord.id.not_in(paid),
            )
            .order_by(SaleTipRecord.received_at)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def add_payout(
        self,
        payout: ProviderPayoutRecord,
        *,
        accrual_ids: list[UUID],
        tip_ids: list[UUID],
    ) -> ProviderPayoutRecord:
        self.session.add(payout)
        await self.session.flush()
        for accrual_id in accrual_ids:
            self.session.add(
                ProviderPayoutItemRecord(
                    tenant_id=self.tenant_id, payout_id=payout.id, accrual_id=accrual_id
                )
            )
        for tip_id in tip_ids:
            self.session.add(
                ProviderPayoutItemRecord(
                    tenant_id=self.tenant_id, payout_id=payout.id, tip_id=tip_id
                )
            )
        await self.session.flush()
        return payout

    async def list_payouts(
        self, business_id: UUID, *, provider_id: UUID | None, limit: int
    ) -> list[ProviderPayoutRecord]:
        stmt = select(ProviderPayoutRecord).where(
            ProviderPayoutRecord.tenant_id == self.tenant_id,
            ProviderPayoutRecord.business_id == business_id,
        )
        if provider_id is not None:
            stmt = stmt.where(ProviderPayoutRecord.provider_id == provider_id)
        stmt = stmt.order_by(ProviderPayoutRecord.paid_on.desc()).limit(limit)
        return list((await self.session.execute(stmt)).scalars().all())

    async def totals_by_provider(
        self, business_id: UUID, *, date_from: date, date_to: date
    ) -> list[tuple[UUID, Decimal, int]]:
        """Commission accrued in a range, net of reversals, per provider."""
        stmt = (
            select(
                ProviderCommissionAccrualRecord.provider_id,
                func.sum(ProviderCommissionAccrualRecord.amount),
                func.count(),
            )
            .where(
                ProviderCommissionAccrualRecord.tenant_id == self.tenant_id,
                ProviderCommissionAccrualRecord.business_id == business_id,
                ProviderCommissionAccrualRecord.accrued_on >= date_from,
                ProviderCommissionAccrualRecord.accrued_on <= date_to,
            )
            .group_by(ProviderCommissionAccrualRecord.provider_id)
        )
        return [(row[0], _fils(row[1]), int(row[2])) for row in await self.session.execute(stmt)]


class UnscopedBooksRepository:
    """Cross-tenant reads for the worker's sweeps. Callers must have opened
    `bypass_tenant_scope`, as the billing and ticket sweepers do."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_books(self) -> list[tuple[UUID, UUID]]:
        """`(tenant_id, business_id)` for every business with books set up."""
        stmt = select(AccountingSettingsRecord.tenant_id, AccountingSettingsRecord.business_id)
        return [(row[0], row[1]) for row in await self.session.execute(stmt)]


__all__ = [
    "AccountingSettingsRepository",
    "CashDrawerRepository",
    "JournalRepository",
    "LedgerAccountRepository",
    "PeriodCloseRepository",
    "ReportRepository",
    "SalesRepository",
    "UnscopedBooksRepository",
]
