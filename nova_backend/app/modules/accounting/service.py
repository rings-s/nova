"""accounting · APPLICATION layer — the ledger's use cases.

Layer rule: domain, repository, events, and other modules' *services*. Must not
import fastapi or another module's models/repository.

Services flush, never commit. The router (or the worker job) owns the
transaction boundary.

Every entry, manual or automatic, goes through `post`: it takes a shared lock
on the business's settings row (so a period close cannot slip between the lock
check and the insert), resolves the posting date against the lock, and inserts
under the journal's unique source key, so a redelivered event posts nothing.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import publish_event
from app.core.exceptions import ValidationDomainError
from app.modules.accounting.chart import STANDARD_CHART
from app.modules.accounting.domain import (
    Account,
    AccountGroup,
    AccountInactiveError,
    AccountingNotSetUpError,
    AccountingSettings,
    BooksAlreadySetUpError,
    CashFlowActivity,
    EntryAlreadyReversedError,
    JournalEntry,
    JournalLine,
    Leg,
    OpeningBalancesAlreadyPostedError,
    SourceType,
    balancing_line,
    resolve_posting_date,
    validate_account_code,
)
from app.modules.accounting.events import BooksClosed, BooksReopened, BooksSetUp
from app.modules.accounting.exceptions import (
    AccountNotFoundError,
    DuplicateAccountCodeError,
    JournalEntryNotFoundError,
)
from app.modules.accounting.models import PeriodCloseRecord
from app.modules.accounting.reports import trial_balance
from app.modules.accounting.repository import (
    AccountingSettingsRepository,
    JournalRepository,
    LedgerAccountRepository,
    PeriodCloseRepository,
    ReportRepository,
)
from app.modules.catalog.service import CatalogService

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EntryView:
    entry: JournalEntry
    reversed: bool


def local_today(settings: AccountingSettings, *, now: datetime | None = None) -> date:
    """Today in the business's own timezone, which is what a posting date means."""
    return (now or datetime.now(UTC)).astimezone(ZoneInfo(settings.timezone)).date()


class AccountingService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        tenant_id: UUID,
        settings: AccountingSettingsRepository,
        accounts: LedgerAccountRepository,
        journal: JournalRepository,
        periods: PeriodCloseRepository,
        reports: ReportRepository,
        catalog: CatalogService,
    ) -> None:
        self.session = session
        self.tenant_id = tenant_id
        self.settings_repo = settings
        self.accounts = accounts
        self.journal = journal
        self.periods = periods
        self.reports = reports
        self.catalog = catalog

    # --- settings -----------------------------------------------------------

    async def _with_catalog(self, settings: AccountingSettings) -> AccountingSettings:
        """Fills in what the books read from the catalog instead of copying.

        The seller's name falls back to the business's own, and the day
        boundary is the branches' timezone (the first branch's, should they
        differ), so the books always agree with what booking uses.
        """
        business = await self.catalog.get_business(settings.business_id)
        settings.business_name_en = business.name_en
        settings.business_name_ar = business.name_ar
        branches = await self.catalog.list_locations(settings.business_id)
        if branches:
            settings.timezone = min(branches, key=lambda b: b.created_at).timezone
        return settings

    async def find_settings(self, business_id: UUID) -> AccountingSettings | None:
        settings = await self.settings_repo.get_for_business(business_id)
        return await self._with_catalog(settings) if settings else None

    async def get_settings(self, business_id: UUID) -> AccountingSettings:
        settings = await self.find_settings(business_id)
        if settings is None:
            raise AccountingNotSetUpError()
        return settings

    async def setup(
        self, business_id: UUID, *, fields: dict[str, Any], actor_id: UUID | None
    ) -> AccountingSettings:
        """Opens a business's books: its tax identity and the standard chart."""
        if await self.find_settings(business_id) is not None:
            raise BooksAlreadySetUpError()
        await self.catalog.get_business(business_id)
        settings = AccountingSettings(
            id=uuid4(), tenant_id=self.tenant_id, business_id=business_id, **fields
        )
        settings.validate()
        saved = await self._with_catalog(await self.settings_repo.add_settings(settings))
        await self.accounts.add_many(
            [
                Account(
                    id=uuid4(),
                    tenant_id=self.tenant_id,
                    business_id=business_id,
                    code=seed.code,
                    name_en=seed.name_en,
                    name_ar=seed.name_ar,
                    group=seed.group,
                    system_key=seed.key,
                    is_cash=seed.is_cash,
                )
                for seed in STANDARD_CHART
            ]
        )
        await publish_event(
            self.session,
            BooksSetUp(
                tenant_id=self.tenant_id,
                business_id=business_id,
                books_start_date=saved.books_start_date,
            ),
        )
        logger.info("books_set_up", extra={"business_id": str(business_id), "actor": str(actor_id)})
        return saved

    async def update_settings(
        self, business_id: UUID, *, changes: dict[str, Any]
    ) -> AccountingSettings:
        settings = await self.get_settings(business_id)
        moves_start = changes.get("books_start_date", settings.books_start_date) != (
            settings.books_start_date
        )
        if moves_start and await self.journal.has_any(business_id):
            raise ValidationDomainError(
                "The books' start date cannot move once entries are posted."
            )
        for name, value in changes.items():
            setattr(settings, name, value)
        settings.validate()
        return await self._with_catalog(await self.settings_repo.save(settings))

    # --- chart of accounts --------------------------------------------------

    async def list_accounts(
        self, business_id: UUID, *, include_inactive: bool = True
    ) -> list[Account]:
        await self.get_settings(business_id)
        return await self.accounts.list_for_business(business_id, include_inactive=include_inactive)

    async def get_account(self, account_id: UUID) -> Account:
        account = await self.accounts.get_account(account_id)
        if account is None:
            raise AccountNotFoundError(account_id)
        return account

    async def create_account(
        self,
        business_id: UUID,
        *,
        code: str,
        name_en: str,
        name_ar: str,
        group: AccountGroup,
        is_cash: bool = False,
        description: str | None = None,
    ) -> Account:
        await self.get_settings(business_id)
        code = validate_account_code(code)
        if await self.accounts.find_by_code(business_id, code) is not None:
            raise DuplicateAccountCodeError(code)
        if is_cash and group is not AccountGroup.CURRENT_ASSET:
            raise ValidationDomainError("Only a current asset can be a cash or bank account.")
        account = Account(
            id=uuid4(),
            tenant_id=self.tenant_id,
            business_id=business_id,
            code=code,
            name_en=name_en,
            name_ar=name_ar,
            group=group,
            is_cash=is_cash,
            description=description,
        )
        account.rename(name_en=name_en, name_ar=name_ar)
        return await self.accounts.add_account(account)

    async def update_account(self, account_id: UUID, *, changes: dict[str, Any]) -> Account:
        account = await self.get_account(account_id)
        if "name_en" in changes or "name_ar" in changes:
            account.rename(
                name_en=changes.get("name_en", account.name_en),
                name_ar=changes.get("name_ar", account.name_ar),
            )
        if "code" in changes and changes["code"] != account.code:
            if account.is_system:
                raise ValidationDomainError("A standard account keeps its code.")
            code = validate_account_code(changes["code"])
            if await self.accounts.find_by_code(account.business_id, code) is not None:
                raise DuplicateAccountCodeError(code)
            account.code = code
        if "group" in changes:
            account.change_group(
                changes["group"], has_entries=await self.accounts.has_entries(account.id)
            )
        if "is_active" in changes:
            account.set_active(changes["is_active"])
        if "description" in changes:
            account.description = changes["description"]
        return await self.accounts.save(account)

    # --- posting ------------------------------------------------------------

    async def post(
        self,
        *,
        business_id: UUID,
        on: date,
        source_type: SourceType,
        source_id: UUID,
        kind: str,
        legs: list[Leg],
        memo: str | None = None,
        activity: CashFlowActivity = CashFlowActivity.OPERATING,
        location_id: UUID | None = None,
        created_by: UUID | None = None,
        manual: bool = False,
        reverses_entry_id: UUID | None = None,
        entry_id: UUID | None = None,
    ) -> JournalEntry | None:
        """Posts one balanced entry, once.

        Automatic callers (`manual=False`) get None for a business whose books
        are not set up, and an entry dated inside a closed period moves to the
        first open day. A person is refused instead.
        """
        settings = await self.settings_repo.lock_for_business(business_id, share=True)
        if settings is None:
            if manual:
                raise AccountingNotSetUpError()
            return None
        settings = await self._with_catalog(settings)

        existing = await self.journal.find_by_source(business_id, source_type, source_id, kind)
        if existing is not None:
            return existing

        lines = await self._resolve(business_id, legs)
        posting_date = resolve_posting_date(settings, on, manual=manual)
        entry = JournalEntry(
            id=entry_id or uuid4(),
            tenant_id=self.tenant_id,
            business_id=business_id,
            posting_date=posting_date,
            source_date=on,
            source_type=source_type,
            source_id=source_id,
            kind=kind,
            lines=lines,
            memo=memo,
            currency=settings.currency,
            cash_flow_activity=activity,
            reverses_entry_id=reverses_entry_id,
            location_id=location_id,
            created_by=created_by,
        )
        if not await self.journal.insert_entry(entry):
            # Lost a race with another delivery of the same event.
            return await self.journal.find_by_source(business_id, source_type, source_id, kind)
        return entry

    async def _resolve(self, business_id: UUID, legs: list[Leg]) -> list[JournalLine]:
        by_key = await self.accounts.by_system_key(business_id)
        by_id: dict[UUID, Account] = {}
        if any(leg.account_id for leg in legs):
            by_id = {a.id: a for a in await self.accounts.list_for_business(business_id)}
        lines = []
        for leg in legs:
            if leg.key is not None:
                account = by_key.get(leg.key)
                if account is None:
                    raise AccountNotFoundError(leg.key)
            else:
                account = by_id.get(leg.account_id) if leg.account_id else None
                if account is None:
                    raise AccountNotFoundError(leg.account_id)
                if not account.is_active:
                    raise AccountInactiveError(account.code)
            if leg.debit == 0 and leg.credit == 0:
                continue
            lines.append(
                JournalLine(
                    account_id=account.id,
                    debit=leg.debit,
                    credit=leg.credit,
                    memo=leg.memo,
                    location_id=leg.location_id,
                    provider_id=leg.provider_id,
                    supplier_id=leg.supplier_id,
                    customer_id=leg.customer_id,
                    tax_code=leg.tax_code,
                    tax_role=leg.tax_role,
                )
            )
        return lines

    async def post_manual(
        self,
        business_id: UUID,
        *,
        on: date,
        memo: str,
        legs: list[Leg],
        activity: CashFlowActivity,
        actor_id: UUID | None,
    ) -> JournalEntry:
        settings = await self.get_settings(business_id)
        if on < settings.books_start_date:
            raise ValidationDomainError("That date is before the books start.")
        entry = await self.post(
            business_id=business_id,
            on=on,
            source_type=SourceType.MANUAL,
            source_id=uuid4(),
            kind="manual",
            legs=legs,
            memo=memo,
            activity=activity,
            created_by=actor_id,
            manual=True,
        )
        assert entry is not None
        return entry

    async def post_opening_balances(
        self, business_id: UUID, *, legs: list[Leg], actor_id: UUID | None
    ) -> JournalEntry:
        """What the business owned and owed when the books start.

        Whatever does not balance goes to opening balance equity, the owner's
        stake implied by the figures. Posted once; to change it, reverse it and
        post again.
        """
        settings = await self.get_settings(business_id)
        if await self.journal.active_opening_entry(business_id) is not None:
            raise OpeningBalancesAlreadyPostedError()
        lines = await self._resolve(business_id, legs)
        equity = (await self.accounts.by_system_key(business_id))["opening_balance_equity"]
        balance = balancing_line(lines, equity.id)
        if balance is not None:
            legs = [
                *legs,
                Leg(
                    account_id=equity.id,
                    debit=balance.debit,
                    credit=balance.credit,
                    memo=balance.memo,
                ),
            ]
        entry = await self.post(
            business_id=business_id,
            on=settings.books_start_date,
            source_type=SourceType.OPENING_BALANCE,
            source_id=uuid4(),
            kind="opening",
            legs=legs,
            memo="Opening balances",
            activity=CashFlowActivity.NONE,
            created_by=actor_id,
            manual=True,
        )
        assert entry is not None
        return entry

    async def reverse(
        self, entry_id: UUID, *, on: date | None, memo: str | None, actor_id: UUID | None
    ) -> JournalEntry:
        """Cancels a manual or opening entry with its mirror image."""
        entry = await self.get_entry(entry_id)
        if await self.journal.is_reversed(entry.id):
            raise EntryAlreadyReversedError()
        settings = await self.get_settings(entry.business_id)
        mirror = entry.reversal(
            id=uuid4(),
            posting_date=on or local_today(settings),
            created_by=actor_id,
            memo=memo,
        )
        posted = await self._post_mirror(mirror, manual=True)
        if posted.id != mirror.id:
            raise EntryAlreadyReversedError()
        return posted

    async def cancel_source(
        self, business_id: UUID, source_type: SourceType, source_id: UUID, *, on: date
    ) -> list[JournalEntry]:
        """Reverses every entry a document posted, for a voided document."""
        mirrors = []
        for entry in await self.journal.list_for_source(business_id, source_type, source_id):
            if entry.is_reversal or await self.journal.is_reversed(entry.id):
                continue
            mirror = entry.counter_entry(id=uuid4(), posting_date=on, created_by=None)
            mirrors.append(await self._post_mirror(mirror, manual=False))
        return mirrors

    async def _post_mirror(self, mirror: JournalEntry, *, manual: bool) -> JournalEntry:
        posted = await self.post(
            business_id=mirror.business_id,
            on=mirror.posting_date,
            source_type=mirror.source_type,
            source_id=mirror.source_id,
            kind=mirror.kind,
            legs=[
                Leg(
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
                for line in mirror.lines
            ],
            memo=mirror.memo,
            activity=mirror.cash_flow_activity,
            location_id=mirror.location_id,
            created_by=mirror.created_by,
            manual=manual,
            reverses_entry_id=mirror.reverses_entry_id,
            entry_id=mirror.id,
        )
        assert posted is not None
        return posted

    # --- reading the journal ------------------------------------------------

    async def get_entry(self, entry_id: UUID) -> JournalEntry:
        entry = await self.journal.get_entry(entry_id)
        if entry is None:
            raise JournalEntryNotFoundError(entry_id)
        return entry

    async def view_entry(self, entry_id: UUID) -> EntryView:
        entry = await self.get_entry(entry_id)
        return EntryView(entry, await self.journal.is_reversed(entry.id))

    async def list_entries(
        self,
        business_id: UUID,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        source_type: SourceType | None = None,
        account_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[EntryView]:
        await self.get_settings(business_id)
        entries = await self.journal.list_entries(
            business_id,
            date_from=date_from,
            date_to=date_to,
            source_type=source_type,
            account_id=account_id,
            limit=limit,
            offset=offset,
        )
        reversed_ids = await self.journal.reversed_ids([e.id for e in entries])
        return [EntryView(e, e.id in reversed_ids) for e in entries]

    async def entries_for_source(
        self, business_id: UUID, source_type: SourceType, source_id: UUID
    ) -> list[JournalEntry]:
        return await self.journal.list_for_source(business_id, source_type, source_id)

    # --- closing ------------------------------------------------------------

    async def close_period(
        self, business_id: UUID, *, through: date, actor_id: UUID | None
    ) -> PeriodCloseRecord:
        """Locks the books through `through`, keeping the trial balance it showed."""
        settings = await self.settings_repo.lock_for_business(business_id)
        if settings is None:
            raise AccountingNotSetUpError()
        settings = await self._with_catalog(settings)
        previous = settings.lock_date
        settings.lock_through(through, today=local_today(settings))
        accounts = await self.accounts.list_for_business(business_id)
        totals = await self.reports.account_totals(business_id, accounts, date_to=through)
        snapshot = trial_balance(totals, as_of=through)
        record = await self.periods.add_close(
            PeriodCloseRecord(
                tenant_id=self.tenant_id,
                business_id=business_id,
                lock_date=through,
                previous_lock_date=previous,
                closed_by=actor_id,
                closed_at=datetime.now(UTC),
                total_debit=snapshot.total_debit,
                total_credit=snapshot.total_credit,
            )
        )
        await self.settings_repo.save(settings)
        await publish_event(
            self.session,
            BooksClosed(tenant_id=self.tenant_id, business_id=business_id, lock_date=through),
        )
        return record

    async def reopen_period(
        self, business_id: UUID, *, to: date | None, reason: str, actor_id: UUID | None
    ) -> AccountingSettings:
        """Moves the lock back. Every close it undoes is marked reopened, with why."""
        if not reason.strip():
            raise ValidationDomainError("Say why the period is being reopened.")
        settings = await self.settings_repo.lock_for_business(business_id)
        if settings is None:
            raise AccountingNotSetUpError()
        settings = await self._with_catalog(settings)
        settings.reopen_to(to)
        now = datetime.now(UTC)
        for close in await self.periods.list_for_business(business_id, limit=500):
            if close.reopened_at is None and (to is None or close.lock_date > to):
                close.reopened_at = now
                close.reopened_by = actor_id
                close.reopen_reason = reason.strip()
        saved = await self._with_catalog(await self.settings_repo.save(settings))
        await publish_event(
            self.session,
            BooksReopened(
                tenant_id=self.tenant_id, business_id=business_id, lock_date=to, reason=reason
            ),
        )
        return saved

    async def list_period_closes(self, business_id: UUID) -> list[PeriodCloseRecord]:
        await self.get_settings(business_id)
        return await self.periods.list_for_business(business_id, limit=120)


__all__ = ["AccountingService", "EntryView", "Leg", "local_today"]
