"""Tabby and Tamara through the API (ADR-0022): the full price, the provider's own
record before anything is captured, and webhooks that decide nothing alone.

The providers are fakes behind `get_bnpl_gateways`; the adapters' HTTP is
tested in `tests/integrations/test_bnpl_adapters.py`.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import set_tenant_scope
from app.integrations.payments.bnpl import (
    BnplCheckout,
    BnplCheckoutRequest,
    BnplOrder,
    BnplRejectedError,
    BnplStatus,
    NotConfiguredBnplGateway,
)
from app.modules.booking.models import BookingRecord
from app.modules.payment.dependencies import get_bnpl_gateways
from app.modules.payment.models import PaymentRecord

SECRET = "whsec-test-value"


@dataclass
class FakeBnpl:
    name: str
    min_amount: Decimal = Decimal("1")
    max_amount: Decimal = Decimal("5000")
    #: What `fetch_order` reports next.
    status: BnplStatus = BnplStatus.PENDING
    amount: Decimal | None = None
    currency: str = "SAR"
    reject: bool = False
    opened: list[BnplCheckoutRequest] = field(default_factory=list)
    authorised: list[str] = field(default_factory=list)
    captured: list[tuple[str, Decimal]] = field(default_factory=list)
    refunded: list[tuple[str, Decimal]] = field(default_factory=list)

    async def create_checkout(self, request: BnplCheckoutRequest) -> BnplCheckout:
        if self.reject:
            raise BnplRejectedError(self.name, "not_available")
        self.opened.append(request)
        return BnplCheckout(
            checkout_id=f"{self.name}_chk",
            order_id=f"{self.name}_ord",
            redirect_url="https://pay.example/x",
        )

    async def fetch_order(self, order_id: str) -> BnplOrder:
        request = self.opened[-1]
        status = BnplStatus.CAPTURED if self.captured else self.status
        return BnplOrder(
            order_id=order_id,
            status=status,
            amount=self.amount if self.amount is not None else request.amount,
            currency=self.currency,
            reference_id=request.reference_id,
            raw_status=status.value,
        )

    async def authorise(self, order_id: str) -> None:
        self.authorised.append(order_id)

    async def capture(
        self, order_id: str, *, amount: Decimal, currency: str, reference_id: str
    ) -> None:
        self.captured.append((order_id, amount))

    async def refund(self, order_id: str, *, amount, currency, reference_id, reason) -> str | None:
        self.refunded.append((order_id, amount))
        return "rf_1"

    def verify_webhook(self, *, headers, query, body) -> bool:
        return headers.get("x-test-secret") == SECRET

    def webhook_order_id(self, body: dict[str, Any]) -> str | None:
        return body.get("id")

    def webhook_event_id(self, body: dict[str, Any]) -> str:
        return f"{body.get('id')}:{body.get('status')}"


@pytest.fixture
def providers(app: FastAPI) -> dict[str, Any]:
    gateways: dict[str, Any] = {"tabby": FakeBnpl("tabby"), "tamara": FakeBnpl("tamara")}
    app.dependency_overrides[get_bnpl_gateways] = lambda: gateways
    return gateways


@pytest.fixture
async def booking(
    db_session,
    tenant_factory,
    business_factory,
    location_factory,
    service_factory,
    provider_factory,
    qualify,
    customer_factory,
) -> BookingRecord:
    tenant = await tenant_factory()
    business = await business_factory(tenant)
    location = await location_factory(business)
    service = await service_factory(location)
    provider = await provider_factory(location)
    await qualify(provider, service)
    customer = await customer_factory(tenant)
    await set_tenant_scope(db_session, tenant.id)
    record = BookingRecord(
        tenant_id=tenant.id,
        business_id=business.id,
        location_id=location.id,
        service_id=service.id,
        provider_id=provider.id,
        customer_id=customer.id,
        starts_at=datetime.now(UTC) + timedelta(days=2),
        ends_at=datetime.now(UTC) + timedelta(days=2, hours=1),
        price=Decimal("400.00"),
        currency="SAR",
        status="draft",
        source="direct_link",
    )
    db_session.add(record)
    await db_session.flush()
    return record


async def _open(client: AsyncClient, booking: BookingRecord, method: str):
    return await client.post(
        f"/api/v1/tenants/{booking.tenant_id}/payments/intents",
        json={
            "booking_id": str(booking.id),
            "return_url": f"{get_settings().public_app_url}/bookings?tenant={booking.tenant_id}",
            "method": method,
            "locale": "en",
        },
    )


async def _sync(client: AsyncClient, booking: BookingRecord, payment_id: str):
    return await client.post(f"/api/v1/tenants/{booking.tenant_id}/payments/{payment_id}/sync")


async def _row(db_session, payment_id: str) -> PaymentRecord:
    result = await db_session.execute(
        select(PaymentRecord).where(PaymentRecord.id == UUID(payment_id))
    )
    row = result.scalar_one()
    await db_session.refresh(row)
    return row


class TestOptions:
    async def test_card_takes_the_deposit_and_instalments_the_full_price(
        self, client: AsyncClient, booking: BookingRecord, providers
    ) -> None:
        providers["tamara"] = NotConfiguredBnplGateway("tamara")

        response = await client.get(
            f"/api/v1/tenants/{booking.tenant_id}/payments/options",
            params={"booking_id": str(booking.id)},
        )

        assert response.status_code == 200
        options = {o["method"]: o for o in response.json()}
        # The default deposit policy is 0%, which pays the full price by card too.
        assert Decimal(options["card"]["amount"]) == Decimal("400")
        assert Decimal(options["tabby"]["amount"]) == Decimal("400")
        assert options["tabby"]["available"] is True
        assert options["tamara"]["available"] is False

    async def test_an_amount_outside_the_providers_limits_is_not_offered(
        self, client: AsyncClient, booking: BookingRecord, providers
    ) -> None:
        providers["tabby"].max_amount = Decimal("300")

        response = await client.get(
            f"/api/v1/tenants/{booking.tenant_id}/payments/options",
            params={"booking_id": str(booking.id)},
        )

        options = {o["method"]: o for o in response.json()}
        assert options["tabby"]["available"] is False


class TestCheckout:
    async def test_instalments_open_a_checkout_for_the_full_price(
        self, client: AsyncClient, db_session, booking: BookingRecord, providers
    ) -> None:
        response = await _open(client, booking, "tabby")

        assert response.status_code == 201, response.text
        body = response.json()
        assert body["redirect_url"] == "https://pay.example/x"
        assert body["checkout"] is None
        assert body["payment"]["gateway"] == "tabby"
        assert Decimal(body["payment"]["amount"]) == Decimal("400.00")

        (opened,) = providers["tabby"].opened
        assert opened.amount == Decimal("400.00")
        assert opened.reference_id == body["payment"]["id"]
        assert opened.locale == "en"
        assert f"payment={body['payment']['id']}" in opened.success_url
        await db_session.refresh(booking)
        assert booking.status == "pending_payment"

    async def test_an_amount_out_of_range_is_refused_before_anything_opens(
        self, client: AsyncClient, booking: BookingRecord, providers
    ) -> None:
        providers["tamara"].max_amount = Decimal("100")

        response = await _open(client, booking, "tamara")

        assert response.status_code == 422
        assert response.json()["error"]["code"] == "bnpl_amount_out_of_range"
        assert providers["tamara"].opened == []

    async def test_a_provider_that_declines_says_so(
        self, client: AsyncClient, booking: BookingRecord, providers
    ) -> None:
        providers["tabby"].reject = True

        response = await _open(client, booking, "tabby")

        assert response.status_code == 422
        assert response.json()["error"]["code"] == "bnpl_rejected"

    async def test_a_provider_without_keys_answers_503(
        self, client: AsyncClient, booking: BookingRecord, providers
    ) -> None:
        providers["tabby"] = NotConfiguredBnplGateway("tabby")

        response = await _open(client, booking, "tabby")

        assert response.status_code == 503
        assert response.json()["error"]["code"] == "integration_not_configured"


class TestSync:
    async def test_an_approved_tamara_order_is_authorised_captured_and_confirms_the_booking(
        self, client: AsyncClient, db_session, booking: BookingRecord, providers
    ) -> None:
        payment_id = (await _open(client, booking, "tamara")).json()["payment"]["id"]
        providers["tamara"].status = BnplStatus.APPROVED

        response = await _sync(client, booking, payment_id)

        assert response.status_code == 200
        assert response.json()["status"] == "captured"
        assert providers["tamara"].authorised == ["tamara_ord"]
        assert providers["tamara"].captured == [("tamara_ord", Decimal("400.00"))]
        await db_session.refresh(booking)
        assert booking.status == "confirmed"

    async def test_an_authorised_tabby_payment_is_captured_without_an_authorise_call(
        self, client: AsyncClient, booking: BookingRecord, providers
    ) -> None:
        payment_id = (await _open(client, booking, "tabby")).json()["payment"]["id"]
        providers["tabby"].status = BnplStatus.AUTHORIZED

        response = await _sync(client, booking, payment_id)

        assert response.json()["status"] == "captured"
        assert providers["tabby"].captured == [("tabby_ord", Decimal("400.00"))]

    async def test_an_order_for_a_different_amount_is_not_captured(
        self, client: AsyncClient, db_session, booking: BookingRecord, providers
    ) -> None:
        payment_id = (await _open(client, booking, "tabby")).json()["payment"]["id"]
        providers["tabby"].status = BnplStatus.AUTHORIZED
        providers["tabby"].amount = Decimal("1.00")

        response = await _sync(client, booking, payment_id)

        assert response.json()["status"] == "pending"
        assert providers["tabby"].captured == []
        await db_session.refresh(booking)
        assert booking.status == "pending_payment"

    async def test_a_declined_order_fails_the_payment(
        self, client: AsyncClient, booking: BookingRecord, providers
    ) -> None:
        payment_id = (await _open(client, booking, "tamara")).json()["payment"]["id"]
        providers["tamara"].status = BnplStatus.FAILED

        response = await _sync(client, booking, payment_id)

        assert response.json()["status"] == "failed"


class TestWebhook:
    async def test_a_webhook_without_the_registered_secret_is_refused(
        self, client: AsyncClient, booking: BookingRecord, providers
    ) -> None:
        await _open(client, booking, "tabby")

        response = await client.post(
            "/api/v1/webhooks/tabby",
            json={"id": "tabby_ord", "status": "authorized"},
            headers={"X-Test-Secret": "guess"},
        )

        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_webhook_signature"
        assert providers["tabby"].captured == []

    async def test_a_verified_webhook_captures_after_reading_the_order_back(
        self, client: AsyncClient, db_session, booking: BookingRecord, providers
    ) -> None:
        payment_id = (await _open(client, booking, "tabby")).json()["payment"]["id"]
        providers["tabby"].status = BnplStatus.AUTHORIZED
        delivery = {
            "json": {"id": "tabby_ord", "status": "authorized"},
            "headers": {"X-Test-Secret": SECRET},
        }

        first = await client.post("/api/v1/webhooks/tabby", **delivery)
        again = await client.post("/api/v1/webhooks/tabby", **delivery)

        assert first.json()["status"] == "processed"
        assert again.json()["status"] == "duplicate"
        assert providers["tabby"].captured == [("tabby_ord", Decimal("400.00"))]
        row = await _row(db_session, payment_id)
        assert row.status == "captured"
        assert row.webhook_verified is True

    async def test_a_claim_the_provider_does_not_confirm_is_retried(
        self, client: AsyncClient, db_session, booking: BookingRecord, providers
    ) -> None:
        payment_id = (await _open(client, booking, "tabby")).json()["payment"]["id"]
        # The webhook says authorised; Tabby's own record still says created.

        response = await client.post(
            "/api/v1/webhooks/tabby",
            json={"id": "tabby_ord", "status": "authorized"},
            headers={"X-Test-Secret": SECRET},
        )

        assert response.status_code == 503
        assert (await _row(db_session, payment_id)).status == "pending"

    async def test_an_unknown_order_is_acknowledged_and_ignored(
        self, client: AsyncClient, providers
    ) -> None:
        response = await client.post(
            "/api/v1/webhooks/tamara",
            json={"id": "nobody", "status": "approved"},
            headers={"X-Test-Secret": SECRET},
        )

        assert response.json()["status"] == "unknown_payment"


class TestRefund:
    async def test_a_refund_goes_to_the_provider_that_was_paid(
        self, client: AsyncClient, booking: BookingRecord, providers
    ) -> None:
        payment_id = (await _open(client, booking, "tamara")).json()["payment"]["id"]
        providers["tamara"].status = BnplStatus.AUTHORIZED
        await _sync(client, booking, payment_id)

        response = await client.post(
            f"/api/v1/tenants/{booking.tenant_id}/payments/{payment_id}/refund",
            json={"amount": "100.00", "reason": "Service shortened"},
        )

        assert response.status_code == 200, response.text
        assert response.json()["status"] == "partially_refunded"
        assert providers["tamara"].refunded == [("tamara_ord", Decimal("100.00"))]
