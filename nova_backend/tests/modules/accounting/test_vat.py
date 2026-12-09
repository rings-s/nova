"""The KSA VAT return: from tagged lines to boxes, filing, paying, carrying credit."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from app.core.exceptions import ValidationDomainError
from app.db.session import set_tenant_scope
from app.modules.accounting.dependencies import (
    build_accounting_service,
    build_expense_service,
    build_report_service,
    build_vat_service,
)
from app.modules.accounting.domain import SourceType, VatFilingFrequency
from app.modules.accounting.invoicing import SaleItem, price_items
from app.modules.accounting.posting import NO_DIMS, sale_issued
from app.modules.accounting.vat import TaggedTotal, VatSide, return_period, vat_return

D = Decimal
VAT_NUMBER = "310122393500003"


class TestTheBoxes:
    def test_quarters_and_months(self):
        assert return_period(date(2026, 4, 1), VatFilingFrequency.QUARTERLY) == (
            date(2026, 4, 1),
            date(2026, 6, 30),
        )
        assert return_period(date(2026, 12, 1), VatFilingFrequency.MONTHLY) == (
            date(2026, 12, 1),
            date(2026, 12, 31),
        )
        with pytest.raises(ValidationDomainError):
            return_period(date(2026, 2, 1), VatFilingFrequency.QUARTERLY)

    def test_net_vat_uses_credit_and_carries_the_rest(self):
        figures = vat_return(
            [
                TaggedTotal(VatSide.SALES, "base", False, D("1000.00")),
                TaggedTotal(VatSide.SALES, "tax", False, D("150.00")),
                TaggedTotal(VatSide.SALES, "base", True, D("-100.00")),
                TaggedTotal(VatSide.SALES, "tax", True, D("-15.00")),
                TaggedTotal(VatSide.PURCHASES, "base", False, D("200.00")),
                TaggedTotal(VatSide.PURCHASES, "tax", False, D("30.00")),
            ],
            period_start=date(2026, 1, 1),
            period_end=date(2026, 3, 31),
            credit_brought=D("40.00"),
        )
        box = {b.number: b for b in figures.boxes}
        assert (box[1].amount, box[1].adjustment, box[1].vat) == (
            D("1000.00"),
            D("-100.00"),
            D("135.00"),
        )
        assert box[7].vat == D("30.00")
        assert box[13].vat == D("105.00")
        assert box[15].vat == D("40.00")
        assert box[16].vat == D("65.00")
        assert (figures.payable, figures.carried_forward) == (D("65.00"), D("0.00"))


@pytest.fixture
async def registered(client, db_session, tenant_factory, business_factory):
    tenant = await tenant_factory()
    business = await business_factory(tenant)
    response = await client.post(
        f"/api/v1/tenants/{tenant.id}/accounting/businesses/{business.id}/setup",
        json={
            "books_start_date": "2026-01-01",
            "vat_registered": True,
            "vat_number": VAT_NUMBER,
            "vat_effective_from": "2026-01-01",
        },
    )
    assert response.status_code == 201
    await set_tenant_scope(db_session, tenant.id)
    return tenant, business


async def _sale(db_session, tenant, business, *, gross: str, on: date):
    lines = price_items([SaleItem("Cut", "قص", D(gross))], vat_applies=True)
    posting = sale_issued(lines, vat_applies=True, dims=NO_DIMS)
    await build_accounting_service(db_session, tenant.id).post(
        business_id=business.id,
        on=on,
        source_type=SourceType.SALE,
        source_id=uuid4(),
        kind=posting.kind,
        legs=posting.legs,
    )


async def _purchase(db_session, tenant, business, *, total: str, on: date):
    expenses = build_expense_service(db_session, tenant.id)
    vendor = await expenses.create_supplier(
        business.id, name_en="Supplier", name_ar="مورد", vat_number=VAT_NUMBER
    )
    accounts = await build_accounting_service(db_session, tenant.id).accounts.by_system_key(
        business.id
    )
    await expenses.record_expense(
        business.id,
        account_id=accounts["supplies"].id,
        expense_date=on,
        description="Stock",
        total=D(total),
        supplier_id=vendor.id,
        supplier_invoice_number="S-1",
        paid_from_account_id=accounts["bank"].id,
    )


async def _balances(db_session, tenant, business):
    report = await build_report_service(db_session, tenant.id).trial_balance(
        business.id, as_of=date(2026, 12, 31)
    )
    accounts = await build_accounting_service(db_session, tenant.id).list_accounts(business.id)
    keys = {str(a.id): a.system_key for a in accounts}
    return {keys[r.account_id]: r.debit - r.credit for r in report.rows}


async def test_a_quarter_is_filed_paid_and_locked(client, db_session, registered):
    tenant, business = registered
    await _sale(db_session, tenant, business, gross="1150.00", on=date(2026, 2, 10))
    await _purchase(db_session, tenant, business, total="230.00", on=date(2026, 3, 5))
    base = f"/api/v1/tenants/{tenant.id}/accounting"
    books = f"{base}/businesses/{business.id}"

    preview = (await client.get(f"{books}/vat/returns/preview?period_start=2026-01-01")).json()
    boxes = {b["number"]: b for b in preview["boxes"]}
    assert (boxes[1]["amount"], boxes[1]["vat"]) == ("1000.00", "150.00")
    assert (boxes[7]["amount"], boxes[7]["vat"]) == ("200.00", "30.00")
    assert preview["payable"] == "120.00"

    filed = await client.post(f"{books}/vat/returns", json={"period_start": "2026-01-01"})
    assert filed.status_code == 201, filed.text
    again = await client.post(f"{books}/vat/returns", json={"period_start": "2026-01-01"})
    assert again.json()["error"]["code"] == "vat_return_already_filed"
    settings = (await client.get(f"{books}/settings")).json()
    assert settings["lock_date"] == "2026-03-31"

    balances = await _balances(db_session, tenant, business)
    assert "output_vat" not in balances and "input_vat" not in balances
    assert balances["vat_payable"] == D("-120.00")

    accounts = {
        a["system_key"]: a["id"]
        for a in (await client.get(f"{books}/accounts")).json()["items"]
        if a["system_key"]
    }
    paid = await client.post(
        f"{base}/vat/returns/{filed.json()['id']}/payment",
        json={"paid_on": "2026-04-20", "paid_from_account_id": accounts["bank"]},
    )
    assert paid.json()["status"] == "paid"
    assert "vat_payable" not in await _balances(db_session, tenant, business)


async def test_a_quarter_that_bought_more_carries_its_credit_forward(
    client, db_session, registered
):
    tenant, business = registered
    vat = build_vat_service(db_session, tenant.id)
    await _purchase(db_session, tenant, business, total="1150.00", on=date(2026, 4, 5))
    q2 = await vat.file(business.id, period_start=date(2026, 4, 1), actor_id=None)
    assert (q2.payable, q2.carried_forward) == (D("0.00"), D("150.00"))

    await _sale(db_session, tenant, business, gross="2300.00", on=date(2026, 7, 10))
    q3 = await vat.preview(business.id, period_start=date(2026, 7, 1))
    assert (q3.credit_brought, q3.credit_used, q3.payable) == (
        D("150.00"),
        D("150.00"),
        D("150.00"),
    )


async def test_the_threshold_watches_twelve_months_of_sales(client, db_session, registered):
    tenant, business = registered
    response = await client.get(
        f"/api/v1/tenants/{tenant.id}/accounting/businesses/{business.id}/vat/threshold"
    )
    assert response.json()["status"] == "below"
    assert response.json()["mandatory_threshold"] == "375000.00"
