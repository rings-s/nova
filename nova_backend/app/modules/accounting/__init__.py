"""Bounded context: ACCOUNTING — a salon's own books (docs/16, ADR-0021).

Double-entry bookkeeping for each business, so an owner needs no outside
accountant for the day-to-day: the chart of accounts, a balanced append-only
journal, closed periods, and the statements (trial balance, profit and loss,
balance sheet, cash flow, general ledger) with CSV exports.

Not to be confused with `billing`, which is what a salon owes *Nuvyra*. This
module records that too, as the salon's expense, alongside everything else the
salon earns and spends.

Aggregates      AccountingSettings, Account, JournalEntry
Tables          accounting_settings, ledger_accounts, journal_entries,
                journal_lines, accounting_period_closes
Depends on      catalog (the business), through its service
Status          implemented: ledger, periods, reports

Public surface — what other modules may import:
    from app.modules.accounting.service import AccountingService, Leg
    from app.modules.accounting.report_service import ReportService
    from app.modules.accounting.dependencies import build_accounting_service
    from app.modules.accounting.domain import SourceType, CashFlowActivity, TaxCode

Internal — do not import from other modules:
    models.py, repository.py, router.py

Three rules this context must never break:

  1. Every entry balances. The domain refuses one that does not, and a
     deferred constraint trigger refuses it again at commit.
  2. The journal is append-only. A correction is a reversal entry; the app's
     database role holds no UPDATE or DELETE on the journal tables.
  3. Nothing is posted inside a closed period. A person is refused; an
     automatic posting moves to the first open day and keeps its real date.

`chart.py` (the standard chart), `reports.py` (the statements' arithmetic) and
`domain.py` are pure, so the whole of bookkeeping is testable without a
database.
"""
