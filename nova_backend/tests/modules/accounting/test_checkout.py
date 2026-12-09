"""The counter, end to end over HTTP: checkout, payments, credit notes, the till.

Needs Postgres. The business is VAT registered on Studio (which includes the
counter), a deposit is paid online first, and each step is checked against the
books it posts.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.db.session import set_tenant_scope
from app.modules.accounting.dependencies import (
    build_accounting_service,
    build_report_service,
    build_sales_service,
)
from app.modules.accounting.zatca import FIRST_PREVIOUS_HASH, decode_qr
from app.modules.billing.domain import PlanTier, SubscriptionStatus
from app.modules.billing.models import SubscriptionRecord
from app.modules.booking.domain import BookingSource, BookingStatus
from app.modules.booking.models import BookingRecord
from app.modules.payment.domain import PaymentStatus
from app.modules.payment.models import PaymentRecord
from app.worker.handlers import book_online_payment

D = Decimal
VAT_NUMBER = "310122393500003"


@pytest.fixture
async def counter(
    client,
    db_session,
    as_owner,
    tenant_factory,
    business_factory,
    location_factory,
    service_factory,
    provider_factory,
    customer_factory,
):
    tenant = await tenant_factory()
    business = await business_factory(tenant)
    location = await location_factory(business)
    service = await service_factory(location, price=D("172.50"))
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
    await db_session.flush()
    base = f"/api/v1/tenants/{tenant.id}/accounting"
    response = await client.post(
        f"{base}/businesses/{business.id}/setup",
        json={
            "books_start_date": "2026-01-01",
            "legal_name_ar": "صالون الورد",
            "vat_registered": True,
            "vat_number": VAT_NUMBER,
            "vat_effective_from": "2026-01-01",
        },
    )
    assert response.status_code == 201, response.text
    return {
        "tenant": tenant,
        "business": business,
        "location": location,
        "service": service,
        "provider": provider,
        "customer": customer,
        "base": base,
        "books": f"{base}/businesses/{business.id}",
    }


async def _booking(db_session, c, *, status=BookingStatus.IN_SERVICE, price="172.50", hours_ago=1):
    starts = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=hours_ago)
    booking = BookingRecord(
        tenant_id=c["tenant"].id,
        business_id=c["business"].id,
        location_id=c["location"].id,
        service_id=c["service"].id,
        provider_id=c["provider"].id,
        customer_id=c["customer"].id,
        starts_at=starts,
        ends_at=starts + timedelta(hours=1),
        price=D(price),
        currency="SAR",
        status=status,
        source=BookingSource.RECEPTION,
    )
    db_session.add(booking)
    await db_session.flush()
    return booking


async def _deposit(db_session, c, booking, amount="50.00"):
    payment = PaymentRecord(
        tenant_id=c["tenant"].id,
        booking_id=booking.id,
        amount=D(amount),
        refunded_amount=D("0.00"),
        currency="SAR",
        status=PaymentStatus.CAPTURED,
        captured_at=datetime.now(UTC) - timedelta(hours=2),
    )
    db_session.add(payment)
    await db_session.flush()
    await book_online_payment(db_session, c["tenant"].id, {"payment_id": str(payment.id)})
    return payment


async def _balances(db_session, c) -> dict[str, D]:
    tenant, business = c["tenant"], c["business"]
    report = await build_report_service(db_session, tenant.id).trial_balance(
        business.id, as_of=date.today() + timedelta(days=1)
    )
    assert report.balanced
    accounts = await build_accounting_service(db_session, tenant.id).list_accounts(business.id)
    keys = {str(a.id): a.system_key for a in accounts}
    return {keys[r.account_id]: r.debit - r.credit for r in report.rows}


async def _open_drawer(client, c, float_="100.00"):
    response = await client.post(
        f"{c['books']}/cash-drawers",
        json={"location_id": str(c["location"].id), "opening_float": float_},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_a_full_checkout_with_deposit_discount_cash_change_and_tip(
    client, db_session, counter
):
    c = counter
    booking = await _booking(db_session, c)
    await _deposit(db_session, c, booking, "50.00")
    drawer = await _open_drawer(client, c)

    quote = (await client.get(f"{c['base']}/bookings/{booking.id}/checkout")).json()
    assert quote["total"] == "172.50"
    assert quote["deposits"] == "50.00"
    assert quote["to_pay"] == "122.50"

    # 10% off (17.25), within the front desk's default limit: 155.25 to pay,
    # 50 of it online already; 200 cash handed over, 20 of it a tip.
    response = await client.post(
        f"{c['base']}/bookings/{booking.id}/checkout",
        json={
            "discount": "17.25",
            "tenders": [{"tender": "cash", "amount": "180.00"}],
            "tips": [{"amount": "20.00", "tender": "cash"}],
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    invoice = body["invoice"]
    document = invoice["document"]

    assert body["change_due"] == "74.75"
    assert document["number"] == "INV-000001"
    assert document["is_simplified_tax_invoice"] is True
    assert (document["subtotal"], document["vat_total"], document["total"]) == (
        "135.00",
        "20.25",
        "155.25",
    )
    assert document["previous_invoice_hash"] == FIRST_PREVIOUS_HASH
    fields = decode_qr(document["qr"])
    assert (fields[1], fields[2], fields[4], fields[5]) == (
        "صالون الورد",
        VAT_NUMBER,
        "155.25",
        "20.25",
    )
    assert invoice["paid"] == "155.25"
    assert invoice["outstanding"] == "0.00"
    assert invoice["tips_total"] == "20.00"

    assert await _balances(db_session, c) == {
        "cash": D("125.25"),  # 105.25 for the sale and 20.00 tip; the float is not posted
        "due_from_nuvyra": D("50.00"),
        "service_revenue": D("-150.00"),
        "discounts": D("15.00"),
        "output_vat": D("-20.25"),
        "tips_payable": D("-20.00"),
    }

    till = (await client.get(f"{c['base']}/cash-drawers/{drawer['id']}")).json()
    assert till["expected"] == "225.25"

    again = await client.post(
        f"{c['base']}/bookings/{booking.id}/checkout", json={"discount": "0.00"}
    )
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "booking_already_invoiced"


async def test_cash_needs_an_open_drawer(client, db_session, counter):
    booking = await _booking(db_session, counter)
    response = await client.post(
        f"{counter['base']}/bookings/{booking.id}/checkout",
        json={"tenders": [{"tender": "cash", "amount": "172.50"}]},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "cash_drawer_not_open"


async def test_a_credit_note_refunds_from_the_till_and_reverses_revenue(
    client, db_session, counter
):
    c = counter
    booking = await _booking(db_session, c, price="115.00")
    await _open_drawer(client, c)
    sale = (
        await client.post(
            f"{c['base']}/bookings/{booking.id}/checkout",
            json={"tenders": [{"tender": "cash", "amount": "115.00"}]},
        )
    ).json()
    invoice_id = sale["invoice"]["document"]["id"]

    response = await client.post(
        f"{c['base']}/invoices/{invoice_id}/credit-notes",
        json={"amount": "57.50", "reason": "Colour did not take", "refund_tender": "cash"},
    )
    assert response.status_code == 201, response.text
    view = response.json()
    [note] = view["credit_notes"]
    assert note["number"] == "CN-000002"
    assert note["original_invoice_id"] == invoice_id
    assert note["vat_total"] == "7.50"
    assert view["balance"] == "0.00"

    balances = await _balances(db_session, c)
    assert balances["cash"] == D("57.50")
    assert balances["sales_returns"] == D("50.00")
    assert balances["output_vat"] == D("-7.50")

    too_much = await client.post(
        f"{c['base']}/invoices/{invoice_id}/credit-notes",
        json={"amount": "100.00", "reason": "Again"},
    )
    assert too_much.status_code == 422
    assert too_much.json()["error"]["code"] == "credit_exceeds_invoice"


async def test_the_drawer_close_posts_over_and_short(client, db_session, counter):
    c = counter
    booking = await _booking(db_session, c, price="100.00")
    drawer = await _open_drawer(client, c, "50.00")
    await client.post(
        f"{c['base']}/bookings/{booking.id}/checkout",
        json={"tenders": [{"tender": "cash", "amount": "100.00"}]},
    )
    moved = await client.post(
        f"{c['base']}/cash-drawers/{drawer['id']}/movements",
        json={"kind": "drop_to_bank", "amount": "60.00"},
    )
    assert moved.json()["expected"] == "90.00"

    closed = await client.post(
        f"{c['base']}/cash-drawers/{drawer['id']}/close",
        json={"denominations": {"50": 1, "10": 3, "5": 1}},
    )
    assert closed.status_code == 200, closed.text
    assert closed.json()["difference"] == "-5.00"
    balances = await _balances(db_session, c)
    assert balances["cash"] == D("35.00")
    assert balances["bank"] == D("60.00")
    assert balances["cash_over_short"] == D("5.00")


async def test_a_completed_visit_nobody_checked_out_is_invoiced_at_night(db_session, counter):
    c = counter
    booking = await _booking(db_session, c, status=BookingStatus.COMPLETED, price="115.00")
    sales = build_sales_service(db_session, c["tenant"].id)
    issued = await sales.invoice_uncollected(c["business"].id, day=booking.starts_at.date())
    again = await sales.invoice_uncollected(c["business"].id, day=booking.starts_at.date())

    assert (issued, again) == (1, 0)
    assert (await _balances(db_session, c))["receivables"] == D("115.00")


async def test_numbers_stay_gapless_when_an_issue_is_rolled_back(client, db_session, counter):
    c = counter
    first = await _booking(db_session, c, price="115.00", hours_ago=1)
    second = await _booking(db_session, c, price="115.00", hours_ago=3)
    sales = build_sales_service(db_session, c["tenant"].id)

    with pytest.raises(RuntimeError):
        async with db_session.begin_nested():
            await sales.invoice_completed_booking(first.id)  # not completed yet: no invoice
            await sales.checkout(
                first.id,
                discount=D("0"),
                tenders=[],
                tips=[],
                actor_id=None,
                may_exceed_discount_limit=True,
            )
            raise RuntimeError("the request failed after the invoice was numbered")

    result = await sales.checkout(
        second.id,
        discount=D("0"),
        tenders=[],
        tips=[],
        actor_id=None,
        may_exceed_discount_limit=True,
    )
    assert result.view.invoice.number == "INV-000001"


async def test_a_receptionist_cannot_go_over_the_discount_limit(
    app, client, db_session, as_owner, counter
):
    from app.core.security import Principal, PrincipalKind, get_principal
    from app.modules.identity.domain import MembershipRole
    from app.modules.identity.models import Membership, User

    c = counter
    user = User(email=f"desk-{uuid4().hex[:6]}@example.com", full_name="Desk", password_hash="x")
    db_session.add(user)
    await db_session.flush()
    async with as_owner():
        db_session.add(
            Membership(user_id=user.id, tenant_id=c["tenant"].id, role=MembershipRole.RECEPTIONIST)
        )
        await db_session.flush()
    app.dependency_overrides[get_principal] = lambda: Principal(
        subject_id=user.id, kind=PrincipalKind.STAFF, tenant_ids=frozenset({c["tenant"].id})
    )
    booking = await _booking(db_session, c, price="100.00")

    response = await client.post(
        f"{c['base']}/bookings/{booking.id}/checkout", json={"discount": "20.00"}
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "discount_needs_manager"

    reports = await client.get(f"{c['books']}/reports/trial-balance")
    assert reports.status_code == 403


async def test_an_issued_invoice_cannot_be_edited_in_the_database(client, db_session, counter):
    booking = await _booking(db_session, counter, price="115.00")
    sale = (await client.post(f"{counter['base']}/bookings/{booking.id}/checkout", json={})).json()
    with pytest.raises(Exception, match="permission denied"):
        async with db_session.begin_nested():
            await db_session.execute(
                text("UPDATE tax_invoices SET total = 1 WHERE id = :id"),
                {"id": sale["invoice"]["document"]["id"]},
            )
