"""Sales documents and ZATCA Phase 1 encoding. Pure — no database."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from app.core.exceptions import ValidationDomainError
from app.modules.accounting.invoicing import (
    SaleItem,
    Tender,
    TenderIn,
    TendersExceedOutstandingError,
    apply_tenders,
    count_denominations,
    credit_lines,
    price_items,
)
from app.modules.accounting.posting import NO_DIMS, credit_note_issued, sale_issued
from app.modules.accounting.zatca import (
    FIRST_PREVIOUS_HASH,
    decode_qr,
    document_number,
    invoice_hash,
    phase1_qr,
)

D = Decimal


class TestZatcaPhase1:
    def test_the_qr_matches_zatcas_published_sample(self):
        """The example in ZATCA's guideline: Bobs Records, 1000.00 with 150.00 VAT."""
        qr = phase1_qr(
            seller_name="Bobs Records",
            vat_number="310122393500003",
            issued_at=datetime(2022, 4, 25, 15, 30, tzinfo=UTC),
            total_with_vat=D("1000.00"),
            vat_total=D("150.00"),
        )
        assert qr == (
            "AQxCb2JzIFJlY29yZHMCDzMxMDEyMjM5MzUwMDAwMwMUMjAyMi0wNC0yNVQxNTozMDowMFoE"
            "BzEwMDAuMDAFBjE1MC4wMA=="
        )

    def test_an_arabic_seller_name_is_counted_in_bytes(self):
        qr = phase1_qr(
            seller_name="صالون الورد",
            vat_number="310122393500003",
            issued_at=datetime(2026, 3, 1, 9, 0, tzinfo=UTC),
            total_with_vat=D("115.00"),
            vat_total=D("15.00"),
        )
        assert decode_qr(qr) == {
            1: "صالون الورد",
            2: "310122393500003",
            3: "2026-03-01T09:00:00Z",
            4: "115.00",
            5: "15.00",
        }

    def test_the_first_previous_hash_is_zatcas_seed(self):
        assert FIRST_PREVIOUS_HASH.startswith("NWZlY2ViNjZmZmM4NmYzOGQ5NTI3ODZj")

    def test_the_hash_is_stable_and_changes_with_any_field(self):
        document = {"icv": 1, "total": "115.00", "lines": [{"net": "100.00"}]}
        assert invoice_hash(document) == invoice_hash(dict(reversed(document.items())))
        assert invoice_hash(document) != invoice_hash({**document, "total": "115.01"})

    def test_numbers_are_padded(self):
        assert document_number("INV", 42) == "INV-000042"


class TestPricing:
    def test_vat_is_what_is_left_after_the_net_is_rounded(self):
        [line] = price_items(
            [SaleItem("Haircut", "قص", D("172.50"), discount=D("17.25"))], vat_applies=True
        )
        assert (line.total, line.net, line.vat) == (D("155.25"), D("135.00"), D("20.25"))

    def test_without_vat_the_price_is_the_net(self):
        [line] = price_items([SaleItem("Haircut", "قص", D("150.00"))], vat_applies=False)
        assert (line.net, line.vat, line.total) == (D("150.00"), D(0), D("150.00"))

    def test_a_discount_cannot_exceed_the_line(self):
        with pytest.raises(ValidationDomainError):
            price_items([SaleItem("x", "س", D("10.00"), discount=D("10.01"))], vat_applies=True)

    def test_a_sale_posts_revenue_before_the_discount_and_the_discount_apart(self):
        lines = price_items(
            [SaleItem("Haircut", "قص", D("172.50"), discount=D("17.25"))], vat_applies=True
        )
        posting = sale_issued(lines, vat_applies=True, dims=NO_DIMS)
        net = {}
        for leg in posting.legs:
            net[leg.key] = net.get(leg.key, D(0)) + leg.debit - leg.credit
        assert posting.balanced
        assert net == {
            "receivables": D("155.25"),
            "service_revenue": D("-150.00"),
            "discounts": D("15.00"),
            "output_vat": D("-20.25"),
        }


class TestCreditNotes:
    def test_a_partial_credit_is_spread_and_adds_up_exactly(self):
        lines = price_items(
            [SaleItem("A", "أ", D("115.00")), SaleItem("B", "ب", D("57.50"))], vat_applies=True
        )
        credit = credit_lines(lines, D("100.00"))
        assert sum(line.total for line in credit) == D("100.00")
        assert all(line.net + line.vat == line.total for line in credit)
        assert credit_note_issued(credit, dims=NO_DIMS).balanced

    def test_a_full_credit_mirrors_the_invoice(self):
        lines = price_items([SaleItem("A", "أ", D("115.00"))], vat_applies=True)
        assert credit_lines(lines, D("115.00")) == lines


class TestTakingMoney:
    def test_cash_over_the_bill_is_change(self):
        applied = apply_tenders(
            [TenderIn(Tender.CASH, D("200.00"))], outstanding_amount=D("155.25")
        )
        assert applied.applied == [TenderIn(Tender.CASH, D("155.25"))]
        assert applied.change_due == D("44.75")

    def test_card_first_then_cash_for_the_rest(self):
        applied = apply_tenders(
            [TenderIn(Tender.CASH, D("100.00")), TenderIn(Tender.CARD_TERMINAL, D("100.00"))],
            outstanding_amount=D("155.25"),
        )
        assert [(t.tender, t.amount) for t in applied.applied] == [
            (Tender.CARD_TERMINAL, D("100.00")),
            (Tender.CASH, D("55.25")),
        ]
        assert applied.change_due == D("44.75")

    def test_a_card_cannot_take_more_than_is_owed(self):
        with pytest.raises(TendersExceedOutstandingError):
            apply_tenders([TenderIn(Tender.CARD_TERMINAL, D("200.00"))], outstanding_amount=D("10"))

    def test_counting_the_till(self):
        assert count_denominations({"100": 3, "50": 1, "0.50": 3}) == D("351.50")
        with pytest.raises(ValidationDomainError):
            count_denominations({"3": 1})
