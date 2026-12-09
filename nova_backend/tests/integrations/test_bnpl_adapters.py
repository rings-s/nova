"""The Tabby and Tamara adapters against `httpx.MockTransport`: the requests they
send match the vendors' documented shapes (read 2026-12-09), and what comes back
is normalised to `BnplStatus`. No network, no database."""

import base64
import hashlib
import hmac
import json
import time
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest

from app.integrations.payments.bnpl import (
    BnplBuyer,
    BnplCheckoutRequest,
    BnplLine,
    BnplRejectedError,
    BnplStatus,
)
from app.integrations.payments.moyasar import PaymentGatewayError
from app.integrations.payments.tabby import TabbyGateway
from app.integrations.payments.tamara import TamaraGateway, verify_hs256


def _request() -> BnplCheckoutRequest:
    return BnplCheckoutRequest(
        reference_id="pay-1",
        amount=Decimal("400.00"),
        currency="SAR",
        description="Nuvyra booking AB12",
        buyer=BnplBuyer(
            name="Sara Al Harbi",
            phone="+966500000001",
            email="sara@example.com",
            registered_since=datetime(2026, 1, 2, tzinfo=UTC),
        ),
        lines=[BnplLine(reference_id="bk-1", title="Haircut", unit_amount=Decimal("400.00"))],
        city="Riyadh",
        address="Olaya branch",
        success_url="https://app.example/bookings?payment=pay-1",
        cancel_url="https://app.example/bookings?payment=pay-1",
        failure_url="https://app.example/bookings?payment=pay-1",
        locale="ar",
    )


def _recorder(answers: dict[str, httpx.Response]):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return answers[f"{request.method} {request.url.path}"]

    return seen, httpx.MockTransport(handler)


class TestTabby:
    def _gateway(self, transport) -> TabbyGateway:
        return TabbyGateway(
            secret_key="sk_test_x",
            merchant_code="NUVYRA",
            webhook_header="X-Nuvyra-Webhook-Secret",
            webhook_secret="hook-secret",
            transport=transport,
        )

    async def test_checkout_sends_the_documented_session_and_reads_the_web_url(self) -> None:
        seen, transport = _recorder(
            {
                "POST /api/v2/checkout": httpx.Response(
                    200,
                    json={
                        "id": "sess-1",
                        "status": "created",
                        "payment": {"id": "tp-1", "status": "CREATED"},
                        "configuration": {
                            "available_products": {
                                "installments": [{"web_url": "https://checkout.tabby.ai/x"}]
                            }
                        },
                    },
                )
            }
        )

        checkout = await self._gateway(transport).create_checkout(_request())

        assert checkout.order_id == "tp-1"
        assert checkout.redirect_url == "https://checkout.tabby.ai/x"
        (sent,) = seen
        assert str(sent.url).startswith("https://api.tabby.sa/api/v2/checkout")
        assert sent.headers["authorization"] == "Bearer sk_test_x"
        body = json.loads(sent.content)
        assert body["merchant_code"] == "NUVYRA"
        assert body["lang"] == "ar"
        # Tabby takes amounts as strings.
        assert body["payment"]["amount"] == "400.00"
        assert body["payment"]["order"]["reference_id"] == "pay-1"
        assert body["payment"]["order"]["items"][0]["unit_price"] == "400.00"
        assert body["payment"]["buyer_history"]["registered_since"].startswith("2026-01-02")
        assert set(body["payment"]["shipping_address"]) == {"city", "address", "zip"}
        assert body["merchant_urls"]["success"].endswith("payment=pay-1")

    async def test_a_rejected_session_raises_with_its_reason(self) -> None:
        _, transport = _recorder(
            {
                "POST /api/v2/checkout": httpx.Response(
                    200,
                    json={
                        "status": "rejected",
                        "configuration": {
                            "available_products": {},
                            "products": {
                                "installments": {"rejection_reason": "order_amount_too_high"}
                            },
                        },
                    },
                )
            }
        )

        with pytest.raises(BnplRejectedError) as raised:
            await self._gateway(transport).create_checkout(_request())
        assert raised.value.reason == "order_amount_too_high"

    @pytest.mark.parametrize(
        ("remote", "expected"),
        [
            ("CREATED", BnplStatus.PENDING),
            ("AUTHORIZED", BnplStatus.AUTHORIZED),
            ("CLOSED", BnplStatus.CAPTURED),
            ("REJECTED", BnplStatus.FAILED),
            ("EXPIRED", BnplStatus.FAILED),
        ],
    )
    async def test_payment_statuses_are_normalised(self, remote, expected) -> None:
        _, transport = _recorder(
            {
                "GET /api/v2/payments/tp-1": httpx.Response(
                    200,
                    json={
                        "id": "tp-1",
                        "status": remote,
                        "amount": "400.00",
                        "currency": "SAR",
                        "order": {"reference_id": "pay-1"},
                    },
                )
            }
        )

        order = await self._gateway(transport).fetch_order("tp-1")

        assert order.status is expected
        assert order.amount == Decimal("400.00")
        assert order.reference_id == "pay-1"

    async def test_capture_names_an_idempotency_reference(self) -> None:
        seen, transport = _recorder(
            {"POST /api/v2/payments/tp-1/captures": httpx.Response(200, json={"id": "tp-1"})}
        )

        await self._gateway(transport).capture(
            "tp-1", amount=Decimal("400"), currency="SAR", reference_id="pay-1"
        )

        assert json.loads(seen[0].content) == {"amount": "400.00", "reference_id": "capture-pay-1"}

    async def test_an_error_answer_is_a_gateway_error(self) -> None:
        _, transport = _recorder(
            {"GET /api/v2/payments/tp-1": httpx.Response(401, json={"error": "no"})}
        )

        with pytest.raises(PaymentGatewayError):
            await self._gateway(transport).fetch_order("tp-1")

    def test_the_webhook_needs_the_registered_header_value(self) -> None:
        gateway = self._gateway(None)

        good = {"x-nuvyra-webhook-secret": "hook-secret"}
        assert gateway.verify_webhook(headers=good, query={}, body={})
        assert not gateway.verify_webhook(
            headers={"x-nuvyra-webhook-secret": "hook-secreT"}, query={}, body={}
        )
        assert not gateway.verify_webhook(headers={}, query={}, body={})


def _jwt(claims: dict, key: str, alg: str = "HS256") -> str:
    def b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    head = b64(json.dumps({"alg": alg, "typ": "JWT"}).encode())
    body = b64(json.dumps(claims).encode())
    signature = hmac.new(key.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{b64(signature)}"


class TestTamara:
    def _gateway(self, transport) -> TamaraGateway:
        return TamaraGateway(
            api_token="tamara-token", notification_token="notify-key", transport=transport
        )

    async def test_checkout_sends_the_documented_order(self) -> None:
        seen, transport = _recorder(
            {
                "POST /checkout": httpx.Response(
                    200,
                    json={
                        "order_id": "tm-1",
                        "checkout_id": "chk-1",
                        "checkout_url": "https://checkout-sandbox.tamara.co/x",
                        "status": "new",
                    },
                )
            }
        )

        checkout = await self._gateway(transport).create_checkout(_request())

        assert (checkout.order_id, checkout.checkout_id) == ("tm-1", "chk-1")
        (sent,) = seen
        assert str(sent.url).startswith("https://api-sandbox.tamara.co/checkout")
        body = json.loads(sent.content)
        for required in (
            "total_amount",
            "shipping_amount",
            "tax_amount",
            "order_reference_id",
            "risk_assessment",
            "consumer",
            "items",
            "country_code",
            "description",
            "merchant_url",
            "locale",
            "platform",
            "is_mobile",
        ):
            assert required in body, required
        # Tamara takes amounts as numbers.
        assert body["total_amount"] == {"amount": 400.0, "currency": "SAR"}
        assert body["locale"] == "ar_SA"
        assert body["consumer"]["first_name"] == "Sara"
        assert body["consumer"]["last_name"] == "Al Harbi"
        assert set(body["items"][0]) >= {"reference_id", "name", "sku", "quantity", "total_amount"}

    @pytest.mark.parametrize(
        ("remote", "expected"),
        [
            ("new", BnplStatus.PENDING),
            ("approved", BnplStatus.APPROVED),
            ("authorised", BnplStatus.AUTHORIZED),
            ("fully_captured", BnplStatus.CAPTURED),
            ("declined", BnplStatus.FAILED),
            ("expired", BnplStatus.FAILED),
            ("canceled", BnplStatus.FAILED),
        ],
    )
    async def test_order_statuses_are_normalised(self, remote, expected) -> None:
        _, transport = _recorder(
            {
                "GET /orders/tm-1": httpx.Response(
                    200,
                    json={
                        "order_id": "tm-1",
                        "order_reference_id": "pay-1",
                        "status": remote,
                        "total_amount": {"amount": 400, "currency": "SAR"},
                    },
                )
            }
        )

        order = await self._gateway(transport).fetch_order("tm-1")

        assert order.status is expected
        assert order.amount == Decimal("400")

    async def test_authorise_capture_and_refund_use_the_documented_paths(self) -> None:
        seen, transport = _recorder(
            {
                "POST /orders/tm-1/authorise": httpx.Response(200, json={"status": "authorised"}),
                "POST /payments/capture": httpx.Response(200, json={"capture_id": "c1"}),
                "POST /payments/simplified-refund/tm-1": httpx.Response(
                    200, json={"refund_id": "r1"}
                ),
            }
        )
        gateway = self._gateway(transport)

        await gateway.authorise("tm-1")
        await gateway.capture("tm-1", amount=Decimal("400"), currency="SAR", reference_id="p")
        refund_id = await gateway.refund(
            "tm-1", amount=Decimal("50"), currency="SAR", reference_id="rf", reason=None
        )

        assert refund_id == "r1"
        capture = json.loads(seen[1].content)
        assert capture["order_id"] == "tm-1"
        assert set(capture["shipping_info"]) >= {"shipped_at", "shipping_company"}
        refund = json.loads(seen[2].content)
        assert refund["total_amount"] == {"amount": 50.0, "currency": "SAR"}
        assert refund["comment"]

    def test_the_webhook_token_is_checked_from_the_query_or_the_header(self) -> None:
        gateway = self._gateway(None)
        token = _jwt({"iat": int(time.time())}, "notify-key")

        assert gateway.verify_webhook(headers={}, query={"tamaraToken": token}, body={})
        assert gateway.verify_webhook(
            headers={"authorization": f"Bearer {token}"}, query={}, body={}
        )
        forged = _jwt({"iat": int(time.time())}, "other-key")
        assert not gateway.verify_webhook(headers={}, query={"tamaraToken": forged}, body={})
        assert not gateway.verify_webhook(headers={}, query={}, body={})


class TestHs256:
    def test_an_expired_token_is_refused(self) -> None:
        assert not verify_hs256(_jwt({"exp": 100}, "k"), "k", now=200)
        assert verify_hs256(_jwt({"exp": 300}, "k"), "k", now=200)

    def test_another_algorithm_is_refused(self) -> None:
        assert not verify_hs256(_jwt({}, "k", alg="none"), "k")

    @pytest.mark.parametrize("garbage", ["", "a.b", "a.b.c", "x" * 40])
    def test_garbage_is_refused(self, garbage: str) -> None:
        assert not verify_hs256(garbage, "k")
