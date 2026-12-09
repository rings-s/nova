"""Buy now, pay later: what Nuvyra needs from Tabby and Tamara (ADR-0022).

Both work the same way from a merchant's side, so `modules/payment` sees one
shape and never a vendor's JSON:

1. The server opens a checkout for an exact amount and gets a URL to send the
   customer to (`create_checkout`).
2. The customer is approved, or not, on the provider's page and comes back.
3. The merchant reads the provider's own record of the order (`fetch_order`):
   a redirect or a webhook is a notification, never proof.
4. An approved order is authorised (Tamara asks for that call; Tabby
   authorises by itself) and then **captured** by the merchant. Until it is
   captured no money is owed to Nuvyra.

Amounts here are `Decimal` in the currency's major unit (riyals), as both APIs
take them. Each adapter normalises its statuses to `BnplStatus`.
"""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Protocol

from app.core.exceptions import DomainError


class BnplStatus(StrEnum):
    #: Opened; the customer has not finished on the provider's page.
    PENDING = "pending"
    #: Approved by the provider; needs `authorise` before it can be captured.
    APPROVED = "approved"
    #: Authorised: the merchant may capture.
    AUTHORIZED = "authorized"
    #: Captured, in full: the money is the merchant's.
    CAPTURED = "captured"
    #: Rejected, expired or cancelled: nothing will be paid.
    FAILED = "failed"


class BnplRejectedError(DomainError):
    """The provider would not offer instalments for this order (amount out of
    its range, or the customer not eligible). Nothing was opened."""

    status_code = 422
    code = "bnpl_rejected"

    def __init__(self, provider: str, reason: str | None = None) -> None:
        super().__init__(
            f"{provider.title()} isn't available for this payment. Choose another way to pay."
        )
        self.provider = provider
        self.reason = reason


@dataclass(frozen=True)
class BnplBuyer:
    name: str
    #: E.164, as stored on the customer (+9665…).
    phone: str
    email: str | None
    #: When the customer record was created: both providers score on it.
    registered_since: datetime


@dataclass(frozen=True)
class BnplLine:
    reference_id: str
    title: str
    unit_amount: Decimal
    quantity: int = 1


@dataclass(frozen=True)
class BnplCheckoutRequest:
    #: Nuvyra's payment id: the order reference both providers echo back.
    reference_id: str
    amount: Decimal
    currency: str
    description: str
    buyer: BnplBuyer
    lines: list[BnplLine]
    #: The branch: a salon service has no shipping address, so this stands in.
    city: str
    address: str
    success_url: str
    cancel_url: str
    failure_url: str
    #: `ar` or `en`.
    locale: str


@dataclass(frozen=True)
class BnplCheckout:
    #: The provider's checkout or session id.
    checkout_id: str
    #: The provider's order or payment id: what is fetched, captured, refunded.
    order_id: str
    redirect_url: str


@dataclass(frozen=True)
class BnplOrder:
    order_id: str
    status: BnplStatus
    amount: Decimal
    currency: str
    #: The `reference_id` the checkout was opened with.
    reference_id: str | None
    raw_status: str = ""
    raw: dict[str, Any] = field(default_factory=dict, repr=False)


class BnplGateway(Protocol):
    #: `tabby` or `tamara`: stored as `payments.gateway`.
    name: str
    min_amount: Decimal
    max_amount: Decimal

    async def create_checkout(self, request: BnplCheckoutRequest) -> BnplCheckout: ...

    async def fetch_order(self, order_id: str) -> BnplOrder: ...

    async def authorise(self, order_id: str) -> None: ...

    async def capture(
        self, order_id: str, *, amount: Decimal, currency: str, reference_id: str
    ) -> None: ...

    async def refund(
        self,
        order_id: str,
        *,
        amount: Decimal,
        currency: str,
        reference_id: str,
        reason: str | None,
    ) -> str | None:
        """Returns the provider's refund id, when it gives one."""
        ...

    def verify_webhook(
        self, *, headers: dict[str, str], query: dict[str, str], body: dict[str, Any]
    ) -> bool: ...

    def webhook_order_id(self, body: dict[str, Any]) -> str | None: ...

    def webhook_event_id(self, body: dict[str, Any]) -> str:
        """A stable id for one delivery's meaning, for de-duplication."""
        ...


def money_str(amount: Decimal) -> str:
    """Two decimals, as both APIs take riyals."""
    return f"{amount.quantize(Decimal('0.01')):.2f}"


class NotConfiguredBnplGateway:
    """A provider this deployment has no keys for: every call says so (503)."""

    min_amount = Decimal("0")
    max_amount = Decimal("0")

    def __init__(self, name: str) -> None:
        self.name = name

    def _refuse(self) -> Any:
        from app.integrations.base import IntegrationNotConfiguredError

        raise IntegrationNotConfiguredError(self.name.title())

    async def create_checkout(self, request: BnplCheckoutRequest) -> BnplCheckout:
        return self._refuse()

    async def fetch_order(self, order_id: str) -> BnplOrder:
        return self._refuse()

    async def authorise(self, order_id: str) -> None:
        self._refuse()

    async def capture(
        self, order_id: str, *, amount: Decimal, currency: str, reference_id: str
    ) -> None:
        self._refuse()

    async def refund(
        self,
        order_id: str,
        *,
        amount: Decimal,
        currency: str,
        reference_id: str,
        reason: str | None,
    ) -> str | None:
        return self._refuse()

    def verify_webhook(
        self, *, headers: dict[str, str], query: dict[str, str], body: dict[str, Any]
    ) -> bool:
        return False

    def webhook_order_id(self, body: dict[str, Any]) -> str | None:
        return None

    def webhook_event_id(self, body: dict[str, Any]) -> str:
        return ""


def is_configured(gateway: BnplGateway) -> bool:
    return not isinstance(gateway, NotConfiguredBnplGateway)


def build_bnpl_gateways(settings: Any) -> dict[str, BnplGateway]:
    """Tabby and Tamara, each live when its keys are set (`TABBY_*`, `TAMARA_*`)."""
    from app.integrations.payments.tabby import TabbyGateway
    from app.integrations.payments.tamara import TamaraGateway

    gateways: dict[str, BnplGateway] = {}
    if settings.tabby_secret_key and settings.tabby_merchant_code:
        gateways["tabby"] = TabbyGateway(
            secret_key=settings.tabby_secret_key,
            merchant_code=settings.tabby_merchant_code,
            webhook_header=settings.tabby_webhook_header,
            webhook_secret=settings.tabby_webhook_secret,
            base_url=settings.tabby_base_url,
            min_amount=settings.tabby_min_amount,
            max_amount=settings.tabby_max_amount,
        )
    else:
        gateways["tabby"] = NotConfiguredBnplGateway("tabby")
    if settings.tamara_api_token:
        gateways["tamara"] = TamaraGateway(
            api_token=settings.tamara_api_token,
            notification_token=settings.tamara_notification_token,
            base_url=settings.tamara_base_url,
            min_amount=settings.tamara_min_amount,
            max_amount=settings.tamara_max_amount,
        )
    else:
        gateways["tamara"] = NotConfiguredBnplGateway("tamara")
    return gateways
