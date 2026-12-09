"""accounting · DOMAIN layer — events this module publishes.

Names are unique across modules (the event name is the class name), which is
why a salon's tax invoice will be `SalesInvoiceIssued`, never billing's
`InvoiceIssued`.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from app.core.events import DomainEvent


@dataclass(frozen=True)
class BooksSetUp(DomainEvent):
    tenant_id: UUID
    business_id: UUID
    books_start_date: date


@dataclass(frozen=True)
class BooksClosed(DomainEvent):
    tenant_id: UUID
    business_id: UUID
    lock_date: date


@dataclass(frozen=True)
class BooksReopened(DomainEvent):
    tenant_id: UUID
    business_id: UUID
    lock_date: date | None
    reason: str


@dataclass(frozen=True)
class SalesInvoiceIssued(DomainEvent):
    """A tax invoice, receipt or credit note was issued at the counter."""

    tenant_id: UUID
    business_id: UUID
    document_id: UUID
    doc_type: str
    number: str
    total: Decimal
    booking_id: UUID | None


@dataclass(frozen=True)
class CashDrawerClosed(DomainEvent):
    tenant_id: UUID
    business_id: UUID
    session_id: UUID
    location_id: UUID
    difference: Decimal
