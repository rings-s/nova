"""WhatsApp Business Platform adapter, through Telnyx (`POST /messages/whatsapp`).

Infrastructure only: the Telnyx SDK and WhatsApp's template envelope. The
`notification` module owns consent, quiet hours, and which template to send.

Two facts about WhatsApp that shape this file:

  1. Outside a 24-hour customer-initiated session window, only *pre-approved
     templates* may be sent. Free text is rejected by the platform, so
     `send_template_message` is the only send method here — there is
     deliberately no `send_text`.
  2. Delivery is asynchronous. The API returns a message id, and delivery and
     read receipts arrive later by webhook, which is why `NotificationRecord`
     has SENT and DELIVERED as separate states.

What Telnyx needs before the first message (Mission Control): a WhatsApp
Business Account linked to the sending number (`TELNYX_WHATSAPP_NUMBER`), and
every template this codebase names (`notification.domain.MessageTemplate`, plus
`phone_verification` and `call_verification_code`) approved by Meta, in Arabic
and English, with its body variables in the order of their sorted keys.
`TELNYX_MESSAGING_PROFILE_ID` is needed only when the number is not SMS-enabled.
"""

import logging
from typing import Any, Protocol

import httpx

from app.integrations import telnyx
from app.integrations.base import IntegrationNotConfiguredError

logger = logging.getLogger(__name__)


class WhatsAppSendError(RuntimeError):
    """Telnyx refused the message or could not be reached. Its own reason is logged.

    A plain `RuntimeError`, not a `DomainError`: every caller already treats a
    failed send as retryable (`NotificationService.deliver`) or tells the
    person (Sara's `code_unsent`), and none of them answers an HTTP request
    with it.
    """


class WhatsAppClient(Protocol):
    """Operations Nuvyra needs from the WhatsApp Business Platform."""

    async def send_template_message(
        self,
        *,
        to_phone: str,
        template_name: str,
        params: dict[str, str],
        language: str = "ar",
        idempotency_key: str | None = None,
    ) -> str:
        """Sends an approved template. Returns the provider message id.

        `idempotency_key`, when given, makes a repeated send of the same
        message (an outbox retry after a crash) a no-op at the provider.
        """
        ...


class NotConfiguredWhatsAppClient:
    """Placeholder used until Telnyx credentials are configured.

    Raises rather than silently succeeding: a notification recorded as SENT
    that never left the building is worse than a visible failure, because the
    salon believes the customer was told.
    """

    async def send_template_message(
        self,
        *,
        to_phone: str,
        template_name: str,
        params: dict[str, str],
        language: str = "ar",
        idempotency_key: str | None = None,
    ) -> str:
        raise IntegrationNotConfiguredError("WhatsApp (Telnyx)")


def template_message(*, template_name: str, params: dict[str, str], language: str) -> dict:
    """WhatsApp's template object, with the body variables in sorted-key order.

    Template variables are positional (`{{1}}`, `{{2}}`). Sorting by key gives
    a stable order rather than relying on dict insertion order surviving a
    round trip through JSONB.
    """
    template: dict[str, Any] = {"name": template_name, "language": {"code": language}}
    if params:
        template["components"] = [
            {
                "type": "body",
                "parameters": [{"type": "text", "text": params[key]} for key in sorted(params)],
            }
        ]
    return {"type": "template", "template": template}


class TelnyxWhatsAppClient:
    """Live adapter: Telnyx's WhatsApp API, through the official SDK."""

    def __init__(
        self,
        *,
        client: Any,
        from_number: str,
        messaging_profile_id: str | None = None,
    ) -> None:
        self.client = client
        self.from_number = from_number
        self.messaging_profile_id = messaging_profile_id

    async def send_template_message(
        self,
        *,
        to_phone: str,
        template_name: str,
        params: dict[str, str],
        language: str = "ar",
        idempotency_key: str | None = None,
    ) -> str:
        from telnyx import APIConnectionError, APIStatusError, omit

        try:
            response = await self.client.messages.whatsapp(
                from_=self.from_number,
                to=to_phone,
                type="WHATSAPP",
                whatsapp_message=template_message(
                    template_name=template_name, params=params, language=language
                ),
                messaging_profile_id=self.messaging_profile_id or omit,
                idempotency_key=idempotency_key or omit,
            )
        except APIStatusError as exc:
            # Telnyx's error codes (Meta's among them, e.g. 131026 "not a
            # WhatsApp user") and the template; never the recipient.
            logger.error(
                "whatsapp_send_refused",
                extra={
                    "status": exc.status_code,
                    "template": template_name,
                    "errors": telnyx.error_summary(exc),
                },
            )
            raise WhatsAppSendError(
                f"Telnyx refused the WhatsApp message ({exc.status_code})."
            ) from exc
        except (APIConnectionError, httpx.HTTPError) as exc:
            logger.warning("whatsapp_unreachable", extra={"error": repr(exc)})
            raise WhatsAppSendError("Telnyx could not be reached.") from exc

        message_id = getattr(getattr(response, "data", None), "id", None)
        if not message_id:
            raise WhatsAppSendError("Telnyx accepted the message but returned no id.")
        return str(message_id)


def build_whatsapp_client(
    *,
    api_key: str | None,
    from_number: str | None,
    messaging_profile_id: str | None = None,
) -> WhatsAppClient:
    """The live adapter when Telnyx and a sending number are configured."""
    if not (api_key and from_number):
        return NotConfiguredWhatsAppClient()
    return TelnyxWhatsAppClient(
        client=telnyx.shared_client(api_key, None),
        from_number=from_number,
        messaging_profile_id=messaging_profile_id,
    )


__all__ = [
    "NotConfiguredWhatsAppClient",
    "TelnyxWhatsAppClient",
    "WhatsAppClient",
    "WhatsAppSendError",
    "build_whatsapp_client",
    "template_message",
]
