"""accounting · APPLICATION layer — the financial statements.

Layer rule: as `service.py`. The arithmetic is in `reports.py` (pure); this file
asks the repository for the sums each statement needs and hands them over.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from uuid import UUID

from app.core.exceptions import ValidationDomainError
from app.modules.accounting.domain import Account, AccountingNotSetUpError, AccountingSettings
from app.modules.accounting.exceptions import AccountNotFoundError
from app.modules.accounting.reports import (
    BalanceSheet,
    CashFlowStatement,
    GeneralLedger,
    LedgerLine,
    ProfitAndLoss,
    TrialBalance,
    balance_sheet,
    cash_flow,
    natural,
    profit_and_loss,
    trial_balance,
)
from app.modules.accounting.repository import (
    AccountingSettingsRepository,
    LedgerAccountRepository,
    ReportRepository,
)

#: The most lines a general ledger answers with in one page. The CSV has no cap.
LEDGER_PAGE_LIMIT = 2000
#: The widest range a report may span, so one request cannot sum a decade.
MAX_REPORT_DAYS = 3 * 366


@dataclass(frozen=True)
class LedgerPage:
    ledger: GeneralLedger
    truncated: bool


def _check_range(date_from: date, date_to: date) -> None:
    if date_to < date_from:
        raise ValidationDomainError("The end date is before the start date.")
    if (date_to - date_from).days > MAX_REPORT_DAYS:
        raise ValidationDomainError("A report covers at most three years.")


class ReportService:
    def __init__(
        self,
        *,
        settings: AccountingSettingsRepository,
        accounts: LedgerAccountRepository,
        reports: ReportRepository,
    ) -> None:
        self.settings = settings
        self.accounts = accounts
        self.reports = reports

    async def _books(self, business_id: UUID) -> tuple[AccountingSettings, list[Account]]:
        # Stored fields only (the fiscal year): the name and timezone, which
        # `AccountingService.find_settings` reads from the catalog, are unused here.
        settings = await self.settings.get_for_business(business_id)
        if settings is None:
            raise AccountingNotSetUpError()
        return settings, await self.accounts.list_for_business(business_id)

    async def trial_balance(self, business_id: UUID, *, as_of: date) -> TrialBalance:
        _, accounts = await self._books(business_id)
        totals = await self.reports.account_totals(business_id, accounts, date_to=as_of)
        return trial_balance(totals, as_of=as_of)

    async def profit_and_loss(
        self,
        business_id: UUID,
        *,
        date_from: date,
        date_to: date,
        location_id: UUID | None = None,
    ) -> ProfitAndLoss:
        _check_range(date_from, date_to)
        _, accounts = await self._books(business_id)
        totals = await self.reports.account_totals(
            business_id, accounts, date_from=date_from, date_to=date_to, location_id=location_id
        )
        return profit_and_loss(totals, date_from=date_from, date_to=date_to)

    async def balance_sheet(self, business_id: UUID, *, as_of: date) -> BalanceSheet:
        settings, accounts = await self._books(business_id)
        totals = await self.reports.account_totals(business_id, accounts, date_to=as_of)
        year_start = settings.fiscal_year_start(as_of)
        before = await self.reports.account_totals(
            business_id, accounts, date_to=year_start - timedelta(days=1)
        )
        return balance_sheet(totals, as_of=as_of, before_fiscal_year=before)

    async def cash_flow(
        self, business_id: UUID, *, date_from: date, date_to: date
    ) -> CashFlowStatement:
        _check_range(date_from, date_to)
        await self._books(business_id)
        movements = await self.reports.cash_movements(
            business_id, date_from=date_from, date_to=date_to
        )
        opening = await self.reports.cash_balance(business_id, before=date_from)
        return cash_flow(movements, date_from=date_from, date_to=date_to, opening_cash=opening)

    async def general_ledger(
        self,
        business_id: UUID,
        account_id: UUID,
        *,
        date_from: date,
        date_to: date,
        limit: int | None = LEDGER_PAGE_LIMIT,
    ) -> LedgerPage:
        _check_range(date_from, date_to)
        await self._books(business_id)
        account = await self.accounts.get_account(account_id)
        if account is None or account.business_id != business_id:
            raise AccountNotFoundError(account_id)
        debit, credit = await self.reports.account_sum_before(
            business_id, account_id, before=date_from
        )
        opening = natural(account, debit, credit)
        rows = await self.reports.ledger_lines(
            business_id,
            account_id,
            date_from=date_from,
            date_to=date_to,
            limit=None if limit is None else limit + 1,
        )
        truncated = limit is not None and len(rows) > limit
        rows = rows[:limit] if limit is not None else rows
        running = opening
        lines = []
        for entry_id, posting_date, source_type, kind, memo, line_debit, line_credit in rows:
            running += natural(account, line_debit, line_credit)
            lines.append(
                LedgerLine(
                    entry_id=str(entry_id),
                    posting_date=posting_date,
                    source_type=str(source_type),
                    kind=kind,
                    memo=memo,
                    debit=line_debit,
                    credit=line_credit,
                    running_balance=running,
                )
            )
        if truncated:
            closing_debit, closing_credit = await self.reports.account_sum_before(
                business_id, account_id, before=date_to + timedelta(days=1)
            )
            closing = natural(account, closing_debit, closing_credit)
        else:
            closing = running
        return LedgerPage(
            GeneralLedger(
                account=account,
                date_from=date_from,
                date_to=date_to,
                opening_balance=opening,
                lines=lines,
                closing_balance=closing,
            ),
            truncated,
        )


__all__ = ["LEDGER_PAGE_LIMIT", "LedgerPage", "ReportService"]
