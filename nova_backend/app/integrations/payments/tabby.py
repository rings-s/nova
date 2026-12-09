"""Tabby "Pay in 4" adapter (ADR-0022).

Written against docs.tabby.ai (read 2026-12-09):

- **Hosts.** Saudi merchants use `https://api.tabby.sa` (the UAE host is
  `api.tabby.ai`). There is no separate sandbox: a `sk_test_…` key makes test
  sessions on the same host.
- **Auth** is `Authorization: Bearer <secret key>`.
- **Checkout**: `POST /api/v2/checkout` with `payment` (amount as a *string*,
  currency, buyer {name, email, phone}, order {reference_id, items}, buyer_history
  {registered_since}, shipping_address {city, address, zip}), `lang` and
  `merchant_code`, and `merchant_urls`. The answer's `status` is `created` or
  `rejected`; the payment id is `payment.id` and the page is
  `configuration.available_products.installments[0].web_url`.
- **Payment**: `GET /api/v2/payments/{id}`; status `CREATED`, `AUTHORIZED`,
  `CLOSED` (captured in full), `REJECTED`, `EXPIRED`. Capture is the merchant's:
  `POST /api/v2/payments/{id}/captures {amount, reference_id}` (the reference is
  an idempotency key). Refund: `POST …/refunds {amount, reference_id, reason}`,
  only once captured.
- **Webhooks** carry the payment (`id`, lowercase `status`, `amount`, `order`,
  `captures`) and authenticate only by a header title and value the merchant
  chose when registering the webhook (`POST /api/v1/webhooks`). Tabby's own
  guidance: treat them as notifications and read the payment back.

To confirm with Tabby before go-live: SAR is enabled for the merchant code,
capture is manual for the account, and the amount limits (Tabby recommends no
hard-coded limits; `TABBY_MIN_AMOUNT`/`TABBY_MAX_AMOUNT` only hide the option).
"""

import hmac
import logging
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.integrations.payments.bnpl import (
    BnplCheckout,
    BnplCheckoutRequest,
    BnplOrder,
    BnplRejectedError,
    BnplStatus,
    money_str,
)
from app.integrations.payments.moyasar import PaymentGatewayError

logger = logging.getLogger(__name__)

_STATUSES = {
    "created": BnplStatus.PENDING,
    "authorized": BnplStatus.AUTHORIZED,
    "closed": BnplStatus.CAPTURED,
    "rejected": BnplStatus.FAILED,
    "expired": BnplStatus.FAILED,
}


class TabbyGateway:
    name = "tabby"

    def __init__(
        self,
        *,
        secret_key: str,
        merchant_code: str,
        webhook_header: str,
        webhook_secret: str | None,
        base_url: str = "https://api.tabby.sa",
        min_amount: Decimal = Decimal("1"),
        max_amount: Decimal = Decimal("5000"),
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.secret_key = secret_key
        self.merchant_code = merchant_code
        self.webhook_header = webhook_header.lower()
        self.webhook_secret = webhook_secret
        self.base_url = base_url.rstrip("/")
        self.min_amount = min_amount
        self.max_amount = max_amount
        self.timeout_seconds = timeout_seconds
        self._transport = transport

    async def _request(self, method: str, path: str, json: dict | None = None) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds, transport=self._transport
            ) as client:
                response = await client.request(
                    method,
                    f"{self.base_url}{path}",
                    headers={"Authorization": f"Bearer {self.secret_key}"},
                    json=json,
                )
        except httpx.HTTPError as exc:
            logger.warning("tabby_unreachable", extra={"path": path, "error": type(exc).__name__})
            raise PaymentGatewayError() from exc
        if response.status_code >= 400:
            logger.error(
                "tabby_request_failed",
                extra={"path": path, "status": response.status_code, "body": response.text[:300]},
            )
            raise PaymentGatewayError()
        return response.json()

    async def create_checkout(self, request: BnplCheckoutRequest) -> BnplCheckout:
        body = {
            "payment": {
                "amount": money_str(request.amount),
                "currency": request.currency,
                "description": request.description,
                "buyer": {
                    "name": request.buyer.name,
                    "email": request.buyer.email or "",
                    "phone": request.buyer.phone,
                },
                "buyer_history": {
                    "registered_since": request.buyer.registered_since.isoformat(),
                    "loyalty_level": 0,
                },
                "order": {
                    "reference_id": request.reference_id,
                    "items": [
                        {
                            "reference_id": line.reference_id,
                            "title": line.title,
                            "quantity": line.quantity,
                            "unit_price": money_str(line.unit_amount),
                            "category": "beauty_services",
                        }
                        for line in request.lines
                    ],
                },
                "shipping_address": {
                    "city": request.city,
                    "address": request.address,
                    "zip": "00000",
                },
            },
            "lang": request.locale,
            "merchant_code": self.merchant_code,
            "merchant_urls": {
                "success": request.success_url,
                "cancel": request.cancel_url,
                "failure": request.failure_url,
            },
        }
        answer = await self._request("POST", "/api/v2/checkout", body)
        if answer.get("status") != "created":
            reason = (
                ((answer.get("configuration") or {}).get("products") or {}).get("installments")
                or {}
            ).get("rejection_reason")
            raise BnplRejectedError(self.name, reason)
        installments = ((answer.get("configuration") or {}).get("available_products") or {}).get(
            "installments"
        ) or []
        web_url = installments[0].get("web_url") if installments else None
        payment_id = (answer.get("payment") or {}).get("id")
        if not web_url or not payment_id:
            raise BnplRejectedError(self.name, "no_checkout_url")
        return BnplCheckout(
            checkout_id=str(answer.get("id") or payment_id),
            order_id=str(payment_id),
            redirect_url=str(web_url),
        )

    async def fetch_order(self, order_id: str) -> BnplOrder:
        payment = await self._request("GET", f"/api/v2/payments/{order_id}")
        raw_status = str(payment.get("status") or "").lower()
        status = _STATUSES.get(raw_status, BnplStatus.PENDING)
        try:
            amount = Decimal(str(payment.get("amount")))
        except (InvalidOperation, ValueError):
            amount = Decimal("-1")
        if status is BnplStatus.AUTHORIZED and _captured(payment) >= amount > 0:
            # A full capture is reported as CLOSED, but a webhook can arrive
            # between the capture and the close.
            status = BnplStatus.CAPTURED
        return BnplOrder(
            order_id=str(payment.get("id") or order_id),
            status=status,
            amount=amount,
            currency=str(payment.get("currency") or ""),
            reference_id=(payment.get("order") or {}).get("reference_id"),
            raw_status=raw_status,
            raw=payment,
        )

    async def authorise(self, order_id: str) -> None:
        """Nothing to do: Tabby authorises when the customer is approved."""

    async def capture(
        self, order_id: str, *, amount: Decimal, currency: str, reference_id: str
    ) -> None:
        await self._request(
            "POST",
            f"/api/v2/payments/{order_id}/captures",
            {"amount": money_str(amount), "reference_id": f"capture-{reference_id}"},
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
            f"/api/v2/payments/{order_id}/refunds",
            {"amount": money_str(amount), "reference_id": reference_id, "reason": reason or ""},
        )
        refunds = answer.get("refunds") or []
        return str(refunds[-1].get("id")) if refunds else None

    def verify_webhook(
        self, *, headers: dict[str, str], query: dict[str, str], body: dict[str, Any]
    ) -> bool:
        if not self.webhook_secret:
            return False
        presented = headers.get(self.webhook_header, "")
        return hmac.compare_digest(presented.encode(), self.webhook_secret.encode())

    def webhook_order_id(self, body: dict[str, Any]) -> str | None:
        value = body.get("id")
        return str(value) if value else None

    def webhook_event_id(self, body: dict[str, Any]) -> str:
        # Tabby sends no event id: a payment's status and how many captures and
        # refunds it has is what one delivery means.
        return ":".join(
            [
                str(body.get("id") or ""),
                str(body.get("status") or ""),
                str(len(body.get("captures") or [])),
                str(len(body.get("refunds") or [])),
            ]
        )


def _captured(payment: dict[str, Any]) -> Decimal:
    total = Decimal("0")
    for capture in payment.get("captures") or []:
        try:
            total += Decimal(str(capture.get("amount")))
        except (InvalidOperation, ValueError):
            continue
    return total
