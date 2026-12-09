"""Tamara adapter (ADR-0022).

Written against docs.tamara.co (read 2026-12-09):

- **Hosts**: `https://api-sandbox.tamara.co` and `https://api.tamara.co`
  (`TAMARA_BASE_URL`). Auth is `Authorization: Bearer <API token>`.
- **Checkout**: `POST /checkout` with `order_reference_id`, `total_amount`
  {amount (a number), currency}, `tax_amount`, `shipping_amount`, `description`,
  `country_code`, `locale` (`ar_SA`/`en_US`), `items` (reference_id, name, sku,
  quantity, total_amount), `consumer` (first_name, last_name, phone_number,
  email), `merchant_url` {success, failure, cancel}, `platform`, `is_mobile`
  and `risk_assessment`. The answer carries `order_id`, `checkout_id` and
  `checkout_url`.
- **Order**: `GET /orders/{order_id}`; status `new`, `approved`, `authorised`,
  `partially_captured`, `fully_captured`, `partially_refunded`,
  `fully_refunded`, `updated`, `canceled`, `declined`, `expired`.
- An **approved** order must be authorised by the merchant
  (`POST /orders/{id}/authorise`) unless auto-authorise is on, then captured
  (`POST /payments/capture` {order_id, total_amount, shipping_info}).
  Refund: `POST /payments/simplified-refund/{order_id}` {total_amount, comment}.
- **Webhooks** (registered in the Partners Portal; `order_approved` is
  mandatory) carry `order_id`, `order_reference_id` and `event_type`, and a
  JWT signed HS256 with the *notification token*, as the `tamaraToken` query
  parameter and as `Authorization: Bearer`.

Unverified until a live sandbox run: the nested `risk_assessment` fields, and
whether the redirect back adds query parameters (the return page reads the
payment id from its own URL, so nothing depends on them).
"""

import base64
import hashlib
import hmac
import json
import logging
import time
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.integrations.payments.bnpl import (
    BnplCheckout,
    BnplCheckoutRequest,
    BnplOrder,
    BnplRejectedError,
    BnplStatus,
)
from app.integrations.payments.moyasar import PaymentGatewayError

logger = logging.getLogger(__name__)

_STATUSES = {
    "new": BnplStatus.PENDING,
    "updated": BnplStatus.PENDING,
    "approved": BnplStatus.APPROVED,
    "authorised": BnplStatus.AUTHORIZED,
    "partially_captured": BnplStatus.AUTHORIZED,
    "fully_captured": BnplStatus.CAPTURED,
    # Refunded after a capture: the capture happened. Refunds are recorded by
    # Nuvyra's own refund route, never inferred from here.
    "partially_refunded": BnplStatus.CAPTURED,
    "fully_refunded": BnplStatus.CAPTURED,
    "declined": BnplStatus.FAILED,
    "expired": BnplStatus.FAILED,
    "canceled": BnplStatus.FAILED,
}


class TamaraGateway:
    name = "tamara"

    def __init__(
        self,
        *,
        api_token: str,
        notification_token: str | None,
        base_url: str = "https://api-sandbox.tamara.co",
        min_amount: Decimal = Decimal("1"),
        max_amount: Decimal = Decimal("5000"),
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_token = api_token
        self.notification_token = notification_token
        self.base_url = base_url.rstrip("/")
        self.min_amount = min_amount
        self.max_amount = max_amount
        self.timeout_seconds = timeout_seconds
        self._transport = transport

    async def _request(self, method: str, path: str, json_body: dict | None = None) -> dict:
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds, transport=self._transport
            ) as client:
                response = await client.request(
                    method,
                    f"{self.base_url}{path}",
                    headers={"Authorization": f"Bearer {self.api_token}"},
                    json=json_body,
                )
        except httpx.HTTPError as exc:
            logger.warning("tamara_unreachable", extra={"path": path, "error": type(exc).__name__})
            raise PaymentGatewayError() from exc
        if response.status_code >= 400:
            logger.error(
                "tamara_request_failed",
                extra={"path": path, "status": response.status_code, "body": response.text[:300]},
            )
            raise PaymentGatewayError()
        return response.json() if response.content else {}

    async def create_checkout(self, request: BnplCheckoutRequest) -> BnplCheckout:
        first, _, last = request.buyer.name.strip().partition(" ")
        money = lambda amount: {"amount": float(amount), "currency": request.currency}  # noqa: E731
        body = {
            "order_reference_id": request.reference_id,
            "total_amount": money(request.amount),
            "tax_amount": money(Decimal("0")),
            "shipping_amount": money(Decimal("0")),
            "description": request.description[:256],
            "country_code": "SA",
            "payment_type": "PAY_BY_INSTALMENTS",
            "instalments": 4,
            "locale": "ar_SA" if request.locale == "ar" else "en_US",
            "items": [
                {
                    "reference_id": line.reference_id,
                    "type": "Digital",
                    "name": line.title[:255],
                    "sku": line.reference_id[:128],
                    "quantity": line.quantity,
                    "unit_price": money(line.unit_amount),
                    "total_amount": money(line.unit_amount * line.quantity),
                }
                for line in request.lines
            ],
            "consumer": {
                "first_name": first or request.buyer.name,
                "last_name": last or first or request.buyer.name,
                "phone_number": request.buyer.phone.lstrip("+"),
                **({"email": request.buyer.email} if request.buyer.email else {}),
            },
            "shipping_address": {
                "first_name": first or request.buyer.name,
                "last_name": last or first or request.buyer.name,
                "line1": request.address,
                "city": request.city,
                "country_code": "SA",
                "phone_number": request.buyer.phone.lstrip("+"),
            },
            "merchant_url": {
                "success": request.success_url,
                "failure": request.failure_url,
                "cancel": request.cancel_url,
            },
            "platform": "Nuvyra",
            "is_mobile": False,
            "risk_assessment": {
                "is_premium_customer": False,
                "account_creation_date": request.buyer.registered_since.strftime("%d-%m-%Y"),
                "total_order_count": 0,
            },
        }
        answer = await self._request("POST", "/checkout", body)
        order_id, url = answer.get("order_id"), answer.get("checkout_url")
        if not order_id or not url:
            raise BnplRejectedError(self.name, str(answer.get("status") or "no_checkout_url"))
        return BnplCheckout(
            checkout_id=str(answer.get("checkout_id") or order_id),
            order_id=str(order_id),
            redirect_url=str(url),
        )

    async def fetch_order(self, order_id: str) -> BnplOrder:
        order = await self._request("GET", f"/orders/{order_id}")
        raw_status = str(order.get("status") or "").lower()
        total = order.get("total_amount") or {}
        try:
            amount = Decimal(str(total.get("amount")))
        except (InvalidOperation, ValueError):
            amount = Decimal("-1")
        return BnplOrder(
            order_id=str(order.get("order_id") or order_id),
            status=_STATUSES.get(raw_status, BnplStatus.PENDING),
            amount=amount,
            currency=str(total.get("currency") or ""),
            reference_id=order.get("order_reference_id"),
            raw_status=raw_status,
            raw=order,
        )

    async def authorise(self, order_id: str) -> None:
        await self._request("POST", f"/orders/{order_id}/authorise")

    async def capture(
        self, order_id: str, *, amount: Decimal, currency: str, reference_id: str
    ) -> None:
        await self._request(
            "POST",
            "/payments/capture",
            {
                "order_id": order_id,
                "total_amount": {"amount": float(amount), "currency": currency},
                # A salon service is not shipped; Tamara still asks.
                "shipping_info": {
                    "shipped_at": datetime.now(UTC).isoformat(),
                    "shipping_company": "In-salon service",
                },
            },
        )

    async def refund(
        self,
        order_id: str,
        *,
        amount: Decimal,
        currency: str,
        reference_id: str,
        reason: str | None,
    ) -> str | None:
        answer = await self._request(
            "POST",
            f"/payments/simplified-refund/{order_id}",
            {
                "total_amount": {"amount": float(amount), "currency": currency},
                "comment": reason or "Refund",
                "merchant_refund_id": reference_id,
            },
        )
        refund_id = answer.get("refund_id")
        return str(refund_id) if refund_id else None

    def verify_webhook(
        self, *, headers: dict[str, str], query: dict[str, str], body: dict[str, Any]
    ) -> bool:
        if not self.notification_token:
            return False
        token = query.get("tamaraToken") or ""
        if not token:
            scheme, _, value = headers.get("authorization", "").partition(" ")
            token = value if scheme.lower() == "bearer" else ""
        return bool(token) and verify_hs256(token, self.notification_token)

    def webhook_order_id(self, body: dict[str, Any]) -> str | None:
        value = body.get("order_id")
        return str(value) if value else None

    def webhook_event_id(self, body: dict[str, Any]) -> str:
        return f"{body.get('order_id') or ''}:{body.get('event_type') or ''}"


def _b64url_decode(segment: str) -> bytes:
    return base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))


def verify_hs256(token: str, key: str, *, now: float | None = None) -> bool:
    """Checks a JWT's HS256 signature, and its `exp` when it has one."""
    try:
        header_b64, payload_b64, signature_b64 = token.split(".")
        header = json.loads(_b64url_decode(header_b64))
        if header.get("alg") != "HS256":
            return False
        expected = hmac.new(
            key.encode(), f"{header_b64}.{payload_b64}".encode(), hashlib.sha256
        ).digest()
        if not hmac.compare_digest(expected, _b64url_decode(signature_b64)):
            return False
        claims = json.loads(_b64url_decode(payload_b64))
    except (ValueError, TypeError):
        return False
    exp = claims.get("exp") if isinstance(claims, dict) else None
    return not (isinstance(exp, int | float) and exp < (now or time.time()))
