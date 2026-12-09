"""The books over HTTP: setup, the journal, periods and the statements. Needs Postgres."""

from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from app.db.session import set_tenant_scope
from app.modules.accounting.chart import STANDARD_CHART
from app.modules.accounting.dependencies import build_accounting_service
from app.modules.accounting.domain import SourceType
from app.modules.accounting.service import Leg


@pytest.fixture
async def salon(tenant_factory, business_factory):
    tenant = await tenant_factory()
    business = await business_factory(tenant)
    return tenant, business


def _base(tenant, business) -> str:
    return f"/api/v1/tenants/{tenant.id}/accounting/businesses/{business.id}"


async def _set_up(client, tenant, business, **extra):
    response = await client.post(
        f"{_base(tenant, business)}/setup", json={"books_start_date": "2026-01-01", **extra}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _accounts(client, tenant, business) -> dict[str, dict]:
    response = await client.get(f"{_base(tenant, business)}/accounts")
    return {a["system_key"]: a for a in response.json()["items"] if a["system_key"]}


async def test_nothing_works_until_the_books_are_set_up(client, salon):
    tenant, business = salon
    response = await client.get(f"{_base(tenant, business)}/settings")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "accounting_not_set_up"


async def test_setting_up_seeds_the_standard_chart_once(client, salon):
    tenant, business = salon
    settings = await _set_up(client, tenant, business)

    # Nothing is copied from the business: the seller's name is read from it.
    assert settings["legal_name_en"] is None
    assert settings["seller_name_en"] == business.name_en
    assert settings["vat_registered"] is False
    accounts = await _accounts(client, tenant, business)
    assert len(accounts) == len(STANDARD_CHART)
    assert accounts["output_vat"]["code"] == "2200"

    again = await client.post(
        f"{_base(tenant, business)}/setup", json={"books_start_date": "2026-01-01"}
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "books_already_set_up"


async def test_the_books_follow_the_business_and_its_branches(
    client, salon, location_factory, db_session, as_owner
):
    """The books keep no copy of the name or the timezone, so neither goes stale."""
    tenant, business = salon
    await location_factory(business, timezone="Asia/Dubai")
    await _set_up(client, tenant, business)

    async with as_owner():
        business.name_en = "Rose Salon & Spa"
        await db_session.flush()
    settings = (await client.get(f"{_base(tenant, business)}/settings")).json()
    assert settings["seller_name_en"] == "Rose Salon & Spa"
    assert settings["timezone"] == "Asia/Dubai"
    assert settings["currency"] == "SAR"

    # A registered name that differs is kept, and wins on invoices.
    response = await client.patch(
        f"{_base(tenant, business)}/settings", json={"legal_name_en": "Rose Beauty Est."}
    )
    assert response.status_code == 200, response.text
    assert response.json()["seller_name_en"] == "Rose Beauty Est."


async def test_a_vat_registration_needs_a_valid_number(client, salon):
    tenant, business = salon
    response = await client.post(
        f"{_base(tenant, business)}/setup",
        json={
            "books_start_date": "2026-01-01",
            "vat_registered": True,
            "vat_number": "123",
            "vat_effective_from": "2026-01-01",
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_vat_number"


async def test_opening_balances_then_statements_that_tie_out(client, salon):
    tenant, business = salon
    await _set_up(client, tenant, business)
    accounts = await _accounts(client, tenant, business)
    base = _base(tenant, business)

    opening = await client.post(
        f"{base}/opening-balances",
        json={
            "lines": [
                {"account_id": accounts["bank"]["id"], "debit": "20000.00"},
                {"account_id": accounts["equipment"]["id"], "debit": "15000.00"},
                {"account_id": accounts["payables"]["id"], "credit": "5000.00"},
            ]
        },
    )
    assert opening.status_code == 201, opening.text
    equity_line = next(
        line
        for line in opening.json()["lines"]
        if line["account_id"] == accounts["opening_balance_equity"]["id"]
    )
    assert equity_line["credit"] == "30000.00"

    # A month of trading, posted by hand: 2,300 gross takings (2,000 + 300 VAT)
    # and 1,500 rent.
    takings = await client.post(
        f"{base}/journal-entries",
        json={
            "posting_date": "2026-01-31",
            "memo": "January takings",
            "lines": [
                {"account_id": accounts["bank"]["id"], "debit": "2300.00"},
                {"account_id": accounts["service_revenue"]["id"], "credit": "2000.00"},
                {"account_id": accounts["output_vat"]["id"], "credit": "300.00"},
            ],
        },
    )
    assert takings.status_code == 201, takings.text
    rent = await client.post(
        f"{base}/journal-entries",
        json={
            "posting_date": "2026-01-31",
            "memo": "January rent",
            "lines": [
                {"account_id": accounts["rent"]["id"], "debit": "1500.00"},
                {"account_id": accounts["bank"]["id"], "credit": "1500.00"},
            ],
        },
    )
    assert rent.status_code == 201

    trial = (await client.get(f"{base}/reports/trial-balance?as_of=2026-01-31")).json()
    assert trial["balanced"] is True
    assert trial["total_debit"] == "37300.00"

    pnl = (
        await client.get(f"{base}/reports/profit-and-loss?date_from=2026-01-01&date_to=2026-01-31")
    ).json()
    assert pnl["net_revenue"] == "2000.00"
    assert pnl["net_profit"] == "500.00"

    sheet = (await client.get(f"{base}/reports/balance-sheet?as_of=2026-01-31")).json()
    assert sheet["balanced"] is True
    assert sheet["total_assets"] == "35800.00"
    assert sheet["current_year_earnings"] == "500.00"

    flow = (
        await client.get(f"{base}/reports/cash-flow?date_from=2026-01-01&date_to=2026-01-31")
    ).json()
    assert flow["opening_cash"] == "0.00"
    assert flow["closing_cash"] == "20800.00"

    ledger = (
        await client.get(
            f"{base}/reports/general-ledger?account_id={accounts['bank']['id']}"
            "&date_from=2026-01-01&date_to=2026-01-31"
        )
    ).json()
    assert [line["running_balance"] for line in ledger["lines"]] == [
        "20000.00",
        "22300.00",
        "20800.00",
    ]
    assert ledger["truncated"] is False

    export = await client.get(
        f"{base}/reports/profit-and-loss/export?date_from=2026-01-01&date_to=2026-01-31&locale=ar"
    )
    assert export.status_code == 200
    assert export.headers["content-type"].startswith("text/csv")
    assert export.content.startswith(b"\xef\xbb\xbf")
    assert "صافي الربح" in export.content.decode("utf-8-sig")

    second = await client.post(
        f"{base}/opening-balances",
        json={"lines": [{"account_id": accounts["cash"]["id"], "debit": "1.00"}]},
    )
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "opening_balances_already_posted"


async def test_an_unbalanced_entry_is_refused(client, salon):
    tenant, business = salon
    await _set_up(client, tenant, business)
    accounts = await _accounts(client, tenant, business)
    response = await client.post(
        f"{_base(tenant, business)}/journal-entries",
        json={
            "posting_date": "2026-02-01",
            "memo": "Wrong",
            "lines": [
                {"account_id": accounts["cash"]["id"], "debit": "100.00"},
                {"account_id": accounts["service_revenue"]["id"], "credit": "90.00"},
            ],
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "unbalanced_entry"


async def test_a_manual_entry_is_reversed_once(client, salon):
    tenant, business = salon
    await _set_up(client, tenant, business)
    accounts = await _accounts(client, tenant, business)
    posted = (
        await client.post(
            f"{_base(tenant, business)}/journal-entries",
            json={
                "posting_date": "2026-02-01",
                "memo": "Owner put cash in",
                "cash_flow_activity": "financing",
                "lines": [
                    {"account_id": accounts["cash"]["id"], "debit": "500.00"},
                    {"account_id": accounts["owner_capital"]["id"], "credit": "500.00"},
                ],
            },
        )
    ).json()
    root = f"/api/v1/tenants/{tenant.id}/accounting/journal-entries/{posted['id']}"

    reversal = await client.post(f"{root}/reverse", json={"posting_date": "2026-02-02"})
    assert reversal.status_code == 201
    assert reversal.json()["reverses_entry_id"] == posted["id"]
    assert (await client.get(root)).json()["reversed"] is True

    again = await client.post(f"{root}/reverse", json={})
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "entry_already_reversed"


async def test_a_closed_period_refuses_people_and_moves_automatic_postings(
    client, db_session, salon
):
    tenant, business = salon
    await _set_up(client, tenant, business)
    accounts = await _accounts(client, tenant, business)
    base = _base(tenant, business)

    close = await client.post(f"{base}/periods/close", json={"through": "2026-01-31"})
    assert close.status_code == 201, close.text
    assert (await client.get(f"{base}/settings")).json()["lock_date"] == "2026-01-31"

    refused = await client.post(
        f"{base}/journal-entries",
        json={
            "posting_date": "2026-01-15",
            "memo": "Late",
            "lines": [
                {"account_id": accounts["cash"]["id"], "debit": "10.00"},
                {"account_id": accounts["service_revenue"]["id"], "credit": "10.00"},
            ],
        },
    )
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "period_locked"

    await set_tenant_scope(db_session, tenant.id)
    late_refund = await build_accounting_service(db_session, tenant.id).post(
        business_id=business.id,
        on=date(2026, 1, 20),
        source_type=SourceType.ONLINE_REFUND,
        source_id=uuid4(),
        kind="refund",
        legs=[
            Leg(key="service_revenue", debit=Decimal("10.00")),
            Leg(key="cash", credit=Decimal("10.00")),
        ],
    )
    assert late_refund is not None
    assert late_refund.posting_date == date(2026, 2, 1)
    assert late_refund.source_date == date(2026, 1, 20)

    reopened = await client.post(
        f"{base}/periods/reopen", json={"to": None, "reason": "Missed a receipt"}
    )
    assert reopened.status_code == 200
    assert reopened.json()["lock_date"] is None
    closes = (await client.get(f"{base}/periods")).json()["items"]
    assert closes[0]["reopen_reason"] == "Missed a receipt"


async def test_a_period_that_has_not_ended_cannot_close(client, salon):
    tenant, business = salon
    await _set_up(client, tenant, business)
    tomorrow = (date.today() + timedelta(days=2)).isoformat()
    response = await client.post(
        f"{_base(tenant, business)}/periods/close", json={"through": tomorrow}
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_lock_date"


async def test_standard_accounts_stay_on_but_custom_ones_can_be_added(client, salon):
    tenant, business = salon
    await _set_up(client, tenant, business)
    accounts = await _accounts(client, tenant, business)
    root = f"/api/v1/tenants/{tenant.id}/accounting/accounts"

    refused = await client.patch(
        f"{root}/{accounts['output_vat']['id']}", json={"is_active": False}
    )
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "system_account_protected"

    created = await client.post(
        f"{_base(tenant, business)}/accounts",
        json={
            "code": "1121",
            "name_en": "Second bank",
            "name_ar": "البنك الثاني",
            "group": "current_asset",
            "is_cash": True,
        },
    )
    assert created.status_code == 201
    duplicate = await client.post(
        f"{_base(tenant, business)}/accounts",
        json={"code": "1121", "name_en": "x", "name_ar": "س", "group": "current_asset"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "duplicate_account_code"
