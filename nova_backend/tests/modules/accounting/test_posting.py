"""Every posting rule balances, and lands where an accountant would put it. Pure."""

from datetime import date
from decimal import Decimal

import pytest

from app.modules.accounting.chart import SYSTEM_KEYS
from app.modules.accounting.domain import TaxRole
from app.modules.accounting.posting import (
    NO_DIMS,
    Posting,
    months_covered,
    nuvyra_invoice,
    nuvyra_invoice_paid,
    nuvyra_payout,
    online_deposit_refunded,
    online_payment_captured,
    subscription_paid,
)

D = Decimal


def by_key(posting: Posting) -> dict[str, Decimal]:
    """Net debit per account key."""
    net: dict[str, Decimal] = {}
    for leg in posting.legs:
        assert leg.key is not None
        net[leg.key] = net.get(leg.key, D(0)) + leg.debit - leg.credit
    return net


def assert_sound(posting: Posting) -> None:
    assert posting.balanced, posting
    assert {leg.key for leg in posting.legs} <= SYSTEM_KEYS


class TestOnlinePayments:
    def test_a_deposit_is_held_by_nuvyra_and_owed_as_service_with_its_vat(self):
        posting = online_payment_captured(gross=D("115.00"), vat_applies=True, dims=NO_DIMS)
        assert_sound(posting)
        assert by_key(posting) == {
            "due_from_nuvyra": D("115.00"),
            "customer_deposits": D("-100.00"),
            "output_vat": D("-15.00"),
        }
        vat = next(leg for leg in posting.legs if leg.key == "output_vat")
        assert vat.tax_role is TaxRole.TAX

    def test_without_vat_the_whole_deposit_is_owed_as_service(self):
        posting = online_payment_captured(gross=D("115.00"), vat_applies=False, dims=NO_DIMS)
        assert_sound(posting)
        assert by_key(posting) == {
            "due_from_nuvyra": D("115.00"),
            "customer_deposits": D("-115.00"),
        }
        assert all(leg.tax_code is None for leg in posting.legs)

    def test_a_refund_undoes_the_deposit_exactly(self):
        capture = online_payment_captured(gross=D("99.99"), vat_applies=True, dims=NO_DIMS)
        refund = online_deposit_refunded(gross=D("99.99"), vat_applies=True, dims=NO_DIMS)
        assert_sound(refund)
        combined = by_key(capture)
        for key, amount in by_key(refund).items():
            combined[key] += amount
        assert set(combined.values()) == {D(0)}


class TestPayouts:
    def test_a_plain_payout_moves_the_money_to_the_bank_less_fees(self):
        posting = nuvyra_payout(
            collected=D("172.50"),
            processing_fee=D("4.31"),
            commission_netted=D("52.50"),
            commission_credited=D(0),
            refunds_clawed_back=D(0),
            carried_in=D(0),
            carried_out=D(0),
            net=D("115.69"),
        )
        assert_sound(posting)
        assert by_key(posting) == {
            "bank": D("115.69"),
            "processing_fees": D("4.31"),
            "nuvyra_commission": D("52.50"),
            "due_from_nuvyra": D("-172.50"),
        }

    def test_a_refund_day_with_a_shortfall_leaves_the_salon_owing_nuvyra(self):
        """The billing scenario: 172.50 refunded after payout, 52.50 commission back."""
        posting = nuvyra_payout(
            collected=D(0),
            processing_fee=D(0),
            commission_netted=D(0),
            commission_credited=D("52.50"),
            refunds_clawed_back=D("172.50"),
            carried_in=D(0),
            carried_out=D("120.00"),
            net=D(0),
        )
        assert_sound(posting)
        # The refund itself credited 1140 by 172.50; this brings it to -120.00,
        # exactly the shortfall the next payout deducts.
        assert by_key(posting) == {"nuvyra_commission": D("-52.50"), "due_from_nuvyra": D("52.50")}


class TestNuvyrasInvoice:
    @pytest.mark.parametrize("reclaimable", [True, False])
    def test_the_invoice_balances_with_or_without_vat_registration(self, reclaimable):
        posting = nuvyra_invoice(
            subscription=D("700.00"),
            commission=D("0.00"),
            processing=D("0.00"),
            settled_commission=D("52.50"),
            settled_processing=D("4.31"),
            vat=D("113.52"),
            vat_reclaimable=reclaimable,
        )
        assert_sound(posting)
        net = by_key(posting)
        # The salon owes what payouts did not take: 700 plus all the VAT.
        assert net["due_to_nuvyra"] == D("-813.52")
        if reclaimable:
            assert net["input_vat"] == D("113.52")
            assert net["nuvyra_commission"] == D(0)
            base = sum(
                leg.debit - leg.credit for leg in posting.legs if leg.tax_role is TaxRole.BASE
            )
            assert base == D("756.81")
        else:
            assert net["nuvyra_subscription"] == D("813.52")

    def test_a_negative_month_leaves_a_credit_with_nuvyra(self):
        posting = nuvyra_invoice(
            subscription=D(0),
            commission=D("-52.50"),
            processing=D(0),
            settled_commission=D(0),
            settled_processing=D(0),
            vat=D("-7.88"),
            vat_reclaimable=True,
        )
        assert_sound(posting)
        assert by_key(posting)["due_to_nuvyra"] == D("60.38")

    def test_paying_it_clears_what_is_owed(self):
        posting = nuvyra_invoice_paid(amount=D("813.52"))
        assert_sound(posting)
        assert by_key(posting) == {"due_to_nuvyra": D("813.52"), "bank": D("-813.52")}


class TestThePlan:
    def test_a_month_paid_is_an_expense(self):
        payment, releases = subscription_paid(
            net=D("700.00"),
            vat=D("105.00"),
            vat_reclaimable=True,
            months=months_covered(date(2026, 3, 1), date(2026, 4, 1)),
        )
        assert_sound(payment)
        assert releases == []
        assert by_key(payment) == {
            "nuvyra_subscription": D("700.00"),
            "input_vat": D("105.00"),
            "bank": D("-805.00"),
        }

    def test_a_year_paid_is_prepaid_and_released_monthly(self):
        months = months_covered(date(2026, 3, 1), date(2027, 3, 1))
        payment, releases = subscription_paid(
            net=D("7000.00"), vat=D("1050.00"), vat_reclaimable=True, months=months
        )
        assert len(months) == 12
        assert by_key(payment)["prepaid"] == D("7000.00")
        assert [day for day, _ in releases] == months
        for _, release in releases:
            assert_sound(release)
        assert sum(by_key(r)["nuvyra_subscription"] for _, r in releases) == D("7000.00")
