"""Mailtrap email adapter.

Infrastructure only: HTTP, auth and Mailtrap's message envelope. What to send
and when (a password reset link, a "your password changed" notice) belongs to
the module that asks.

Written against Mailtrap's API reference (docs.mailtrap.io, "Send transactional
email" and "Send email (Sandbox)"):

- **Two endpoints, one body.** Sending: `POST https://send.api.mailtrap.io/api/send`.
  Sandbox: `POST https://sandbox.api.mailtrap.io/api/send/{inbox_id}`, which
  delivers into a Mailtrap test inbox and never to the recipient. Setting
  `MAILTRAP_SANDBOX_INBOX_ID` switches to the sandbox, which is what a laptop
  or staging deployment wants.
- **Auth** is `Authorization: Bearer <api token>`. Mailtrap asks for an
  ordinary client User-Agent, since bare requests may be blocked at its edge.
- **Body**: `{from: {email, name}, to: [{email}], subject, text, html, category}`.
  Success is 200 `{success: true, message_ids: [...]}`; an error is
  `{success: false, errors: [...]}` with 400, 401, 403, 429 or 500.
"""

import logging
from typing import Any, Protocol

import httpx

from app.core.exceptions import DomainError
from app.integrations.base import IntegrationNotConfiguredError

logger = logging.getLogger(__name__)

SEND_URL = "https://send.api.mailtrap.io/api/send"
SANDBOX_URL = "https://sandbox.api.mailtrap.io/api/send/{inbox_id}"


class EmailDeliveryError(DomainError):
    """Mailtrap refused the message or could not be reached.

    A 502, retryable: nothing in Nuvyra broke. Mailtrap's own message is logged,
    not returned, since it can name account settings.
    """

    status_code = 502
    code = "email_delivery_failed"
    retryable = True

    def __init__(self, message: str = "The email could not be sent.") -> None:
        super().__init__(message)


class EmailClient(Protocol):
    """What Nuvyra needs from an email provider: one message to one address."""

    async def send(self, *, to: str, subject: str, text: str, html: str, category: str) -> str:
        """Sends the message. Returns the provider's message id."""
        ...


class NotConfiguredEmailClient:
    """Raises rather than pretending: an email recorded as sent that never left
    is worse than a visible failure."""

    async def send(self, *, to: str, subject: str, text: str, html: str, category: str) -> str:
        raise IntegrationNotConfiguredError("Email")


class MailtrapClient:
    def __init__(
        self,
        *,
        api_token: str,
        from_address: str,
        from_name: str,
        sandbox_inbox_id: str | None = None,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_token = api_token
        self.from_address = from_address
        self.from_name = from_name
        self.url = SANDBOX_URL.format(inbox_id=sandbox_inbox_id) if sandbox_inbox_id else SEND_URL
        self.timeout_seconds = timeout_seconds
        self._transport = transport

    async def send(self, *, to: str, subject: str, text: str, html: str, category: str) -> str:
        body: dict[str, Any] = {
            "from": {"email": self.from_address, "name": self.from_name},
            "to": [{"email": to}],
            "subject": subject,
            "text": text,
            "html": html,
            "category": category,
        }
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds, transport=self._transport
            ) as client:
                response = await client.post(
                    self.url,
                    headers={
                        "Authorization": f"Bearer {self.api_token}",
                        "User-Agent": "Nuvyra/1.0 (+transactional email)",
                    },
                    json=body,
                )
        except httpx.HTTPError as exc:
            logger.warning("mailtrap_unreachable", extra={"error": type(exc).__name__})
            raise EmailDeliveryError() from exc

        if response.status_code != 200:
            try:
                errors = response.json().get("errors")
            except ValueError:
                errors = response.text[:200]
            # The recipient is deliberately not logged: it is personal data.
            logger.error(
                "mailtrap_send_failed",
                extra={"status": response.status_code, "errors": errors, "category": category},
            )
            raise EmailDeliveryError()

        ids = response.json().get("message_ids") or []
        return str(ids[0]) if ids else ""


def build_email_client(
    *,
    api_token: str | None,
    from_address: str | None,
    from_name: str,
    sandbox_inbox_id: str | None,
) -> EmailClient:
    if not (api_token and from_address):
        return NotConfiguredEmailClient()
    return MailtrapClient(
        api_token=api_token,
        from_address=from_address,
        from_name=from_name,
        sandbox_inbox_id=sandbox_inbox_id or None,
    )
