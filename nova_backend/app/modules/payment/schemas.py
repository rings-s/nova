"""payment · CONTRACT layer — API boundary DTOs.

Layer rule: pydantic only. These are not the domain model and not the table.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import Field

from app.core.schemas import ApiSchema
from app.modules.payment.domain import PaymentStatus


class CreatePaymentIntentRequest(ApiSchema):
    booking_id: UUID
    #: Where the gateway sends the customer afterwards. Must be on the origin of
    #: PUBLIC_APP_URL; anywhere else would be an open redirect behind a real
    #: payment page.
    return_url: str = Field(max_length=2000)
    metadata: dict[str, str] | None = None

    #: Staff override only: a customer who sends either field is refused with a
    #: 403. Left unset, the amount comes from the booking's own price and the
    #: tenant's deposit policy — a client must not get to decide what it owes.
    amount: Decimal | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    #: `card` is Moyasar's form (cards, Apple Pay) for the deposit; `tabby` and
    #: `tamara` split the full price into instalments (ADR-0022) and answer
    #: with `redirect_url` to the provider's page.
    method: Literal["card", "tabby", "tamara"] = "card"
    #: The language of the provider's page: `ar` or `en`.
    locale: Literal["ar", "en"] = "ar"


class PaymentOptionOut(ApiSchema):
    """One way to pay a booking. `amount` is what that way charges now: the
    deposit by card, the full price in instalments."""

    method: Literal["card", "tabby", "tamara"]
    amount: Decimal
    currency: str
    available: bool


class PaymentOut(ApiSchema):
    id: UUID
    booking_id: UUID | None
    amount: Decimal
    currency: str
    status: PaymentStatus
    gateway: str
    gateway_payment_id: str | None
    webhook_verified: bool
    refunded_amount: Decimal
    failure_code: str | None
    captured_at: datetime | None
    created_at: datetime


class PaymentFormConfigOut(ApiSchema):
    """The options the browser passes to Moyasar's Payment Form, `Moyasar.init`.

    Every value is the server's: the form pays exactly this invoice, for
    exactly this amount, and Moyasar refuses it otherwise.
    """

    publishable_api_key: str
    invoice_id: str
    #: Integer minor units (halalas for SAR), as the form takes them.
    amount: int
    currency: str
    description: str
    #: Where Moyasar sends the payer afterwards, with `id`, `status` and
    #: `message` added. None of those are trusted: the page calls `/sync`.
    callback_url: str
    #: Set when Apple Pay is offered: the merchant name on Apple's payment sheet.
    apple_pay_label: str | None = None


class PaymentIntentOut(ApiSchema):
    payment: PaymentOut
    #: Options for the embedded Payment Form, the way to pay when set. Null
    #: when no publishable key is configured.
    checkout: PaymentFormConfigOut | None = None
    #: Moyasar's hosted page for the same invoice: the fallback when there is
    #: no `checkout`. Null when the gateway returned no hosted page.
    redirect_url: str | None


class RefundPaymentRequest(ApiSchema):
    #: Omit to refund everything still refundable.
    amount: Decimal | None = Field(default=None, gt=0)
    reason: str | None = Field(default=None, max_length=500)


class MoyasarWebhookPayload(ApiSchema):
    """Untrusted until the signature is verified (docs/07 section 8).

    Loosely typed on purpose: rejecting a real webhook because the gateway
    added a field would make Moyasar retry a payment we have already taken.
    Validation happens against the signature and our own records, not the shape.
    """

    id: str | None = None
    type: str | None = None
    event: str | None = None
    secret_token: str | None = None
    data: dict[str, Any] | None = None


class WebhookAckOut(ApiSchema):
    """What the gateway gets back.

    Always 200 with a status word once the signature verifies: a non-2xx makes
    Moyasar retry, and retrying is pointless for an event we have already
    processed or will never understand.
    """

    status: str
