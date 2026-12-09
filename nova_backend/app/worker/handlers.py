"""What happens when a domain event is delivered.

This is the seam that keeps the modules decoupled. Booking never imports
notification; it publishes `BookingConfirmed` and the subscription below turns
that into a WhatsApp message. Adding a reaction means adding a handler here,
not adding an import to the module that raised the event.

Every handler must be IDEMPOTENT. The outbox delivers at-least-once — a
dispatcher that dies between sending and marking an event published will
redeliver it — so each handler either uses a stable dedupe key or checks
current state before acting.
"""

import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.values import Money
from app.modules.identity.dependencies import build_customer_service
from app.modules.notification.dependencies import build_notification_service
from app.modules.notification.domain import MessageTemplate

logger = logging.getLogger(__name__)

#: event name -> handlers. A list, so several contexts can react to one event
#: without knowing about each other.
EventHandler = Callable[[AsyncSession, UUID, dict[str, Any]], Awaitable[None]]
_HANDLERS: dict[str, list[EventHandler]] = {}


def subscribe(event_name: str) -> Callable[[EventHandler], EventHandler]:
    def register(handler: EventHandler) -> EventHandler:
        _HANDLERS.setdefault(event_name, []).append(handler)
        return handler

    return register


def handlers_for(event_name: str) -> list[EventHandler]:
    return _HANDLERS.get(event_name, [])


def _format_time(value: str | None) -> str:
    """Event payloads carry ISO strings; templates want something readable."""
    if not value:
        return ""
    try:
        return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return value


async def _notify(
    session: AsyncSession,
    tenant_id: UUID,
    *,
    customer_id: str,
    template: MessageTemplate,
    context: dict[str, str],
    dedupe_key: str,
) -> None:
    """Shared path for every notification-raising handler.

    `dedupe_key` is derived from the event and the template, so a redelivered
    event maps to the same notification row rather than a second message.
    """
    notifications = build_notification_service(session, tenant_id)
    customers = build_customer_service(session, tenant_id)

    customer = await customers.get(UUID(customer_id))
    await notifications.enqueue(
        customer_id=customer.id,
        template=template,
        context={"customer_name": customer.full_name, **context},
        dedupe_key=dedupe_key,
    )


@subscribe("BookingConfirmed")
async def on_booking_confirmed(
    session: AsyncSession, tenant_id: UUID, payload: dict[str, Any]
) -> None:
    # A multi-service visit is confirmed in one message, for its first leg
    # (ADR-0023): one payment confirms every leg at once.
    if payload.get("visit_position"):
        return
    await _notify(
        session,
        tenant_id,
        customer_id=payload["customer_id"],
        template=MessageTemplate.BOOKING_CONFIRMED,
        context={
            "service_name": payload.get("service_name", "your appointment"),
            "starts_at": _format_time(payload.get("starts_at")),
        },
        dedupe_key=f"booking_confirmed:{payload['booking_id']}",
    )


@subscribe("BookingDetailsRequested")
async def on_booking_details_requested(
    session: AsyncSession, tenant_id: UUID, payload: dict[str, Any]
) -> None:
    """Sends a caller the booking Sara made: when, where, the ticket link, and
    that the business will confirm it (ADR-0017).

    The caller cannot see a QR code on the phone, and the confirmation message
    waits for staff, so without this they heard "booked" and then nothing.
    The time is the branch's own clock, not UTC. Idempotent by its dedupe key.
    """
    from zoneinfo import ZoneInfo

    from app.core.config import get_settings
    from app.modules.booking.dependencies import build_booking_service
    from app.modules.catalog.dependencies import build_catalog_service
    from app.modules.queue.dependencies import build_queue_service

    catalog = build_catalog_service(session, tenant_id)
    customers = build_customer_service(session, tenant_id)
    bookings = build_booking_service(session, tenant_id, catalog=catalog, customers=customers)
    queue = build_queue_service(
        session, tenant_id, catalog=catalog, customers=customers, bookings=bookings
    )

    booking = await bookings.get(UUID(payload["booking_id"]))
    customer = await customers.get(UUID(payload["customer_id"]))
    arabic = customer.preferred_language.startswith("ar")
    business = await catalog.get_business(booking.business_id)
    service = await catalog.get_service(booking.service_id)
    location = await catalog.get_location(booking.location_id)
    ticket_url = (
        await queue.ticket_page_for_booking(booking.id)
        or f"{get_settings().public_app_url.rstrip('/')}/bookings"
    )
    starts_at = booking.slot.starts_at.astimezone(ZoneInfo(location.timezone))

    await _notify(
        session,
        tenant_id,
        customer_id=payload["customer_id"],
        template=MessageTemplate.BOOKING_RECEIVED,
        context={
            "business_name": business.name_ar if arabic else business.name_en,
            "service_name": service.name_ar if arabic else service.name_en,
            "starts_at": starts_at.strftime("%Y-%m-%d %H:%M"),
            "ticket_url": ticket_url,
        },
        dedupe_key=f"booking_received:{booking.id}",
    )


@subscribe("BookingCancelled")
async def on_booking_cancelled(
    session: AsyncSession, tenant_id: UUID, payload: dict[str, Any]
) -> None:
    await _notify(
        session,
        tenant_id,
        customer_id=payload["customer_id"],
        template=MessageTemplate.BOOKING_CANCELLED,
        context={"starts_at": _format_time(payload.get("starts_at"))},
        dedupe_key=f"booking_cancelled:{payload['booking_id']}",
    )


@subscribe("BookingRescheduled")
async def on_booking_rescheduled(
    session: AsyncSession, tenant_id: UUID, payload: dict[str, Any]
) -> None:
    await _notify(
        session,
        tenant_id,
        customer_id=payload["customer_id"],
        template=MessageTemplate.BOOKING_RESCHEDULED,
        context={
            "previous_starts_at": _format_time(payload.get("previous_starts_at")),
            "starts_at": _format_time(payload.get("starts_at")),
        },
        # Keyed on the new time as well as the id: rescheduling twice is two
        # events the customer genuinely needs to hear about.
        dedupe_key=f"booking_rescheduled:{payload['booking_id']}:{payload.get('starts_at')}",
    )


@subscribe("CustomerCalled")
async def on_customer_called(
    session: AsyncSession, tenant_id: UUID, payload: dict[str, Any]
) -> None:
    """The one queue event a customer genuinely wants pushed to their phone."""
    await _notify(
        session,
        tenant_id,
        customer_id=payload["customer_id"],
        template=MessageTemplate.QUEUE_CALLED,
        context={},
        dedupe_key=f"queue_called:{payload['entry_id']}",
    )


@subscribe("QueueEntryJoined")
async def on_queue_joined(session: AsyncSession, tenant_id: UUID, payload: dict[str, Any]) -> None:
    await _notify(
        session,
        tenant_id,
        customer_id=payload["customer_id"],
        template=MessageTemplate.QUEUE_JOINED,
        # Events written before `place_in_line` existed have none.
        context={"position": str(payload.get("place_in_line", ""))},
        dedupe_key=f"queue_joined:{payload['entry_id']}",
    )


@subscribe("BookingCompleted")
async def on_booking_completed(
    session: AsyncSession, tenant_id: UUID, payload: dict[str, Any]
) -> None:
    """Accrues commission (docs/11 section 7 step 1).

    Commission accrues on COMPLETED and nowhere else — docs/11 section 3 rule
    5. Subscribing here rather than calling billing from `BookingService` is
    what keeps booking ignorant of money: booking states a fact, billing prices
    it.

    Idempotent through `BillingService.accrue_for_booking`, which returns None
    when a line for this booking already exists. The outbox delivers
    at-least-once, and billing a salon twice for one appointment is the worst
    bug this system could have.
    """
    from app.modules.billing.dependencies import build_billing_service
    from app.modules.booking.dependencies import build_booking_service

    bookings = build_booking_service(session, tenant_id)
    billing = build_billing_service(session, tenant_id)

    booking = await bookings.get(UUID(payload["booking_id"]))
    await billing.accrue_for_booking(
        booking_id=booking.id,
        business_id=booking.business_id,
        customer_id=booking.customer_id,
        source=str(booking.source),
        price=booking.price,
        discount=Money(amount=booking.discount, currency=booking.price.currency),
    )


@subscribe("PaymentRefunded")
async def on_payment_refunded(
    session: AsyncSession, tenant_id: UUID, payload: dict[str, Any]
) -> None:
    """Reverses commission (docs/11 section 3 rule 6).

    Writes an offsetting line rather than editing the original, and hands the
    customer's "new" claim back so a refunded introduction can still be billed
    if they book again. Idempotent: a redelivered refund finds the original
    already reversed and does nothing.
    """
    booking_id = payload.get("booking_id")
    if not booking_id:
        # A refund against a payment with no booking — nothing was ever
        # accrued for it.
        return

    from app.modules.billing.dependencies import build_billing_service

    billing = build_billing_service(session, tenant_id)
    await billing.reverse_for_booking(booking_id=UUID(booking_id))


@subscribe("PaymentCaptured")
async def on_payment_captured(
    session: AsyncSession, tenant_id: UUID, payload: dict[str, Any]
) -> None:
    """Receipt. Skipped when the payment was not tied to a booking, since we
    have no customer to send it to."""
    booking_id = payload.get("booking_id")
    if not booking_id:
        return

    from app.modules.booking.dependencies import build_booking_service

    bookings = build_booking_service(session, tenant_id)
    booking = await bookings.get(UUID(booking_id))

    await _notify(
        session,
        tenant_id,
        customer_id=str(booking.customer_id),
        template=MessageTemplate.PAYMENT_RECEIPT,
        context={
            "amount": str(payload.get("amount", "")),
            "currency": str(payload.get("currency", "SAR")),
        },
        dedupe_key=f"payment_receipt:{payload['payment_id']}",
    )


# --- the salon's books (docs/16) --------------------------------------------------
#
# Each handler records one fact in the business's ledger. All are idempotent
# through the journal's unique source key, and all do nothing for a business
# whose books are not set up.


def _uuid(value: Any) -> UUID | None:
    return UUID(str(value)) if value else None


def _moment(value: Any) -> datetime | None:
    return datetime.fromisoformat(value) if isinstance(value, str) and value else None


@subscribe("PaymentCaptured")
async def book_online_payment(
    session: AsyncSession, tenant_id: UUID, payload: dict[str, Any]
) -> None:
    """An online deposit: held by Nuvyra (1140), owed as service (2300), with its VAT."""
    from app.modules.accounting.dependencies import build_automatic_posting_service

    await build_automatic_posting_service(session, tenant_id).record_online_payment(
        UUID(payload["payment_id"])
    )


@subscribe("PaymentRefunded")
async def book_online_refund(
    session: AsyncSession, tenant_id: UUID, payload: dict[str, Any]
) -> None:
    """A refund through the gateway, deduplicated by the refund's own id."""
    from app.modules.accounting.dependencies import build_automatic_posting_service

    await build_automatic_posting_service(session, tenant_id).record_online_refund(
        payment_id=UUID(payload["payment_id"]),
        refund_id=_uuid(payload.get("refund_id")),
        amount=str(payload["amount"]),
        refunded_at=_moment(payload.get("refunded_at")),
    )


@subscribe("PayoutSettled")
async def book_nuvyra_payout(
    session: AsyncSession, tenant_id: UUID, payload: dict[str, Any]
) -> None:
    """A day's payout into the bank, with the fee and commission it netted."""
    from app.modules.accounting.dependencies import build_automatic_posting_service

    await build_automatic_posting_service(session, tenant_id).record_payout(
        UUID(payload["payout_id"])
    )


@subscribe("InvoiceIssued")
async def book_nuvyra_invoice(
    session: AsyncSession, tenant_id: UUID, payload: dict[str, Any]
) -> None:
    """Nuvyra's monthly invoice: the salon's expense and its input VAT."""
    from app.modules.accounting.dependencies import build_automatic_posting_service

    await build_automatic_posting_service(session, tenant_id).record_nuvyra_invoice(
        UUID(payload["invoice_id"])
    )


@subscribe("InvoicePaid")
async def book_nuvyra_invoice_paid(
    session: AsyncSession, tenant_id: UUID, payload: dict[str, Any]
) -> None:
    from app.modules.accounting.dependencies import build_automatic_posting_service

    await build_automatic_posting_service(session, tenant_id).record_nuvyra_invoice_paid(
        UUID(payload["invoice_id"])
    )


@subscribe("SubscriptionCheckoutPaid")
async def book_subscription_paid(
    session: AsyncSession, tenant_id: UUID, payload: dict[str, Any]
) -> None:
    """A plan paid on Moyasar; an annual one is spread over the months it covers."""
    from datetime import date

    from app.modules.accounting.dependencies import build_automatic_posting_service

    paid_at = _moment(payload.get("paid_at")) or datetime.now(UTC)
    await build_automatic_posting_service(session, tenant_id).record_subscription_paid(
        checkout_id=UUID(payload["checkout_id"]),
        business_id=UUID(payload["business_id"]),
        net=str(payload["net_amount"]),
        vat=str(payload["vat_amount"]),
        covers_from=date.fromisoformat(payload["covers_from"]),
        covers_until=date.fromisoformat(payload["covers_until"]),
        paid_at=paid_at,
    )


__all__ = ["EventHandler", "handlers_for", "subscribe"]


@subscribe("InvoiceOverdue")
@subscribe("InvoicePaid")
@subscribe("SubscriptionTrialStarted")
@subscribe("SubscriptionActivated")
@subscribe("SubscriptionLocked")
async def on_invoice_standing_changed(
    session: AsyncSession, tenant_id: UUID, payload: dict[str, Any]
) -> None:
    """Hides or restores the marketplace listing (docs/11 section 8).

    Billing decides at day 21 of dunning that the listing goes, and payment
    brings it back; catalog owns what the marketplace shows. Until this handler
    existed billing recorded the decision and nothing acted on it, so an unpaid
    salon stayed listed.

    Mirrors the subscription's current state rather than the event's own
    fields. That makes it idempotent, and indifferent to order: an overdue
    event redelivered after the invoice was paid reads the paid state and
    leaves the listing up.
    """
    from app.modules.billing.dependencies import build_billing_service
    from app.modules.catalog.dependencies import build_catalog_service

    business_id = UUID(payload["business_id"])
    billing = build_billing_service(session, tenant_id)
    subscription = await billing.subscription_or_default(business_id)
    # Hidden at day 21 of dunning, and while the business is locked (a trial
    # that ended unpaid): the marketplace never advertises what cannot be booked.
    hidden = subscription.marketplace_listing_hidden or subscription.locked_on(
        datetime.now(UTC).date()
    )
    await build_catalog_service(session, tenant_id).set_billing_visibility(
        business_id, hidden=hidden
    )


# --- account emails (identity) ------------------------------------------------
#
# Tenantless events: an account belongs to no tenant, so `tenant_id` is None.
# Redelivery sends a second email, which is harmless: a second reset link is as
# valid as the first until one of them is used.


@subscribe("PasswordResetRequested")
async def send_password_reset_email(
    session: AsyncSession, tenant_id: UUID | None, payload: dict[str, Any]
) -> None:
    """Mints the reset link here, not in the request, so it never sits in the outbox."""
    from app.integrations.base import IntegrationNotConfiguredError
    from app.modules.identity.dependencies import build_auth_service

    try:
        await build_auth_service(session).send_password_reset_email(
            UUID(payload["user_id"]), locale=str(payload.get("locale") or "en")
        )
    except IntegrationNotConfiguredError:
        # Retrying cannot configure Mailtrap; drop it rather than loop forever.
        logger.warning("password_reset_email_not_configured")


@subscribe("PasswordChanged")
async def send_password_changed_email(
    session: AsyncSession, tenant_id: UUID | None, payload: dict[str, Any]
) -> None:
    from app.integrations.base import IntegrationNotConfiguredError
    from app.modules.identity.dependencies import build_auth_service

    try:
        await build_auth_service(session).send_password_changed_email(
            UUID(payload["user_id"]), locale=str(payload.get("locale") or "en")
        )
    except IntegrationNotConfiguredError:
        logger.warning("password_changed_email_not_configured")
