"""accounting · DOMAIN layer — the financial statements, from account totals.

Pure: the repository sums the journal in SQL (ADR-0020: numbers come from SQL)
and hands this module one debit and credit total per account; everything a
statement shows is arithmetic over those, so every figure is testable without a
database.

Signs. An account's *balance* is in its natural direction: positive when an
asset or expense has a debit balance, or a liability, equity or revenue account
a credit one. A contra-revenue account (discounts) therefore shows a negative
revenue balance, which is exactly how it reduces net revenue.
"""

import csv
import io
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.modules.accounting.domain import (
    ZERO,
    Account,
    AccountGroup,
    AccountType,
    CashFlowActivity,
    SourceType,
)


@dataclass(frozen=True)
class AccountTotals:
    account: Account
    debit: Decimal = ZERO
    credit: Decimal = ZERO

    @property
    def balance(self) -> Decimal:
        """In the account's natural direction."""
        if self.account.account_type.is_debit_normal:
            return self.debit - self.credit
        return self.credit - self.debit


@dataclass(frozen=True)
class ReportRow:
    account_id: str
    code: str
    name_en: str
    name_ar: str
    amount: Decimal


@dataclass(frozen=True)
class ReportSection:
    key: str
    title_en: str
    title_ar: str
    rows: list[ReportRow]
    total: Decimal


def _row(totals: AccountTotals, amount: Decimal | None = None) -> ReportRow:
    account = totals.account
    return ReportRow(
        account_id=str(account.id),
        code=account.code,
        name_en=account.name_en,
        name_ar=account.name_ar,
        amount=totals.balance if amount is None else amount,
    )


def _section(
    key: str, title_en: str, title_ar: str, totals: Iterable[AccountTotals], *, sign: int = 1
) -> ReportSection:
    rows = [
        _row(t, sign * t.balance)
        for t in sorted(totals, key=lambda t: t.account.code)
        if t.balance != 0
    ]
    return ReportSection(key, title_en, title_ar, rows, sum((r.amount for r in rows), ZERO))


def _in(totals: Iterable[AccountTotals], *groups: AccountGroup) -> list[AccountTotals]:
    return [t for t in totals if t.account.group in groups]


# --- trial balance -----------------------------------------------------------


@dataclass(frozen=True)
class TrialBalanceRow:
    account_id: str
    code: str
    name_en: str
    name_ar: str
    account_type: AccountType
    debit: Decimal
    credit: Decimal


@dataclass(frozen=True)
class TrialBalance:
    as_of: date
    rows: list[TrialBalanceRow]
    total_debit: Decimal
    total_credit: Decimal

    @property
    def balanced(self) -> bool:
        return self.total_debit == self.total_credit


def trial_balance(totals: Sequence[AccountTotals], *, as_of: date) -> TrialBalance:
    """Each account's net balance in the debit or credit column."""
    rows = []
    for t in sorted(totals, key=lambda t: t.account.code):
        net = t.debit - t.credit
        if net == 0:
            continue
        rows.append(
            TrialBalanceRow(
                account_id=str(t.account.id),
                code=t.account.code,
                name_en=t.account.name_en,
                name_ar=t.account.name_ar,
                account_type=t.account.account_type,
                debit=net if net > 0 else ZERO,
                credit=-net if net < 0 else ZERO,
            )
        )
    return TrialBalance(
        as_of=as_of,
        rows=rows,
        total_debit=sum((r.debit for r in rows), ZERO),
        total_credit=sum((r.credit for r in rows), ZERO),
    )


# --- profit and loss ---------------------------------------------------------


@dataclass(frozen=True)
class ProfitAndLoss:
    date_from: date
    date_to: date
    revenue: ReportSection
    cost_of_services: ReportSection
    operating_expenses: ReportSection
    other_expenses: ReportSection

    @property
    def net_revenue(self) -> Decimal:
        return self.revenue.total

    @property
    def gross_profit(self) -> Decimal:
        return self.revenue.total - self.cost_of_services.total

    @property
    def operating_profit(self) -> Decimal:
        return self.gross_profit - self.operating_expenses.total

    @property
    def net_profit(self) -> Decimal:
        return self.operating_profit - self.other_expenses.total

    @property
    def sections(self) -> list[ReportSection]:
        return [self.revenue, self.cost_of_services, self.operating_expenses, self.other_expenses]


def net_income(totals: Iterable[AccountTotals]) -> Decimal:
    """Revenue less expenses, over whatever range the totals cover."""
    income = ZERO
    for t in totals:
        if t.account.account_type is AccountType.REVENUE:
            income += t.balance
        elif t.account.account_type is AccountType.EXPENSE:
            income -= t.balance
    return income


def profit_and_loss(
    totals: Sequence[AccountTotals], *, date_from: date, date_to: date
) -> ProfitAndLoss:
    return ProfitAndLoss(
        date_from=date_from,
        date_to=date_to,
        # Discounts and returns are revenue accounts with debit balances, so
        # they sit inside revenue as negative rows and reduce its total.
        revenue=_section(
            "revenue",
            "Revenue",
            "الإيرادات",
            _in(totals, AccountGroup.REVENUE, AccountGroup.CONTRA_REVENUE),
        ),
        cost_of_services=_section(
            "cost_of_services",
            "Cost of services",
            "تكلفة الخدمات",
            _in(totals, AccountGroup.COST_OF_SERVICES),
        ),
        operating_expenses=_section(
            "operating_expenses",
            "Operating expenses",
            "المصروفات التشغيلية",
            _in(totals, AccountGroup.OPERATING_EXPENSE),
        ),
        other_expenses=_section(
            "other_expenses",
            "Other expenses",
            "مصروفات أخرى",
            _in(totals, AccountGroup.OTHER_EXPENSE),
        ),
    )


# --- balance sheet -----------------------------------------------------------


@dataclass(frozen=True)
class BalanceSheet:
    as_of: date
    current_assets: ReportSection
    non_current_assets: ReportSection
    current_liabilities: ReportSection
    non_current_liabilities: ReportSection
    equity: ReportSection
    #: Profit of earlier fiscal years not yet moved into an equity account.
    retained_earnings: Decimal
    #: Profit since the current fiscal year started.
    current_year_earnings: Decimal

    @property
    def total_assets(self) -> Decimal:
        return self.current_assets.total + self.non_current_assets.total

    @property
    def total_liabilities(self) -> Decimal:
        return self.current_liabilities.total + self.non_current_liabilities.total

    @property
    def total_equity(self) -> Decimal:
        return self.equity.total + self.retained_earnings + self.current_year_earnings

    @property
    def balanced(self) -> bool:
        return self.total_assets == self.total_liabilities + self.total_equity


def balance_sheet(
    totals: Sequence[AccountTotals],
    *,
    as_of: date,
    before_fiscal_year: Sequence[AccountTotals],
) -> BalanceSheet:
    """`totals` run from the first entry through `as_of`; `before_fiscal_year`
    from the first entry to the day before the current fiscal year began.

    There are no closing entries: the year's profit is computed, not posted,
    which is why a closed year cannot drift from the entries behind it.
    """
    all_income = net_income(totals)
    prior_income = net_income(before_fiscal_year)
    return BalanceSheet(
        as_of=as_of,
        current_assets=_section(
            "current_assets",
            "Current assets",
            "الأصول المتداولة",
            _in(totals, AccountGroup.CURRENT_ASSET),
        ),
        non_current_assets=_section(
            "non_current_assets",
            "Non-current assets",
            "الأصول غير المتداولة",
            _in(totals, AccountGroup.NON_CURRENT_ASSET),
        ),
        current_liabilities=_section(
            "current_liabilities",
            "Current liabilities",
            "الخصوم المتداولة",
            _in(totals, AccountGroup.CURRENT_LIABILITY),
        ),
        non_current_liabilities=_section(
            "non_current_liabilities",
            "Non-current liabilities",
            "الخصوم غير المتداولة",
            _in(totals, AccountGroup.NON_CURRENT_LIABILITY),
        ),
        equity=_section("equity", "Equity", "حقوق الملكية", _in(totals, AccountGroup.EQUITY)),
        retained_earnings=prior_income,
        current_year_earnings=all_income - prior_income,
    )


# --- cash flow (direct method) -------------------------------------------------


@dataclass(frozen=True)
class CashMovement:
    """Net cash an entry moved, summed by activity and source, from SQL."""

    activity: CashFlowActivity
    source_type: SourceType
    inflow: Decimal
    outflow: Decimal


@dataclass(frozen=True)
class CashFlowLine:
    source_type: str
    label_en: str
    label_ar: str
    inflow: Decimal
    outflow: Decimal

    @property
    def net(self) -> Decimal:
        return self.inflow - self.outflow


@dataclass(frozen=True)
class CashFlowSection:
    activity: CashFlowActivity
    title_en: str
    title_ar: str
    lines: list[CashFlowLine] = field(default_factory=list)

    @property
    def net(self) -> Decimal:
        return sum((line.net for line in self.lines), ZERO)


@dataclass(frozen=True)
class CashFlowStatement:
    date_from: date
    date_to: date
    opening_cash: Decimal
    sections: list[CashFlowSection]

    @property
    def net_change(self) -> Decimal:
        return sum((s.net for s in self.sections), ZERO)

    @property
    def closing_cash(self) -> Decimal:
        return self.opening_cash + self.net_change


_CASH_LABELS: dict[SourceType, tuple[str, str]] = {
    SourceType.SALE_PAYMENT: ("Received from customers", "المحصّل من العملاء"),
    SourceType.SALE: ("Received from customers", "المحصّل من العملاء"),
    SourceType.CREDIT_NOTE: ("Refunded to customers", "المسترد للعملاء"),
    SourceType.NUVYRA_PAYOUT: (
        "Online payments paid out by Nuvyra",
        "مدفوعات إلكترونية حولتها نوفيرا",
    ),
    SourceType.NUVYRA_INVOICE_PAID: ("Paid to Nuvyra", "المدفوع لنوفيرا"),
    SourceType.SUBSCRIPTION_CHECKOUT: ("Paid to Nuvyra", "المدفوع لنوفيرا"),
    SourceType.EXPENSE: ("Paid for expenses", "المدفوع للمصروفات"),
    SourceType.EXPENSE_PAYMENT: ("Paid to suppliers", "المدفوع للموردين"),
    SourceType.PROVIDER_PAYOUT: ("Paid to providers", "المدفوع لمقدمي الخدمة"),
    SourceType.CASH_DRAWER: ("Cash drawer differences", "فروقات الصندوق"),
    SourceType.VAT_SETTLEMENT: ("VAT paid to ZATCA", "الضريبة المدفوعة للهيئة"),
    SourceType.TRANSFER: ("Transfers and owner movements", "التحويلات وحركات المالك"),
    SourceType.MANUAL: ("Other entries", "قيود أخرى"),
    SourceType.OPENING_BALANCE: ("Opening balances", "الأرصدة الافتتاحية"),
    SourceType.REVERSAL: ("Reversed entries", "قيود معكوسة"),
}

_ACTIVITY_TITLES = {
    CashFlowActivity.OPERATING: ("Operating activities", "الأنشطة التشغيلية"),
    CashFlowActivity.INVESTING: ("Investing activities", "الأنشطة الاستثمارية"),
    CashFlowActivity.FINANCING: ("Financing activities", "الأنشطة التمويلية"),
}


def cash_flow(
    movements: Sequence[CashMovement], *, date_from: date, date_to: date, opening_cash: Decimal
) -> CashFlowStatement:
    """Groups each source's cash in and out under its activity.

    An entry tagged `none` (cash moved between the business's own accounts)
    contributes nothing, because its cash lines net to zero; any residue is
    shown under operating rather than dropped, so the statement always ties to
    the change in cash.
    """
    sections = {
        activity: CashFlowSection(activity, *titles)
        for activity, titles in _ACTIVITY_TITLES.items()
    }
    # Several sources share a label ("Paid to Nuvyra"), so lines are keyed by it.
    merged: dict[tuple[CashFlowActivity, str], tuple[SourceType, str, Decimal, Decimal]] = {}
    for m in movements:
        activity = m.activity if m.activity in sections else CashFlowActivity.OPERATING
        label_en, label_ar = _CASH_LABELS.get(m.source_type, ("Other", "أخرى"))
        source, _, inflow, outflow = merged.get(
            (activity, label_en), (m.source_type, label_ar, ZERO, ZERO)
        )
        merged[(activity, label_en)] = (source, label_ar, inflow + m.inflow, outflow + m.outflow)
    for (activity, label_en), (source, label_ar, inflow, outflow) in merged.items():
        if inflow or outflow:
            sections[activity].lines.append(
                CashFlowLine(str(source), label_en, label_ar, inflow, outflow)
            )
    return CashFlowStatement(
        date_from=date_from,
        date_to=date_to,
        opening_cash=opening_cash,
        sections=list(sections.values()),
    )


# --- general ledger ------------------------------------------------------------


@dataclass(frozen=True)
class LedgerLine:
    entry_id: str
    posting_date: date
    source_type: str
    kind: str
    memo: str | None
    debit: Decimal
    credit: Decimal
    #: In the account's natural direction, after this line.
    running_balance: Decimal


@dataclass(frozen=True)
class GeneralLedger:
    account: Account
    date_from: date
    date_to: date
    opening_balance: Decimal
    lines: list[LedgerLine]
    closing_balance: Decimal


def natural(account: Account, debit: Decimal, credit: Decimal) -> Decimal:
    return debit - credit if account.account_type.is_debit_normal else credit - debit


# --- CSV -----------------------------------------------------------------------


def to_csv(header: Sequence[str], rows: Iterable[Sequence[object]]) -> bytes:
    """UTF-8 with a byte-order mark, which is what makes Excel show Arabic."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow(["" if value is None else str(value) for value in row])
    return b"\xef\xbb\xbf" + buffer.getvalue().encode("utf-8")


def _name(row: ReportRow | TrialBalanceRow, locale: str) -> str:
    return row.name_ar if locale == "ar" else row.name_en


def trial_balance_csv(report: TrialBalance, *, locale: str) -> bytes:
    rows: list[list[object]] = [[r.code, _name(r, locale), r.debit, r.credit] for r in report.rows]
    rows.append(
        ["", "Total" if locale != "ar" else "الإجمالي", report.total_debit, report.total_credit]
    )
    return to_csv(["Code", "Account", "Debit", "Credit"], rows)


def _section_rows(section: ReportSection, locale: str) -> list[list[object]]:
    title = section.title_ar if locale == "ar" else section.title_en
    rows: list[list[object]] = [[title, "", ""]]
    rows += [[r.code, _name(r, locale), r.amount] for r in section.rows]
    rows.append(
        ["", f"Total {section.title_en}" if locale != "ar" else f"إجمالي {title}", section.total]
    )
    return rows


def profit_and_loss_csv(report: ProfitAndLoss, *, locale: str) -> bytes:
    ar = locale == "ar"
    rows: list[list[object]] = []
    for section in report.sections:
        rows += _section_rows(section, locale)
    rows.append(["", "مجمل الربح" if ar else "Gross profit", report.gross_profit])
    rows.append(["", "الربح التشغيلي" if ar else "Operating profit", report.operating_profit])
    rows.append(["", "صافي الربح" if ar else "Net profit", report.net_profit])
    return to_csv(["Code", "Account", "Amount"], rows)


def balance_sheet_csv(report: BalanceSheet, *, locale: str) -> bytes:
    ar = locale == "ar"
    rows: list[list[object]] = []
    for section in (report.current_assets, report.non_current_assets):
        rows += _section_rows(section, locale)
    rows.append(["", "إجمالي الأصول" if ar else "Total assets", report.total_assets])
    for section in (report.current_liabilities, report.non_current_liabilities):
        rows += _section_rows(section, locale)
    rows.append(["", "إجمالي الخصوم" if ar else "Total liabilities", report.total_liabilities])
    rows += _section_rows(report.equity, locale)
    rows.append(["", "أرباح سنوات سابقة" if ar else "Retained earnings", report.retained_earnings])
    rows.append(
        ["", "أرباح السنة الحالية" if ar else "Current year earnings", report.current_year_earnings]
    )
    rows.append(["", "إجمالي حقوق الملكية" if ar else "Total equity", report.total_equity])
    return to_csv(["Code", "Account", "Amount"], rows)


def cash_flow_csv(report: CashFlowStatement, *, locale: str) -> bytes:
    ar = locale == "ar"
    rows: list[list[object]] = [
        ["النقدية أول المدة" if ar else "Opening cash", "", "", report.opening_cash]
    ]
    for section in report.sections:
        rows.append([section.title_ar if ar else section.title_en, "", "", ""])
        for line in section.lines:
            rows.append(
                [line.label_ar if ar else line.label_en, line.inflow, line.outflow, line.net]
            )
        rows.append(["صافي" if ar else "Net", "", "", section.net])
    rows.append(["النقدية آخر المدة" if ar else "Closing cash", "", "", report.closing_cash])
    return to_csv(["Item", "In", "Out", "Net"], rows)


def general_ledger_csv(report: GeneralLedger, *, locale: str) -> bytes:
    ar = locale == "ar"
    rows: list[list[object]] = [
        [
            report.date_from,
            "",
            "الرصيد الافتتاحي" if ar else "Opening balance",
            "",
            "",
            report.opening_balance,
        ]
    ]
    rows += [
        [
            line.posting_date,
            line.source_type,
            line.memo or line.kind,
            line.debit,
            line.credit,
            line.running_balance,
        ]
        for line in report.lines
    ]
    rows.append(
        [
            report.date_to,
            "",
            "الرصيد الختامي" if ar else "Closing balance",
            "",
            "",
            report.closing_balance,
        ]
    )
    return to_csv(["Date", "Source", "Description", "Debit", "Credit", "Balance"], rows)


__all__ = [
    "AccountTotals",
    "BalanceSheet",
    "CashFlowLine",
    "CashFlowSection",
    "CashFlowStatement",
    "CashMovement",
    "GeneralLedger",
    "LedgerLine",
    "ProfitAndLoss",
    "ReportRow",
    "ReportSection",
    "TrialBalance",
    "TrialBalanceRow",
    "balance_sheet",
    "balance_sheet_csv",
    "cash_flow",
    "cash_flow_csv",
    "general_ledger_csv",
    "natural",
    "net_income",
    "profit_and_loss",
    "profit_and_loss_csv",
    "to_csv",
    "trial_balance",
    "trial_balance_csv",
]
