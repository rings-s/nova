"""Domain events for the identity module.

Emitted through `app.core.events.publish_event`, which writes them to the
transactional outbox in the same transaction as the change they describe.
"""

from dataclasses import dataclass
from uuid import UUID

from app.core.events import DomainEvent


@dataclass(frozen=True)
class TenantCreated(DomainEvent):
    tenant_id: UUID


@dataclass(frozen=True)
class CustomerRegistered(DomainEvent):
    tenant_id: UUID
    customer_id: UUID
    phone: str


@dataclass(frozen=True)
class PasswordResetRequested(DomainEvent):
    """Someone asked for a reset link for an existing, active account.

    Carries no token: the worker mints it at send time, so no credential is
    ever written to the outbox. No tenant: an account belongs to none.
    """

    user_id: UUID
    locale: str


@dataclass(frozen=True)
class PasswordChanged(DomainEvent):
    """An account's password was reset. The owner is told by email, so a reset
    they did not ask for does not go unnoticed."""

    user_id: UUID
    locale: str
