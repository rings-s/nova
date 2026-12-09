"""What the salon spends: input VAT, bills, voids, receipts, recurring rent.

The first classes are pure; the rest drive the API against Postgres.
"""

import io
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from PIL import Image

from app.db.session import set_tenant_scope
from app.modules.accounting.dependencies import (
    build_accounting_service,
    build_expense_service,
    build_report_service,
)
from app.modules.accounting.domain import CashFlowActivity
from app.modules.accounting.expenses import (
    RecurrenceFrequency,
    RecurringExpense,
    Supplier,
    add_months,
    expense_amounts,
    input_vat_reclaimable,
)
from app.modules.accounting.posting import NO_DIMS, expense_recorded

D = Decimal
VAT_NUMBER = "310122393500003"


def supplier(vat_number: str | None) -> Supplier:
    return Supplier(uuid4(), uuid4(), uuid4(), "Beauty Supply Co", "شركة التجميل", vat_number)


class TestInputVat:
    def test_reclaimed_only_with_registration_a_vat_supplier_and_an_invoice(self):
        assert input_vat_reclaimable(
            business_vat_registered=True,
            supplier=supplier(VAT_NUMBER),
            supplier_invoice_number="INV-9",
        )
        for registered, who, number in (
            (False, supplier(VAT_NUMBER), "INV-9"),
            (True, supplier(None), "INV-9"),
            (True, supplier(VAT_NUMBER), " "),
            (True, None, "INV-9"),
        ):
            assert not input_vat_reclaimable(
                business_vat_registered=registered, supplier=who, supplier_invoice_number=number
            )

    def test_unreclaimable_vat_is_part_of_the_cost(self):
        amounts = expense_amounts(total=D("115.00"), vat=D("15.00"), reclaimable=False)
        assert (amounts.cost, amounts.vat) == (D("115.00"), D("15.00"))
        posting = expense_recorded(
            account_id=uuid4(),
            cost=amounts.cost,
            vat=amounts.vat,
            reclaimable=False,
            paid_from_account_id=None,
            dims=NO_DIMS,
            memo="Towels",
            activity=CashFlowActivity.OPERATING,
        )
        assert posting.balanced
        assert all(leg.key != "input_vat" for leg in posting.legs)

    def test_reclaimable_vat_is_worked_out_when_left_out(self):
        amounts = expense_amounts(total=D("230.00"), vat=None, reclaimable=True)
        assert (amounts.net, amounts.vat) == (D("200.00"), D("30.00"))


class TestRecurring:
    def test_month_ends_are_kept(self):
        assert add_months(date(2026, 1, 31), 1, day_of_month=31) == date(2026, 2, 28)
        assert add_months(date(2026, 2, 28), 1, day_of_month=31) == date(2026, 3, 31)

    def test_due_dates_catch_up_and_stop_at_the_end(self):
        rent = RecurringExpense(
            id=uuid4(),
            tenant_id=uuid4(),
            business_id=uuid4(),
            account_id=uuid4(),
            description="Rent",
            total=D("5000.00"),
            frequency=RecurrenceFrequency.MONTHLY,
            day_of_month=1,
            next_run_on=date(2026, 1, 1),
            end_on=date(2026, 3, 1),
        )
        assert rent.due_dates(date(2026, 5, 15)) == [
            date(2026, 1, 1),
            date(2026, 2, 1),
            date(2026, 3, 1),
        ]


# --- against the database -------------------------------------------------------------


@pytest.fixture
async def books(client, db_session, tenant_factory, business_factory):
    tenant = await tenant_factory()
    business = await business_factory(tenant)
    base = f"/api/v1/tenants/{tenant.id}/accounting"
    response = await client.post(
        f"{base}/businesses/{business.id}/setup",
        json={
            "books_start_date": "2026-01-01",
            "vat_registered": True,
            "vat_number": VAT_NUMBER,
            "vat_effective_from": "2026-01-01",
        },
    )
    assert response.status_code == 201, response.text
    accounts = {
        a["system_key"]: a["id"]
        for a in (await client.get(f"{base}/businesses/{business.id}/accounts")).json()["items"]
        if a["system_key"]
    }
    await set_tenant_scope(db_session, tenant.id)
    return {
        "tenant": tenant,
        "business": business,
        "base": base,
        "books": f"{base}/businesses/{business.id}",
        "accounts": accounts,
    }


async def _balances(db_session, b) -> dict[str, D]:
    report = await build_report_service(db_session, b["tenant"].id).trial_balance(
        b["business"].id, as_of=date(2026, 12, 31)
    )
    assert report.balanced
    accounts = await build_accounting_service(db_session, b["tenant"].id).list_accounts(
        b["business"].id
    )
    keys = {str(a.id): a.system_key for a in accounts}
    return {keys[r.account_id]: r.debit - r.credit for r in report.rows}


async def test_a_bill_from_a_vat_supplier_is_owed_paid_and_reclaims_its_vat(
    client, db_session, books
):
    b = books
    vendor = (
        await client.post(
            f"{b['books']}/suppliers",
            json={
                "name_en": "Beauty Supply Co",
                "name_ar": "شركة التجميل",
                "vat_number": VAT_NUMBER,
            },
        )
    ).json()
    bill = await client.post(
        f"{b['books']}/expenses",
        json={
            "account_id": b["accounts"]["supplies"],
            "expense_date": "2026-03-03",
            "description": "Hair colour stock",
            "total": "1150.00",
            "supplier_id": vendor["id"],
            "supplier_invoice_number": "BSC-1042",
            "due_date": "2026-04-02",
        },
    )
    assert bill.status_code == 201, bill.text
    body = bill.json()
    assert (body["vat"], body["vat_reclaimable"], body["unpaid"]) == ("150.00", True, "1150.00")

    over = await client.post(
        f"{b['base']}/expenses/{body['id']}/payments",
        json={
            "amount": "2000.00",
            "paid_from_account_id": b["accounts"]["bank"],
            "paid_on": "2026-03-20",
        },
    )
    assert over.json()["error"]["code"] == "expense_overpaid"
    paid = await client.post(
        f"{b['base']}/expenses/{body['id']}/payments",
        json={
            "amount": "1150.00",
            "paid_from_account_id": b["accounts"]["bank"],
            "paid_on": "2026-03-20",
        },
    )
    assert paid.json()["unpaid"] == "0.00"

    assert await _balances(db_session, b) == {
        "supplies": D("1000.00"),
        "input_vat": D("150.00"),
        "bank": D("-1150.00"),
    }

    void = await client.post(f"{b['base']}/expenses/{body['id']}/void", json={"reason": "Oops"})
    assert void.json()["error"]["code"] == "expense_has_payments"

    unpaid = await client.get(f"{b['books']}/expenses?unpaid_only=true")
    assert unpaid.json()["items"] == []


async def test_without_a_supplier_vat_number_the_vat_is_a_cost_and_a_void_reverses_it(
    client, db_session, books
):
    b = books
    response = await client.post(
        f"{b['books']}/expenses",
        json={
            "account_id": b["accounts"]["utilities"],
            "expense_date": "2026-03-05",
            "description": "Electricity",
            "total": "460.00",
            "vat": "60.00",
            "paid_from_account_id": b["accounts"]["bank"],
        },
    )
    expense = response.json()
    assert expense["vat_reclaimable"] is False
    assert (await _balances(db_session, b))["utilities"] == D("460.00")

    voided = await client.post(
        f"{b['base']}/expenses/{expense['id']}/void", json={"reason": "Entered twice"}
    )
    assert voided.json()["status"] == "voided"
    assert await _balances(db_session, b) == {}


async def test_a_receipt_photo_is_stored_and_read_back(app, client, books, tmp_path):
    from app.integrations.storage import LocalImageStore
    from app.modules.catalog.dependencies import get_image_store

    b = books
    app.dependency_overrides[get_image_store] = lambda: LocalImageStore(tmp_path)
    expense = (
        await client.post(
            f"{b['books']}/expenses",
            json={
                "account_id": b["accounts"]["supplies"],
                "expense_date": "2026-03-05",
                "description": "Towels",
                "total": "115.00",
                "paid_from_account_id": b["accounts"]["cash"],
            },
        )
    ).json()
    image = io.BytesIO()
    Image.new("RGB", (800, 600), "white").save(image, "PNG")
    uploaded = await client.post(
        f"{b['base']}/expenses/{expense['id']}/receipts",
        content=image.getvalue(),
        headers={"content-type": "image/png"},
    )
    assert uploaded.status_code == 201, uploaded.text
    receipt = uploaded.json()
    read = await client.get(f"{b['base']}/expense-receipts/{receipt['id']}/thumb")
    assert read.status_code == 200
    assert read.headers["content-type"] == "image/webp"
    detail = (await client.get(f"{b['base']}/expenses/{expense['id']}")).json()
    assert [r["id"] for r in detail["receipts"]] == [receipt["id"]]


async def test_recurring_rent_posts_each_month_once(client, db_session, books):
    b = books
    created = await client.post(
        f"{b['books']}/recurring-expenses",
        json={
            "account_id": b["accounts"]["rent"],
            "description": "Shop rent",
            "total": "6000.00",
            "frequency": "monthly",
            "starts_on": "2026-01-01",
            "paid_from_account_id": b["accounts"]["bank"],
        },
    )
    assert created.status_code == 201, created.text
    service = build_expense_service(db_session, b["tenant"].id)
    assert await service.run_recurring(b["business"].id, today=date(2026, 3, 10)) == 3
    assert await service.run_recurring(b["business"].id, today=date(2026, 3, 10)) == 0
    assert (await _balances(db_session, b))["rent"] == D("18000.00")

    report = await client.get(
        f"{b['books']}/reports/expenses-by-category?date_from=2026-01-01&date_to=2026-03-31"
    )
    [rent] = report.json()["categories"]
    assert (rent["code"], rent["cost"], rent["count"]) == ("6100", "18000.00", 3)
