"""Telnyx: the one provider behind Sara's phone calls and every WhatsApp message.

Infrastructure only. Two things every Telnyx adapter shares live here:

- **The client.** The official SDK (`telnyx`), with `max_retries=0`: the
  adapters decide what may be retried. A dial retried after a timeout can ring
  a customer twice, and a WhatsApp message sent twice is two paid messages.
  One client per process and credentials, because each holds a connection pool.
- **Webhook verification.** Telnyx signs every webhook with Ed25519 over
  `"{telnyx-timestamp}|{raw body}"` and the account's public key (Mission
  Control → Keys & Credentials → Public Key, `TELNYX_PUBLIC_KEY`). The SDK's
  `webhooks.unwrap` checks it and refuses a timestamp more than five minutes
  off, which bounds replay. A webhook is refused when the key is not
  configured: an unverifiable call event is never acted on.

Credentials come from `Settings` (`TELNYX_API_KEY`, `TELNYX_PUBLIC_KEY`), never
from the SDK's own reading of the environment, so tests and `.env` agree.
"""

import json
import logging
from collections.abc import Mapping
from functools import lru_cache
from typing import Any

import httpx

from app.core.exceptions import DomainError
from app.integrations.base import IntegrationNotConfiguredError

logger = logging.getLogger(__name__)

#: How long one API request may take. Call Control commands answer quickly;
#: a caller waits through every second of this.
DEFAULT_TIMEOUT_SECONDS = 10.0


class TelnyxWebhookSignatureError(DomainError):
    """A webhook that does not carry Telnyx's valid signature.

    Anyone can POST to a webhook URL. The signature is what separates Telnyx
    from someone who learnt the URL, so nothing in such a request is read.
    """

    status_code = 422
    code = "invalid_webhook_signature"

    def __init__(self) -> None:
        super().__init__("The webhook's Telnyx signature is missing or invalid.")


def build_client(
    *,
    api_key: str | None,
    public_key: str | None = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    transport: httpx.AsyncBaseTransport | None = None,
) -> Any:
    """A fresh `AsyncTelnyx`. `transport` is for tests (`httpx.MockTransport`).

    Typed `Any` so mypy does not walk the SDK's thousands of generated types
    in every module that imports this one.
    """
    from telnyx import AsyncTelnyx

    http_client = (
        httpx.AsyncClient(transport=transport, timeout=timeout_seconds)
        if transport is not None
        else None
    )
    return AsyncTelnyx(
        # An empty string, not None: None makes the SDK fall back to the
        # process environment, and configuration here comes from `Settings`.
        api_key=api_key or "",
        public_key=public_key or "",
        timeout=timeout_seconds,
        max_retries=0,
        http_client=http_client,
    )


@lru_cache(maxsize=4)
def shared_client(api_key: str, public_key: str | None) -> Any:
    """One client per process and credentials, reused by every request."""
    return build_client(api_key=api_key, public_key=public_key)


def error_summary(exc: Exception) -> str:
    """Telnyx's error codes and titles from a refused request, for the log.

    Only those: an error's `detail` can quote the request, and with it a
    customer's phone number.
    """
    body = getattr(exc, "body", None)
    errors = body.get("errors") if isinstance(body, dict) else None
    if not isinstance(errors, list):
        return ""
    parts = [
        f"{error.get('code', '?')}: {error.get('title', '')}".strip()
        for error in errors
        if isinstance(error, dict)
    ]
    return "; ".join(parts)[:300]


@lru_cache(maxsize=4)
def _verifier(public_key: str) -> Any:
    """A client used only for `webhooks.unwrap`, which makes no request."""
    return build_client(api_key=None, public_key=public_key)


def verify_webhook(raw: bytes, headers: Mapping[str, str], *, public_key: str | None) -> dict:
    """The webhook's JSON body, once its Telnyx signature checks out.

    Raises `IntegrationNotConfiguredError` without a public key, and
    `TelnyxWebhookSignatureError` for a missing, stale or wrong signature or
    a body that is not a JSON object.
    """
    if not public_key:
        raise IntegrationNotConfiguredError("Telnyx webhooks (TELNYX_PUBLIC_KEY)")
    try:
        payload = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise TelnyxWebhookSignatureError() from None
    try:
        # Checks the signature and timestamp; its parsed model is not used.
        _verifier(public_key).webhooks.unwrap(payload, headers=dict(headers))
    except Exception as exc:
        logger.warning("telnyx_webhook_refused", extra={"reason": str(exc)[:200]})
        raise TelnyxWebhookSignatureError() from None
    try:
        body = json.loads(payload)
    except ValueError:
        raise TelnyxWebhookSignatureError() from None
    if not isinstance(body, dict):
        raise TelnyxWebhookSignatureError()
    return body


__all__ = [
    "TelnyxWebhookSignatureError",
    "build_client",
    "shared_client",
    "verify_webhook",
]
