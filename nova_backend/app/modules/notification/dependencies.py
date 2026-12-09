"""notification · DELIVERY layer — DI providers."""

from typing import Annotated
from uuid import UUID

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import get_db_session, get_tenant_context
from app.integrations.whatsapp.client import WhatsAppClient, build_whatsapp_client
from app.modules.identity.dependencies import (
    build_customer_service,
    get_customer_service,
)
from app.modules.identity.service import CustomerService
from app.modules.notification.repository import (
    NotificationRepository,
    UnscopedNotificationRepository,
)
from app.modules.notification.service import NotificationService, NotificationSweeper


def get_whatsapp_client() -> WhatsAppClient:
    settings = get_settings()
    return build_whatsapp_client(
        api_key=settings.telnyx_api_key,
        from_number=settings.telnyx_whatsapp_number,
        messaging_profile_id=settings.telnyx_messaging_profile_id,
    )


def build_notification_service(
    session: AsyncSession,
    tenant_id: UUID,
    *,
    whatsapp: WhatsAppClient | None = None,
    customers: CustomerService | None = None,
) -> NotificationService:
    """Assembles the service outside the request DI graph.

    The outbox dispatcher is the main caller — it reacts to events in a worker
    process with no HTTP request and no authenticated tenant context.
    """
    settings = get_settings()
    return NotificationService(
        repository=NotificationRepository(session, tenant_id),
        whatsapp=whatsapp or get_whatsapp_client(),
        customers=customers or build_customer_service(session, tenant_id),
        tenant_id=tenant_id,
        default_timezone=settings.default_timezone,
        quiet_hours_start=settings.quiet_hours_start,
        quiet_hours_end=settings.quiet_hours_end,
    )


def get_notification_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_context)],
    whatsapp: Annotated[WhatsAppClient, Depends(get_whatsapp_client)],
    customers: Annotated[CustomerService, Depends(get_customer_service)],
) -> NotificationService:
    return build_notification_service(session, tenant_id, whatsapp=whatsapp, customers=customers)


def build_notification_sweeper(session: AsyncSession) -> NotificationSweeper:
    """Cross-tenant, for the worker. Call `bypass_tenant_scope` on the session first."""
    return NotificationSweeper(UnscopedNotificationRepository(session))
