"""Transactional email (password reset, security notices), sent through Mailtrap."""

from app.integrations.email.client import (
    EmailClient,
    EmailDeliveryError,
    MailtrapClient,
    NotConfiguredEmailClient,
    build_email_client,
)

__all__ = [
    "EmailClient",
    "EmailDeliveryError",
    "MailtrapClient",
    "NotConfiguredEmailClient",
    "build_email_client",
]
