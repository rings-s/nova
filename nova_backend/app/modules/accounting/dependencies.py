"""accounting · DELIVERY layer — DI providers."""

from typing import Annotated
from uuid import UUID

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_db_session, get_tenant_context
from app.integrations.storage import ImageStore
from app.modules.accounting.automatic_service import AutomaticPostingService
from app.modules.accounting.commission_service import CommissionService
from app.modules.accounting.expense_service import ExpenseService
from app.modules.accounting.report_service import ReportService
from app.modules.accounting.repository import (
    AccountingSettingsRepository,
    CashDrawerRepository,
    CommissionRepository,
    ExpenseRepository,
    JournalRepository,
    LedgerAccountRepository,
    PeriodCloseRepository,
    ReportRepository,
    SalesRepository,
    UnscopedBooksRepository,
    VatRepository,
)
from app.modules.accounting.sales_service import SalesService
from app.modules.accounting.service import AccountingService
from app.modules.accounting.vat_service import VatService
from app.modules.billing.dependencies import build_billing_service
from app.modules.booking.dependencies import build_booking_service
from app.modules.catalog.dependencies import build_catalog_service, get_image_store
from app.modules.payment.dependencies import build_payment_service


def build_accounting_service(session: AsyncSession, tenant_id: UUID) -> AccountingService:
    """Assembles the service outside the request DI graph: the worker's event
    handlers and crons post entries with no request in sight."""
    return AccountingService(
        session=session,
        tenant_id=tenant_id,
        settings=AccountingSettingsRepository(session, tenant_id),
        accounts=LedgerAccountRepository(session, tenant_id),
        journal=JournalRepository(session, tenant_id),
        periods=PeriodCloseRepository(session, tenant_id),
        reports=ReportRepository(session, tenant_id),
        catalog=build_catalog_service(session, tenant_id),
    )


def build_report_service(session: AsyncSession, tenant_id: UUID) -> ReportService:
    return ReportService(
        settings=AccountingSettingsRepository(session, tenant_id),
        accounts=LedgerAccountRepository(session, tenant_id),
        reports=ReportRepository(session, tenant_id),
    )


def get_accounting_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_context)],
) -> AccountingService:
    return build_accounting_service(session, tenant_id)


def get_report_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_context)],
) -> ReportService:
    return build_report_service(session, tenant_id)


def build_commission_service(session: AsyncSession, tenant_id: UUID) -> CommissionService:
    return CommissionService(
        tenant_id=tenant_id,
        books=build_accounting_service(session, tenant_id),
        commissions=CommissionRepository(session, tenant_id),
        catalog=build_catalog_service(session, tenant_id),
    )


def get_commission_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_context)],
) -> CommissionService:
    return build_commission_service(session, tenant_id)


def build_sales_service(session: AsyncSession, tenant_id: UUID) -> SalesService:
    bookings = build_booking_service(session, tenant_id)
    return SalesService(
        commissions=build_commission_service(session, tenant_id),
        session=session,
        tenant_id=tenant_id,
        books=build_accounting_service(session, tenant_id),
        sales=SalesRepository(session, tenant_id),
        drawers=CashDrawerRepository(session, tenant_id),
        bookings=bookings,
        payments=build_payment_service(session, tenant_id, bookings=bookings),
        catalog=build_catalog_service(session, tenant_id),
        billing=build_billing_service(session, tenant_id),
    )


def get_sales_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_context)],
) -> SalesService:
    return build_sales_service(session, tenant_id)


def build_automatic_posting_service(
    session: AsyncSession, tenant_id: UUID
) -> AutomaticPostingService:
    """For the worker: the books, and the services whose facts they record."""
    return AutomaticPostingService(
        books=build_accounting_service(session, tenant_id),
        bookings=build_booking_service(session, tenant_id),
        payments=build_payment_service(session, tenant_id),
        billing=build_billing_service(session, tenant_id),
        sales=build_sales_service(session, tenant_id),
    )


def build_expense_service(
    session: AsyncSession, tenant_id: UUID, *, images: ImageStore | None = None
) -> ExpenseService:
    return ExpenseService(
        tenant_id=tenant_id,
        books=build_accounting_service(session, tenant_id),
        expenses=ExpenseRepository(session, tenant_id),
        images=images or get_image_store(),
    )


def get_expense_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_context)],
    images: Annotated[ImageStore, Depends(get_image_store)],
) -> ExpenseService:
    return build_expense_service(session, tenant_id, images=images)


def build_vat_service(session: AsyncSession, tenant_id: UUID) -> VatService:
    return VatService(
        tenant_id=tenant_id,
        books=build_accounting_service(session, tenant_id),
        vat=VatRepository(session, tenant_id),
        reports=ReportRepository(session, tenant_id),
    )


def get_vat_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_context)],
) -> VatService:
    return build_vat_service(session, tenant_id)


def build_books_sweeper(session: AsyncSession) -> UnscopedBooksRepository:
    """Cross-tenant, for the worker. Call `bypass_tenant_scope` on the session first."""
    return UnscopedBooksRepository(session)
