"""accounting · PERSISTENCE layer — table shape.

Layer rule: sqlalchemy + `app.db` only. Must not import service or router.

Every table is tenant-owned under forced RLS (migration `d9e0f1a2b3c4`).
`journal_entries` and `journal_lines` are append-only: the app role holds no
UPDATE or DELETE on them, and a deferred constraint trigger refuses an entry
whose lines do not balance. Money is `NUMERIC(14, 2)`, wide enough for a chain's
year.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.mixins import TenantOwnedMixin, TimestampMixin, UUIDPKMixin
from app.db.types import EnumValue
from app.modules.accounting.commissions import CommissionBasis
from app.modules.accounting.domain import (
    AccountGroup,
    CashFlowActivity,
    SourceType,
    TaxCode,
    TaxRole,
    TipsPolicy,
    VatFilingFrequency,
)
from app.modules.accounting.expenses import ExpenseStatus, RecurrenceFrequency
from app.modules.accounting.invoicing import (
    DocumentType,
    DrawerMovementKind,
    DrawerStatus,
    PaymentKind,
    Tender,
)
from app.modules.accounting.vat import VatReturnStatus

_MONEY = Numeric(14, 2)


class AccountingSettingsRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """One business's books. Its existence means they are set up."""

    __tablename__ = "accounting_settings"
    __table_args__ = (
        UniqueConstraint("business_id", name="uq_accounting_settings_business"),
        CheckConstraint("fiscal_year_start_month BETWEEN 1 AND 12", name="fiscal_month_in_range"),
        CheckConstraint(
            "NOT vat_registered OR (vat_number IS NOT NULL AND vat_effective_from IS NOT NULL)",
            name="vat_registration_complete",
        ),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    books_start_date: Mapped[date] = mapped_column(Date, nullable=False)
    fiscal_year_start_month: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    #: Only when the registered name differs from `businesses.name_*`.
    legal_name_en: Mapped[str | None] = mapped_column(String(255), nullable=True)
    legal_name_ar: Mapped[str | None] = mapped_column(String(255), nullable=True)
    cr_number: Mapped[str | None] = mapped_column(String(32), nullable=True)

    vat_registered: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    vat_number: Mapped[str | None] = mapped_column(String(15), nullable=True)
    vat_effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    vat_filing_frequency: Mapped[VatFilingFrequency] = mapped_column(
        EnumValue(VatFilingFrequency, length=16),
        nullable=False,
        default=VatFilingFrequency.QUARTERLY,
    )

    building_number: Mapped[str | None] = mapped_column(String(16), nullable=True)
    street: Mapped[str | None] = mapped_column(String(255), nullable=True)
    district: Mapped[str | None] = mapped_column(String(255), nullable=True)
    city: Mapped[str | None] = mapped_column(String(255), nullable=True)
    postal_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    additional_number: Mapped[str | None] = mapped_column(String(16), nullable=True)

    invoice_prefix: Mapped[str] = mapped_column(String(16), nullable=False, default="INV")
    credit_note_prefix: Mapped[str] = mapped_column(String(16), nullable=False, default="CN")
    lock_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    tips_policy: Mapped[TipsPolicy] = mapped_column(
        EnumValue(TipsPolicy, length=32), nullable=False, default=TipsPolicy.PASS_TO_PROVIDER
    )
    staff_discount_limit_pct: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, default=Decimal("10.00")
    )


class LedgerAccountRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """One account in a business's chart."""

    __tablename__ = "ledger_accounts"
    __table_args__ = (
        UniqueConstraint("business_id", "code", name="uq_ledger_accounts_business_code"),
        Index(
            "uq_ledger_accounts_business_system_key",
            "business_id",
            "system_key",
            unique=True,
            postgresql_where=text("system_key IS NOT NULL"),
        ),
        Index("ix_ledger_accounts_tenant_business", "tenant_id", "business_id"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    code: Mapped[str] = mapped_column(String(16), nullable=False)
    name_en: Mapped[str] = mapped_column(String(255), nullable=False)
    name_ar: Mapped[str] = mapped_column(String(255), nullable=False)
    group: Mapped[AccountGroup] = mapped_column(
        "account_group", EnumValue(AccountGroup, length=32), nullable=False
    )
    system_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_cash: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


class JournalEntryRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """A balanced set of lines. Append-only."""

    __tablename__ = "journal_entries"
    __table_args__ = (
        # The entry's identity: a redelivered event finds the entry it already
        # posted, and an entry is reversed at most once.
        UniqueConstraint(
            "business_id", "source_type", "source_id", "kind", name="uq_journal_entries_source"
        ),
        Index(
            "ix_journal_entries_tenant_business_date", "tenant_id", "business_id", "posting_date"
        ),
        Index(
            "ix_journal_entries_reverses",
            "reverses_entry_id",
            postgresql_where=text("reverses_entry_id IS NOT NULL"),
        ),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    posting_date: Mapped[date] = mapped_column(Date, nullable=False)
    source_date: Mapped[date] = mapped_column(Date, nullable=False)
    source_type: Mapped[SourceType] = mapped_column(
        EnumValue(SourceType, length=32), nullable=False
    )
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    memo: Mapped[str | None] = mapped_column(Text, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="SAR")
    cash_flow_activity: Mapped[CashFlowActivity] = mapped_column(
        EnumValue(CashFlowActivity, length=16),
        nullable=False,
        default=CashFlowActivity.OPERATING,
    )
    reverses_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("journal_entries.id"), nullable=True
    )
    location_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class JournalLineRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """One debit or credit. Append-only."""

    __tablename__ = "journal_lines"
    __table_args__ = (
        CheckConstraint(
            "(debit > 0 AND credit = 0) OR (credit > 0 AND debit = 0)",
            name="one_side_positive",
        ),
        CheckConstraint(
            "(tax_code IS NULL) = (tax_role IS NULL)", name="tax_code_and_role_together"
        ),
        Index(
            "ix_journal_lines_tenant_business_account_date",
            "tenant_id",
            "business_id",
            "account_id",
            "posting_date",
        ),
        Index("ix_journal_lines_entry", "entry_id"),
    )

    entry_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("journal_entries.id"), nullable=False
    )
    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger_accounts.id"), nullable=False
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    #: Denormalised from the entry, so every report reads one table.
    posting_date: Mapped[date] = mapped_column(Date, nullable=False)
    debit: Mapped[Decimal] = mapped_column(_MONEY, nullable=False, default=Decimal("0.00"))
    credit: Mapped[Decimal] = mapped_column(_MONEY, nullable=False, default=Decimal("0.00"))
    memo: Mapped[str | None] = mapped_column(Text, nullable=True)
    location_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    provider_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    tax_code: Mapped[TaxCode | None] = mapped_column(EnumValue(TaxCode, length=16), nullable=True)
    tax_role: Mapped[TaxRole | None] = mapped_column(EnumValue(TaxRole, length=8), nullable=True)


class PeriodCloseRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """Each time the books were closed, by whom, and what they showed."""

    __tablename__ = "accounting_period_closes"
    __table_args__ = (
        Index("ix_accounting_period_closes_tenant_business", "tenant_id", "business_id"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    lock_date: Mapped[date] = mapped_column(Date, nullable=False)
    previous_lock_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    closed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    closed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: The trial balance's totals when the period was closed.
    total_debit: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    total_credit: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    reopened_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    reopened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reopen_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


# --- sales ---------------------------------------------------------------------


class DocumentSequenceRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """The next number for a business's documents, and the last one's hash.

    Locked `FOR UPDATE` while a document is issued: numbers are gapless because
    a rolled-back issue rolls back its number too. `series` leaves room for a
    counter per invoicing device, which ZATCA's Phase 2 registers separately.
    """

    __tablename__ = "document_sequences"
    __table_args__ = (
        UniqueConstraint("business_id", "series", name="uq_document_sequences_business_series"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    series: Mapped[str] = mapped_column(String(32), nullable=False, default="default")
    next_icv: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    last_invoice_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)


class TaxInvoiceRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """A simplified tax invoice, a receipt, or a credit note. Append-only."""

    __tablename__ = "tax_invoices"
    __table_args__ = (
        UniqueConstraint("business_id", "icv", name="uq_tax_invoices_business_icv"),
        UniqueConstraint("uuid", name="uq_tax_invoices_uuid"),
        # One invoice per booking; credit notes against it are separate rows.
        Index(
            "uq_tax_invoices_booking",
            "booking_id",
            unique=True,
            postgresql_where=text("booking_id IS NOT NULL AND doc_type = 'invoice'"),
        ),
        Index("ix_tax_invoices_tenant_business_date", "tenant_id", "business_id", "issue_date"),
        Index(
            "ix_tax_invoices_original",
            "original_invoice_id",
            postgresql_where=text("original_invoice_id IS NOT NULL"),
        ),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    doc_type: Mapped[DocumentType] = mapped_column(
        EnumValue(DocumentType, length=16), nullable=False
    )
    number: Mapped[str] = mapped_column(String(40), nullable=False)
    icv: Mapped[int] = mapped_column(Integer, nullable=False)
    #: The document's UUID, as ZATCA requires on every invoice.
    document_uuid: Mapped[uuid.UUID] = mapped_column("uuid", UUID(as_uuid=True), nullable=False)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    issue_date: Mapped[date] = mapped_column(Date, nullable=False)
    location_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    booking_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    customer_name: Mapped[str | None] = mapped_column(String(255), nullable=True)

    seller_name_en: Mapped[str] = mapped_column(String(255), nullable=False)
    seller_name_ar: Mapped[str] = mapped_column(String(255), nullable=False)
    seller_vat_registered: Mapped[bool] = mapped_column(Boolean, nullable=False)
    seller_vat_number: Mapped[str | None] = mapped_column(String(15), nullable=True)
    seller_cr_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    seller_address: Mapped[str | None] = mapped_column(Text, nullable=True)

    subtotal: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    discount_total: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    vat_total: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    total: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="SAR")

    previous_invoice_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    invoice_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    hash_basis: Mapped[str] = mapped_column(String(32), nullable=False)
    qr_tlv_base64: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: ZATCA Phase 2: reporting status, the signed XML and the device that
    #: issued it. Unused until integration.
    zatca_status: Mapped[str] = mapped_column(String(32), nullable=False, default="not_submitted")
    zatca_xml: Mapped[str | None] = mapped_column(Text, nullable=True)
    egs_unit_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    original_invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tax_invoices.id"), nullable=True
    )
    credit_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    issued_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class TaxInvoiceLineRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    __tablename__ = "tax_invoice_lines"
    __table_args__ = (Index("ix_tax_invoice_lines_invoice", "invoice_id"),)

    invoice_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tax_invoices.id"), nullable=False
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    description_en: Mapped[str] = mapped_column(String(255), nullable=False)
    description_ar: Mapped[str] = mapped_column(String(255), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    unit_price: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    discount: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    net: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    vat_rate: Mapped[Decimal] = mapped_column(Numeric(5, 4), nullable=False)
    vat: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    total: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    service_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    provider_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    # The booking is the invoice's (`tax_invoices.booking_id`), not repeated here.


class SalePaymentRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """Money taken, or given back, against a document. Append-only."""

    __tablename__ = "sale_payments"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        Index("ix_sale_payments_invoice", "invoice_id"),
        Index(
            "ix_sale_payments_drawer",
            "drawer_session_id",
            postgresql_where=text("drawer_session_id IS NOT NULL"),
        ),
        # An online payment is applied to an invoice once.
        Index(
            "uq_sale_payments_online_payment",
            "payment_id",
            "kind",
            unique=True,
            postgresql_where=text("payment_id IS NOT NULL"),
        ),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tax_invoices.id"), nullable=False
    )
    tender: Mapped[Tender] = mapped_column(EnumValue(Tender, length=16), nullable=False)
    kind: Mapped[PaymentKind] = mapped_column(EnumValue(PaymentKind, length=16), nullable=False)
    amount: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    reference: Mapped[str | None] = mapped_column(String(255), nullable=True)
    #: The online payment (payment module) this applies, for tender `online`.
    payment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    drawer_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cash_drawer_sessions.id"), nullable=True
    )
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class SaleTipRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """A tip, owed to a provider. Append-only."""

    __tablename__ = "sale_tips"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        Index("ix_sale_tips_invoice", "invoice_id"),
        Index("ix_sale_tips_tenant_business_provider", "tenant_id", "business_id", "provider_id"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tax_invoices.id"), nullable=False
    )
    provider_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    tender: Mapped[Tender] = mapped_column(EnumValue(Tender, length=16), nullable=False)
    amount: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    drawer_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cash_drawer_sessions.id"), nullable=True
    )
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CashDrawerSessionRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """One opening and closing of a branch's till."""

    __tablename__ = "cash_drawer_sessions"
    __table_args__ = (
        Index(
            "uq_cash_drawer_sessions_open_location",
            "location_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
        Index("ix_cash_drawer_sessions_tenant_business", "tenant_id", "business_id", "opened_at"),
        CheckConstraint("opening_float >= 0", name="float_non_negative"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    location_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    status: Mapped[DrawerStatus] = mapped_column(
        EnumValue(DrawerStatus, length=16), nullable=False, default=DrawerStatus.OPEN
    )
    opened_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    opening_float: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    closed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expected_amount: Mapped[Decimal | None] = mapped_column(_MONEY, nullable=True)
    counted_amount: Mapped[Decimal | None] = mapped_column(_MONEY, nullable=True)
    denominations: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class CashDrawerMovementRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """Cash in or out of the till other than a sale: a bank drop, a paid-out."""

    __tablename__ = "cash_drawer_movements"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        Index("ix_cash_drawer_movements_session", "session_id"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cash_drawer_sessions.id"), nullable=False
    )
    kind: Mapped[DrawerMovementKind] = mapped_column(
        EnumValue(DrawerMovementKind, length=16), nullable=False
    )
    amount: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger_accounts.id"), nullable=True
    )
    memo: Mapped[str | None] = mapped_column(Text, nullable=True)
    moved_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    moved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


# --- expenses --------------------------------------------------------------------


class SupplierRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    __tablename__ = "suppliers"
    __table_args__ = (Index("ix_suppliers_tenant_business", "tenant_id", "business_id"),)

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    name_en: Mapped[str] = mapped_column(String(255), nullable=False)
    name_ar: Mapped[str] = mapped_column(String(255), nullable=False)
    vat_number: Mapped[str | None] = mapped_column(String(15), nullable=True)
    cr_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class RecurringExpenseRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """Rent, a subscription: posted by the daily sweep on its day."""

    __tablename__ = "recurring_expenses"
    __table_args__ = (
        Index("ix_recurring_expenses_due", "active", "next_run_on"),
        CheckConstraint("day_of_month BETWEEN 1 AND 31", name="day_in_range"),
        CheckConstraint("total > 0", name="total_positive"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger_accounts.id"), nullable=False
    )
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("suppliers.id"), nullable=True
    )
    location_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    total: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    vat: Mapped[Decimal | None] = mapped_column(_MONEY, nullable=True)
    supplier_invoice_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    paid_from_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger_accounts.id"), nullable=True
    )
    frequency: Mapped[RecurrenceFrequency] = mapped_column(
        EnumValue(RecurrenceFrequency, length=16), nullable=False
    )
    day_of_month: Mapped[int] = mapped_column(Integer, nullable=False)
    next_run_on: Mapped[date] = mapped_column(Date, nullable=False)
    end_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class ExpenseRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    __tablename__ = "expenses"
    __table_args__ = (
        Index("ix_expenses_tenant_business_date", "tenant_id", "business_id", "expense_date"),
        # A recurring expense posts each occurrence once.
        Index(
            "uq_expenses_recurring_occurrence",
            "recurring_id",
            "occurrence_date",
            unique=True,
            postgresql_where=text("recurring_id IS NOT NULL"),
        ),
        CheckConstraint("total > 0 AND vat >= 0 AND vat < total", name="amounts_valid"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    location_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("suppliers.id"), nullable=True
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger_accounts.id"), nullable=False
    )
    expense_date: Mapped[date] = mapped_column(Date, nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    total: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    vat: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    vat_reclaimable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    supplier_invoice_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    paid_from_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger_accounts.id"), nullable=True
    )
    status: Mapped[ExpenseStatus] = mapped_column(
        EnumValue(ExpenseStatus, length=16), nullable=False, default=ExpenseStatus.RECORDED
    )
    recurring_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("recurring_expenses.id"), nullable=True
    )
    occurrence_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    void_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class ExpensePaymentRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """A payment against a bill. Append-only."""

    __tablename__ = "expense_payments"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        Index("ix_expense_payments_expense", "expense_id"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    expense_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("expenses.id"), nullable=False
    )
    amount: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    paid_from_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger_accounts.id"), nullable=False
    )
    paid_on: Mapped[date] = mapped_column(Date, nullable=False)
    reference: Mapped[str | None] = mapped_column(String(255), nullable=True)
    paid_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class ExpenseReceiptRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """A photo of the supplier's invoice, stored like a business photo (ADR-0013)."""

    __tablename__ = "expense_receipts"
    __table_args__ = (Index("ix_expense_receipts_expense", "expense_id"),)

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    expense_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("expenses.id"), nullable=False
    )
    storage_prefix: Mapped[str] = mapped_column(String(80), nullable=False)
    width: Mapped[int] = mapped_column(Integer, nullable=False)
    height: Mapped[int] = mapped_column(Integer, nullable=False)


# --- VAT returns ------------------------------------------------------------------


class VatReturnRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """A filed VAT return, as it was filed: its boxes kept as a snapshot."""

    __tablename__ = "vat_returns"
    __table_args__ = (
        UniqueConstraint("business_id", "period_start", name="uq_vat_returns_business_period"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[VatReturnStatus] = mapped_column(
        EnumValue(VatReturnStatus, length=16), nullable=False, default=VatReturnStatus.FILED
    )
    figures: Mapped[dict] = mapped_column(JSONB, nullable=False)
    output_vat: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    input_vat: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    net_vat: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    credit_used: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    payable: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    carried_forward: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    filed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    filed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# --- provider commission -------------------------------------------------------------


class ProviderCommissionRuleRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    __tablename__ = "provider_commission_rules"
    __table_args__ = (
        Index("ix_provider_commission_rules_provider", "tenant_id", "business_id", "provider_id"),
        CheckConstraint(
            "(basis = 'percent_of_net' AND rate_pct BETWEEN 0 AND 100)"
            " OR (basis = 'fixed_per_service' AND fixed_amount >= 0)",
            name="rule_complete",
        ),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    service_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    basis: Mapped[CommissionBasis] = mapped_column(
        EnumValue(CommissionBasis, length=32), nullable=False
    )
    rate_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    fixed_amount: Mapped[Decimal | None] = mapped_column(_MONEY, nullable=True)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    superseded_on: Mapped[date | None] = mapped_column(Date, nullable=True)


class ProviderCommissionAccrualRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """A provider's share of one invoice line, or its reversal. Append-only."""

    __tablename__ = "provider_commission_accruals"
    __table_args__ = (
        # One accrual per document line: a re-run of the issuing code adds nothing.
        UniqueConstraint("document_id", "line_no", name="uq_provider_commission_accruals_line"),
        Index(
            "ix_provider_commission_accruals_provider",
            "tenant_id",
            "business_id",
            "provider_id",
            "accrued_on",
        ),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tax_invoices.id"), nullable=False
    )
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    rule_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    base_amount: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    #: Positive for an accrual, negative for a credit note's reversal.
    amount: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    accrued_on: Mapped[date] = mapped_column(Date, nullable=False)


class ProviderPayoutRecord(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """Commission and tips paid to a provider. Append-only."""

    __tablename__ = "provider_payouts"
    __table_args__ = (
        Index("ix_provider_payouts_provider", "tenant_id", "business_id", "provider_id"),
        CheckConstraint("total > 0", name="total_positive"),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    provider_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    through: Mapped[date] = mapped_column(Date, nullable=False)
    commission_total: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    tips_total: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    total: Mapped[Decimal] = mapped_column(_MONEY, nullable=False)
    paid_from_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ledger_accounts.id"), nullable=False
    )
    paid_on: Mapped[date] = mapped_column(Date, nullable=False)
    paid_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class ProviderPayoutItemRecord(Base, UUIDPKMixin, TenantOwnedMixin):
    """What a payout covered. Each accrual and each tip is paid once."""

    __tablename__ = "provider_payout_items"
    __table_args__ = (
        Index("ix_provider_payout_items_payout", "payout_id"),
        Index(
            "uq_provider_payout_items_accrual",
            "accrual_id",
            unique=True,
            postgresql_where=text("accrual_id IS NOT NULL"),
        ),
        Index(
            "uq_provider_payout_items_tip",
            "tip_id",
            unique=True,
            postgresql_where=text("tip_id IS NOT NULL"),
        ),
        CheckConstraint("(accrual_id IS NULL) <> (tip_id IS NULL)", name="one_item"),
    )

    payout_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("provider_payouts.id"), nullable=False
    )
    accrual_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("provider_commission_accruals.id"), nullable=True
    )
    tip_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sale_tips.id"), nullable=True
    )
