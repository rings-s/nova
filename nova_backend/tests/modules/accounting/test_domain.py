"""Pure tests for the ledger's rules and the statements' arithmetic. No database."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from app.core.exceptions import ValidationDomainError
from app.modules.accounting.chart import STANDARD_CHART, SYSTEM_KEYS
from app.modules.accounting.domain import (
    Account,
    AccountGroup,
    AccountingSettings,
    CashFlowActivity,
    EntryNotReversibleError,
    InvalidJournalLineError,
    InvalidLockDateError,
    InvalidVatNumberError,
    JournalEntry,
    JournalLine,
    PeriodLockedError,
    SourceType,
    SystemAccountProtectedError,
    UnbalancedEntryError,
    balancing_line,
    resolve_posting_date,
    split_inclusive,
    validate_vat_number,
)
from app.modules.accounting.reports import (
    AccountTotals,
    CashMovement,
    balance_sheet,
    cash_flow,
    profit_and_loss,
    to_csv,
    trial_balance,
)

D = Decimal


def settings(**overrides) -> AccountingSettings:
    values = {
        "id": uuid4(),
        "tenant_id": uuid4(),
        "business_id": uuid4(),
        "books_start_date": date(2026, 1, 1),
        "legal_name_en": "Rose Salon",
        "legal_name_ar": "صالون الورد",
    }
    return AccountingSettings(**(values | overrides))


def account(group: AccountGroup, code: str = "1000", **kw) -> Account:
    return Account(
        id=uuid4(),
        tenant_id=uuid4(),
        business_id=uuid4(),
        code=code,
        name_en=f"Account {code}",
        name_ar=f"حساب {code}",
        group=group,
        **kw,
    )


def entry(lines, **kw) -> JournalEntry:
    values = {
        "id": uuid4(),
        "tenant_id": uuid4(),
        "business_id": uuid4(),
        "posting_date": date(2026, 3, 1),
        "source_type": SourceType.MANUAL,
        "source_id": uuid4(),
        "kind": "manual",
        "lines": lines,
    }
    return JournalEntry(**(values | kw))


class TestAJournalEntry:
    def test_a_balanced_entry_is_accepted(self):
        cash, revenue = uuid4(), uuid4()
        posted = entry(
            [
                JournalLine(account_id=cash, debit=D("115.00")),
                JournalLine(account_id=revenue, credit=D("115.00")),
            ]
        )
        assert posted.total_debit == posted.total_credit == D("115.00")

    def test_debits_must_equal_credits(self):
        with pytest.raises(UnbalancedEntryError):
            entry(
                [
                    JournalLine(account_id=uuid4(), debit=D("100.00")),
                    JournalLine(account_id=uuid4(), credit=D("99.99")),
                ]
            )

    def test_one_line_is_not_an_entry(self):
        with pytest.raises(UnbalancedEntryError):
            entry([JournalLine(account_id=uuid4(), debit=D("1.00"))])

    @pytest.mark.parametrize(
        ("debit", "credit"),
        [(D("1.00"), D("1.00")), (D("0"), D("0")), (D("-1.00"), D("0")), (D("1.001"), D("0"))],
    )
    def test_a_line_is_one_positive_side_in_halalas(self, debit, credit):
        with pytest.raises(InvalidJournalLineError):
            JournalLine(account_id=uuid4(), debit=debit, credit=credit)

    def test_a_reversal_swaps_every_line_and_points_back(self):
        a, b = uuid4(), uuid4()
        original = entry(
            [
                JournalLine(account_id=a, debit=D("50.00")),
                JournalLine(account_id=b, credit=D("50.00")),
            ]
        )
        mirror = original.reversal(id=uuid4(), posting_date=date(2026, 3, 5), created_by=None)

        assert mirror.reverses_entry_id == original.id
        assert mirror.source_type is SourceType.REVERSAL
        assert (mirror.source_id, mirror.kind) == (original.id, "reversal")
        assert [(line.debit, line.credit) for line in mirror.lines] == [
            (D("0.00"), D("50.00")),
            (D("50.00"), D("0.00")),
        ]

    def test_an_automatic_entry_is_not_reversed_by_hand(self):
        automatic = entry(
            [
                JournalLine(account_id=uuid4(), debit=D("10.00")),
                JournalLine(account_id=uuid4(), credit=D("10.00")),
            ],
            source_type=SourceType.SALE,
        )
        with pytest.raises(EntryNotReversibleError):
            automatic.reversal(id=uuid4(), posting_date=date(2026, 3, 5), created_by=None)

    def test_a_balancing_line_takes_the_difference(self):
        equity = uuid4()
        line = balancing_line(
            [
                JournalLine(account_id=uuid4(), debit=D("5000.00")),
                JournalLine(account_id=uuid4(), credit=D("1200.00")),
            ],
            equity,
        )
        assert line is not None
        assert (line.account_id, line.credit) == (equity, D("3800.00"))


class TestTheLock:
    def test_a_person_is_refused_inside_a_closed_period(self):
        books = settings(lock_date=date(2026, 3, 31))
        with pytest.raises(PeriodLockedError):
            resolve_posting_date(books, date(2026, 3, 15), manual=True)

    def test_an_automatic_posting_moves_to_the_first_open_day(self):
        books = settings(lock_date=date(2026, 3, 31))
        assert resolve_posting_date(books, date(2026, 3, 15), manual=False) == date(2026, 4, 1)
        assert resolve_posting_date(books, date(2026, 4, 2), manual=False) == date(2026, 4, 2)

    def test_a_period_closes_only_once_it_is_over_and_only_forward(self):
        books = settings()
        with pytest.raises(InvalidLockDateError):
            books.lock_through(date(2026, 5, 1), today=date(2026, 4, 30))
        books.lock_through(date(2026, 3, 31), today=date(2026, 4, 30))
        with pytest.raises(InvalidLockDateError):
            books.lock_through(date(2026, 2, 28), today=date(2026, 4, 30))

    def test_reopening_moves_the_lock_back(self):
        books = settings(lock_date=date(2026, 3, 31))
        books.reopen_to(date(2026, 2, 28))
        assert books.lock_date == date(2026, 2, 28)
        books.reopen_to(None)
        assert books.lock_date is None

    def test_the_fiscal_year_can_start_in_any_month(self):
        books = settings(fiscal_year_start_month=7)
        assert books.fiscal_year_start(date(2026, 3, 1)) == date(2025, 7, 1)
        assert books.fiscal_year_start(date(2026, 8, 1)) == date(2026, 7, 1)


class TestVat:
    def test_a_saudi_vat_number_is_fifteen_digits_starting_and_ending_with_3(self):
        assert validate_vat_number("310122393500003") == "310122393500003"
        for bad in ("31012239350000", "210122393500003", "310122393500001", "3101223935000a3"):
            with pytest.raises(InvalidVatNumberError):
                validate_vat_number(bad)

    def test_registration_needs_a_number_and_a_date(self):
        with pytest.raises(InvalidVatNumberError):
            settings(vat_registered=True).validate()
        with pytest.raises(ValidationDomainError):
            settings(vat_registered=True, vat_number="310122393500003").validate()

    def test_vat_applies_from_the_effective_date(self):
        books = settings(
            vat_registered=True,
            vat_number="310122393500003",
            vat_effective_from=date(2026, 6, 1),
        )
        assert not books.vat_applies_on(date(2026, 5, 31))
        assert books.vat_applies_on(date(2026, 6, 1))

    @pytest.mark.parametrize(
        ("gross", "net", "vat"),
        [("115.00", "100.00", "15.00"), ("172.50", "150.00", "22.50"), ("99.99", "86.95", "13.04")],
    )
    def test_an_inclusive_price_splits_into_parts_that_add_up(self, gross, net, vat):
        split = split_inclusive(D(gross))
        assert (split.net, split.vat) == (D(net), D(vat))
        assert split.net + split.vat == split.gross


class TestTheChart:
    def test_every_standard_account_has_a_unique_key_and_code(self):
        assert len(SYSTEM_KEYS) == len(STANDARD_CHART)
        assert len({a.code for a in STANDARD_CHART}) == len(STANDARD_CHART)

    def test_only_current_assets_are_cash(self):
        assert all(a.group is AccountGroup.CURRENT_ASSET for a in STANDARD_CHART if a.is_cash)

    def test_a_system_account_keeps_its_group_and_stays_on(self):
        output_vat = account(AccountGroup.CURRENT_LIABILITY, system_key="output_vat")
        with pytest.raises(SystemAccountProtectedError):
            output_vat.set_active(False)
        with pytest.raises(SystemAccountProtectedError):
            output_vat.change_group(AccountGroup.EQUITY, has_entries=False)
        output_vat.rename(name_en="VAT on sales", name_ar="ضريبة المبيعات")
        assert output_vat.name_en == "VAT on sales"


class TestTheStatements:
    def setup_method(self):
        self.cash = account(AccountGroup.CURRENT_ASSET, "1110", is_cash=True)
        self.equipment = account(AccountGroup.NON_CURRENT_ASSET, "1500")
        self.vat = account(AccountGroup.CURRENT_LIABILITY, "2200")
        self.capital = account(AccountGroup.EQUITY, "3100")
        self.revenue = account(AccountGroup.REVENUE, "4100")
        self.discounts = account(AccountGroup.CONTRA_REVENUE, "4900")
        self.commissions = account(AccountGroup.COST_OF_SERVICES, "5100")
        self.rent = account(AccountGroup.OPERATING_EXPENSE, "6100")

    def totals(self) -> list[AccountTotals]:
        """Capital 10,000 in; equipment 4,000; sales 1,150 gross with 50 discount
        (net 1,000 revenue, 150 VAT); 300 commissions and 2,000 rent paid."""
        return [
            AccountTotals(self.cash, debit=D("11150.00"), credit=D("6300.00")),
            AccountTotals(self.equipment, debit=D("4000.00")),
            AccountTotals(self.vat, credit=D("150.00")),
            AccountTotals(self.capital, credit=D("10000.00")),
            AccountTotals(self.revenue, credit=D("1050.00")),
            AccountTotals(self.discounts, debit=D("50.00")),
            AccountTotals(self.commissions, debit=D("300.00")),
            AccountTotals(self.rent, debit=D("2000.00")),
        ]

    def test_the_trial_balance_balances(self):
        report = trial_balance(self.totals(), as_of=date(2026, 3, 31))
        assert report.balanced
        assert report.total_debit == D("11200.00")

    def test_profit_and_loss_nets_discounts_out_of_revenue(self):
        report = profit_and_loss(
            self.totals(), date_from=date(2026, 1, 1), date_to=date(2026, 3, 31)
        )
        assert report.net_revenue == D("1000.00")
        assert report.gross_profit == D("700.00")
        assert report.net_profit == D("-1300.00")

    def test_the_balance_sheet_balances_with_this_years_loss(self):
        report = balance_sheet(self.totals(), as_of=date(2026, 3, 31), before_fiscal_year=[])
        assert report.total_assets == D("8850.00")
        assert report.current_year_earnings == D("-1300.00")
        assert report.balanced

    def test_last_years_profit_is_retained_earnings(self):
        before = [
            AccountTotals(self.revenue, credit=D("400.00")),
            AccountTotals(self.cash, debit=D("400.00")),
        ]
        report = balance_sheet(self.totals(), as_of=date(2026, 3, 31), before_fiscal_year=before)
        assert report.retained_earnings == D("400.00")
        assert report.current_year_earnings == D("-1700.00")
        assert report.balanced

    def test_cash_flow_ties_opening_to_closing_by_activity(self):
        report = cash_flow(
            [
                CashMovement(
                    CashFlowActivity.OPERATING, SourceType.SALE_PAYMENT, D("1100.00"), D("0")
                ),
                CashMovement(CashFlowActivity.OPERATING, SourceType.EXPENSE, D("0"), D("300.00")),
                CashMovement(CashFlowActivity.FINANCING, SourceType.TRANSFER, D("2000.00"), D("0")),
                # A deposit of the till into the bank moves no cash in total.
                CashMovement(CashFlowActivity.NONE, SourceType.TRANSFER, D("0"), D("0")),
            ],
            date_from=date(2026, 1, 1),
            date_to=date(2026, 3, 31),
            opening_cash=D("500.00"),
        )
        operating, _, financing = report.sections
        assert operating.net == D("800.00")
        assert financing.net == D("2000.00")
        assert report.closing_cash == D("3300.00")

    def test_csv_starts_with_a_byte_order_mark_for_excel(self):
        content = to_csv(["Account", "Amount"], [["الإيرادات", D("10.00")]])
        assert content.startswith(b"\xef\xbb\xbf")
        assert "الإيرادات".encode() in content
