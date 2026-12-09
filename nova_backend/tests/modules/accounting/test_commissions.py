"""Provider commission: rules in force, accrual at sale, reversal, payout with tips."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from app.modules.accounting.commissions import (
    CommissionBasis,
    CommissionRule,
    reversal_share,
    rule_for,
)

D = Decimal


def rule(**kw) -> CommissionRule:
    values = {
        "id": uuid4(),
        "tenant_id": uuid4(),
        "business_id": uuid4(),
        "provider_id": uuid4(),
        "basis": CommissionBasis.PERCENT_OF_NET,
        "rate_pct": D("40"),
        "effective_from": date(2026, 1, 1),
    }
    return CommissionRule(**(values | kw))


class TestRules:
    def test_a_service_rule_beats_the_general_one_and_dates_matter(self):
        colour = uuid4()
        general = rule(superseded_on=date(2026, 6, 1))
        later = rule(rate_pct=D("45"), effective_from=date(2026, 6, 1))
        special = rule(
            service_id=colour,
            basis=CommissionBasis.FIXED_PER_SERVICE,
            rate_pct=None,
            fixed_amount=D("30"),
        )
        rules = [general, later, special]

        assert rule_for(rules, service_id=None, on=date(2026, 3, 1)) is general
        assert rule_for(rules, service_id=None, on=date(2026, 7, 1)) is later
        assert rule_for(rules, service_id=colour, on=date(2026, 3, 1)) is special

    def test_percent_and_fixed(self):
        assert rule().commission_on(net=D("150.00"), quantity=1) == D("60.00")
        fixed = rule(basis=CommissionBasis.FIXED_PER_SERVICE, rate_pct=None, fixed_amount=D("25"))
        assert fixed.commission_on(net=D("150.00"), quantity=2) == D("50.00")

    def test_a_credit_takes_back_its_share(self):
        assert reversal_share(D("60.00"), original_net=D("150.00"), credited_net=D("75.00")) == D(
            "30.00"
        )


async def test_commission_accrues_at_checkout_reverses_with_a_credit_and_is_paid_with_tips(
    client,
    db_session,
    tenant_factory,
    business_factory,
    location_factory,
    service_factory,
    provider_factory,
    customer_factory,
):
    from datetime import UTC, datetime, timedelta

    from app.db.session import set_tenant_scope
    from app.modules.billing.domain import PlanTier, SubscriptionStatus
    from app.modules.billing.models import SubscriptionRecord
    from app.modules.booking.domain import BookingSource, BookingStatus
    from app.modules.booking.models import BookingRecord

    tenant = await tenant_factory()
    business = await business_factory(tenant)
    location = await location_factory(business)
    service = await service_factory(location, price=D("115.00"))
    provider = await provider_factory(location)
    customer = await customer_factory(tenant)
    await set_tenant_scope(db_session, tenant.id)
    db_session.add(
        SubscriptionRecord(
            tenant_id=tenant.id,
            business_id=business.id,
            tier=PlanTier.STUDIO,
            status=SubscriptionStatus.ACTIVE,
            current_period_start=date.today().replace(day=1),
            current_period_end=date.today() + timedelta(days=31),
        )
    )
    starts = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=1)
    booking = BookingRecord(
        tenant_id=tenant.id,
        business_id=business.id,
        location_id=location.id,
        service_id=service.id,
        provider_id=provider.id,
        customer_id=customer.id,
        starts_at=starts,
        ends_at=starts + timedelta(hours=1),
        price=D("115.00"),
        currency="SAR",
        status=BookingStatus.IN_SERVICE,
        source=BookingSource.RECEPTION,
    )
    db_session.add(booking)
    await db_session.flush()

    base = f"/api/v1/tenants/{tenant.id}/accounting"
    books = f"{base}/businesses/{business.id}"
    await client.post(
        f"{books}/setup",
        json={
            "books_start_date": "2026-01-01",
            "vat_registered": True,
            "vat_number": "310122393500003",
            "vat_effective_from": "2026-01-01",
        },
    )
    accounts = {
        a["system_key"]: a["id"]
        for a in (await client.get(f"{books}/accounts")).json()["items"]
        if a["system_key"]
    }
    rules = await client.put(
        f"{books}/providers/{provider.id}/commission-rules",
        json={
            "effective_from": "2026-01-01",
            "rules": [{"basis": "percent_of_net", "rate_pct": "40.00"}],
        },
    )
    assert rules.status_code == 200, rules.text

    sale = await client.post(
        f"{base}/bookings/{booking.id}/checkout",
        json={
            "tenders": [{"tender": "card_terminal", "amount": "115.00"}],
            "tips": [{"amount": "10.00", "tender": "card_terminal"}],
        },
    )
    assert sale.status_code == 201, sale.text
    invoice_id = sale.json()["invoice"]["document"]["id"]

    await client.post(
        f"{base}/invoices/{invoice_id}/credit-notes",
        json={"amount": "57.50", "reason": "Half the service", "refund_tender": "card_terminal"},
    )

    today = date.today().isoformat()
    statement = (
        await client.get(f"{books}/provider-statements?provider_id={provider.id}&through={today}")
    ).json()
    # 40% of 100.00 net is 40.00; the credit note gives back 40% of 50.00.
    assert [a["amount"] for a in statement["accruals"]] == ["40.00", "-20.00"]
    assert (statement["commission"], statement["tips_total"], statement["total"]) == (
        "20.00",
        "10.00",
        "30.00",
    )

    payload = {
        "provider_id": str(provider.id),
        "through": today,
        "paid_from_account_id": accounts["cash"],
        "paid_on": today,
    }
    paid = await client.post(f"{books}/provider-payouts", json=payload)
    assert paid.status_code == 201, paid.text
    assert paid.json()["total"] == "30.00"
    again = await client.post(f"{books}/provider-payouts", json=payload)
    assert again.json()["error"]["code"] == "nothing_to_pay_out"

    trial = (await client.get(f"{books}/reports/trial-balance?as_of={today}")).json()
    by_code = {row["code"]: D(row["debit"]) - D(row["credit"]) for row in trial["rows"]}
    assert by_code["5100"] == D("20.00")
    assert "2400" not in by_code and "2410" not in by_code
    assert by_code["1110"] == D("-30.00")


@pytest.mark.parametrize("bad", [{"basis": "percent_of_net", "rate_pct": None}])
async def test_an_incomplete_rule_is_refused(
    client, tenant_factory, business_factory, location_factory, provider_factory, bad
):
    tenant = await tenant_factory()
    business = await business_factory(tenant)
    provider = await provider_factory(await location_factory(business))
    books = f"/api/v1/tenants/{tenant.id}/accounting/businesses/{business.id}"
    await client.post(f"{books}/setup", json={"books_start_date": "2026-01-01"})
    response = await client.put(
        f"{books}/providers/{provider.id}/commission-rules",
        json={"effective_from": "2026-01-01", "rules": [bad]},
    )
    assert response.status_code == 422
