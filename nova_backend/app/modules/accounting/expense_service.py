"""accounting · APPLICATION layer — recording what the salon spends.

Layer rule: as `service.py`. Each expense is one balanced entry: its cost to
the account it belongs in, reclaimable VAT to input VAT, and the money from
cash or the bank or owed to the supplier. Voiding one reverses its entry; a
bill already paid against cannot be voided.

Receipt photos are re-encoded and stored exactly like business photos
(ADR-0013, `integrations.images`), under `{tenant}/{receipt}/{variant}.webp`.
"""

import asyncio
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from app.core.exceptions import ValidationDomainError
from app.integrations.images import process_upload
from app.integrations.storage import ImageStore
from app.modules.accounting.domain import (
    ZERO,
    Account,
    AccountGroup,
    AccountType,
    CashFlowActivity,
    SourceType,
    to_fils,
)
from app.modules.accounting.exceptions import (
    AccountNotFoundError,
    ExpenseNotFoundError,
    ReceiptNotFoundError,
    RecurringExpenseNotFoundError,
    SupplierNotFoundError,
)
from app.modules.accounting.expenses import (
    Expense,
    ExpenseOverpaidError,
    ExpenseStatus,
    RecurrenceFrequency,
    RecurringExpense,
    Supplier,
    expense_amounts,
    input_vat_reclaimable,
    unpaid,
)
from app.modules.accounting.models import ExpensePaymentRecord, ExpenseReceiptRecord
from app.modules.accounting.posting import Dims, expense_paid, expense_recorded
from app.modules.accounting.repository import ExpenseRepository
from app.modules.accounting.service import AccountingService, local_today

#: Stored sizes of a receipt photo, as `integrations.images` makes them.
RECEIPT_VARIANTS = frozenset({"large", "thumb"})


@dataclass(frozen=True)
class ExpenseView:
    expense: Expense
    payments: list[ExpensePaymentRecord]
    receipts: list[ExpenseReceiptRecord]

    @property
    def paid(self) -> Decimal:
        if not self.expense.is_bill:
            return self.expense.total if self.expense.status is ExpenseStatus.RECORDED else ZERO
        return sum((p.amount for p in self.payments), ZERO)

    @property
    def unpaid(self) -> Decimal:
        return unpaid(self.expense, self.paid)


@dataclass(frozen=True)
class CategoryTotal:
    account: Account
    cost: Decimal
    vat: Decimal
    count: int


def _activity(account: Account) -> CashFlowActivity:
    """Buying equipment is investing; everything else a salon spends on runs it."""
    return (
        CashFlowActivity.INVESTING
        if account.group is AccountGroup.NON_CURRENT_ASSET
        else CashFlowActivity.OPERATING
    )


class ExpenseService:
    def __init__(
        self,
        *,
        tenant_id: UUID,
        books: AccountingService,
        expenses: ExpenseRepository,
        images: ImageStore,
    ) -> None:
        self.tenant_id = tenant_id
        self.books = books
        self.expenses = expenses
        self.images = images

    # --- suppliers --------------------------------------------------------------

    async def create_supplier(
        self,
        business_id: UUID,
        *,
        name_en: str,
        name_ar: str,
        vat_number: str | None = None,
        cr_number: str | None = None,
        phone: str | None = None,
        email: str | None = None,
    ) -> Supplier:
        await self.books.get_settings(business_id)
        supplier = Supplier(
            id=uuid4(),
            tenant_id=self.tenant_id,
            business_id=business_id,
            name_en=name_en,
            name_ar=name_ar,
            vat_number=vat_number,
            cr_number=cr_number,
            phone=phone,
            email=email,
        )
        supplier.validate()
        return await self.expenses.add_supplier(supplier)

    async def get_supplier(self, supplier_id: UUID) -> Supplier:
        supplier = await self.expenses.get_supplier(supplier_id)
        if supplier is None:
            raise SupplierNotFoundError(supplier_id)
        return supplier

    async def update_supplier(self, supplier_id: UUID, *, changes: dict[str, object]) -> Supplier:
        supplier = await self.get_supplier(supplier_id)
        for name, value in changes.items():
            setattr(supplier, name, value)
        supplier.validate()
        return await self.expenses.save_supplier(supplier)

    async def list_suppliers(self, business_id: UUID) -> list[Supplier]:
        await self.books.get_settings(business_id)
        return await self.expenses.list_suppliers(business_id)

    # --- accounts an expense may use -------------------------------------------------

    async def _account(self, business_id: UUID, account_id: UUID) -> Account:
        account = await self.books.get_account(account_id)
        if account.business_id != business_id:
            raise AccountNotFoundError(account_id)
        return account

    async def _expense_account(self, business_id: UUID, account_id: UUID) -> Account:
        account = await self._account(business_id, account_id)
        if account.account_type is not AccountType.EXPENSE and not (
            account.account_type is AccountType.ASSET and not account.is_cash
        ):
            raise ValidationDomainError(
                "An expense is posted to an expense account, or to an asset it buys."
            )
        return account

    async def _paying_account(self, business_id: UUID, account_id: UUID) -> Account:
        account = await self._account(business_id, account_id)
        if not account.is_cash and account.account_type is not AccountType.EQUITY:
            raise ValidationDomainError(
                "Pay from a cash or bank account, or from the owner's capital if the owner paid."
            )
        return account

    # --- expenses -----------------------------------------------------------------

    async def record_expense(
        self,
        business_id: UUID,
        *,
        account_id: UUID,
        expense_date: date,
        description: str,
        total: Decimal,
        vat: Decimal | None = None,
        supplier_id: UUID | None = None,
        supplier_invoice_number: str | None = None,
        due_date: date | None = None,
        paid_from_account_id: UUID | None = None,
        location_id: UUID | None = None,
        actor_id: UUID | None = None,
        recurring_id: UUID | None = None,
        occurrence_date: date | None = None,
    ) -> ExpenseView:
        settings = await self.books.get_settings(business_id)
        if not description.strip():
            raise ValidationDomainError("Say what the expense was for.")
        account = await self._expense_account(business_id, account_id)
        if paid_from_account_id is not None:
            await self._paying_account(business_id, paid_from_account_id)
        supplier = await self.get_supplier(supplier_id) if supplier_id else None
        if supplier is not None and supplier.business_id != business_id:
            raise SupplierNotFoundError(supplier_id)
        reclaimable = input_vat_reclaimable(
            business_vat_registered=settings.vat_applies_on(expense_date),
            supplier=supplier,
            supplier_invoice_number=supplier_invoice_number,
        )
        amounts = expense_amounts(total=total, vat=vat, reclaimable=reclaimable)
        expense = await self.expenses.add_expense(
            Expense(
                id=uuid4(),
                tenant_id=self.tenant_id,
                business_id=business_id,
                expense_date=expense_date,
                account_id=account.id,
                description=description.strip(),
                total=amounts.total,
                vat=amounts.vat,
                vat_reclaimable=reclaimable,
                supplier_id=supplier_id,
                location_id=location_id,
                supplier_invoice_number=(supplier_invoice_number or "").strip() or None,
                due_date=due_date,
                paid_from_account_id=paid_from_account_id,
                recurring_id=recurring_id,
                occurrence_date=occurrence_date,
                created_by=actor_id,
            )
        )
        await self.books.post(
            business_id=business_id,
            on=expense_date,
            source_type=SourceType.EXPENSE,
            source_id=expense.id,
            kind="recorded",
            legs=expense_recorded(
                account_id=account.id,
                cost=amounts.cost,
                vat=amounts.vat,
                reclaimable=reclaimable,
                paid_from_account_id=paid_from_account_id,
                dims=Dims(location_id=location_id, supplier_id=supplier_id),
                memo=expense.description,
                activity=_activity(account),
            ).legs,
            memo=expense.description,
            activity=(_activity(account) if paid_from_account_id else CashFlowActivity.NONE),
            location_id=location_id,
            created_by=actor_id,
            # A recurring expense posts by itself, so it moves past a closed
            # period rather than failing; a person is told.
            manual=recurring_id is None,
        )
        return await self.view(expense.id)

    async def get_expense(self, expense_id: UUID) -> Expense:
        expense = await self.expenses.get_expense(expense_id)
        if expense is None:
            raise ExpenseNotFoundError(expense_id)
        return expense

    async def view(self, expense_id: UUID) -> ExpenseView:
        expense = await self.get_expense(expense_id)
        return ExpenseView(
            expense,
            await self.expenses.payments_for(expense.id),
            await self.expenses.receipts_for(expense.id),
        )

    async def list_expenses(
        self,
        business_id: UUID,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        supplier_id: UUID | None = None,
        account_id: UUID | None = None,
        unpaid_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> list[tuple[Expense, Decimal]]:
        """Expenses with what is still owed on each."""
        await self.books.get_settings(business_id)
        expenses = await self.expenses.list_expenses(
            business_id,
            date_from=date_from,
            date_to=date_to,
            supplier_id=supplier_id,
            account_id=account_id,
            unpaid_only=unpaid_only,
            limit=limit,
            offset=offset,
        )
        paid = await self.expenses.paid_totals([e.id for e in expenses if e.is_bill])
        return [(e, unpaid(e, paid.get(e.id, ZERO))) for e in expenses]

    async def pay(
        self,
        expense_id: UUID,
        *,
        amount: Decimal,
        paid_from_account_id: UUID,
        paid_on: date,
        reference: str | None,
        actor_id: UUID | None,
    ) -> ExpenseView:
        view = await self.view(expense_id)
        expense = view.expense
        if amount <= 0 or to_fils(amount) != amount or amount > view.unpaid:
            raise ExpenseOverpaidError(view.unpaid)
        account = await self._expense_account(expense.business_id, expense.account_id)
        await self._paying_account(expense.business_id, paid_from_account_id)
        record = await self.expenses.add_payment(
            ExpensePaymentRecord(
                tenant_id=self.tenant_id,
                business_id=expense.business_id,
                expense_id=expense.id,
                amount=amount,
                paid_from_account_id=paid_from_account_id,
                paid_on=paid_on,
                reference=reference,
                paid_by=actor_id,
            )
        )
        posting = expense_paid(
            amount=amount,
            paid_from_account_id=paid_from_account_id,
            dims=Dims(location_id=expense.location_id, supplier_id=expense.supplier_id),
            activity=_activity(account),
        )
        await self.books.post(
            business_id=expense.business_id,
            on=paid_on,
            source_type=SourceType.EXPENSE_PAYMENT,
            source_id=record.id,
            kind=posting.kind,
            legs=posting.legs,
            memo=f"Paid: {expense.description}",
            activity=posting.activity,
            location_id=expense.location_id,
            created_by=actor_id,
            manual=True,
        )
        return await self.view(expense.id)

    async def void(self, expense_id: UUID, *, reason: str, actor_id: UUID | None) -> ExpenseView:
        view = await self.view(expense_id)
        expense = view.expense
        settings = await self.books.get_settings(expense.business_id)
        expense.void(reason=reason, at=datetime.now(UTC), has_payments=bool(view.payments))
        await self.expenses.save_expense(expense)
        await self.books.cancel_source(
            expense.business_id, SourceType.EXPENSE, expense.id, on=local_today(settings)
        )
        return await self.view(expense.id)

    # --- receipts -------------------------------------------------------------------

    async def add_receipt(self, expense_id: UUID, data: bytes) -> ExpenseReceiptRecord:
        expense = await self.get_expense(expense_id)
        processed = await asyncio.to_thread(process_upload, data)
        receipt_id = uuid4()
        prefix = f"{self.tenant_id}/{receipt_id}"
        for variant, image in processed.variants.items():
            await asyncio.to_thread(self.images.save, f"{prefix}/{variant}.webp", image.data)
        return await self.expenses.add_receipt(
            ExpenseReceiptRecord(
                id=receipt_id,
                tenant_id=self.tenant_id,
                business_id=expense.business_id,
                expense_id=expense.id,
                storage_prefix=prefix,
                width=processed.width,
                height=processed.height,
            )
        )

    async def read_receipt(self, receipt_id: UUID, variant: str) -> bytes:
        if variant not in RECEIPT_VARIANTS:
            raise ReceiptNotFoundError(receipt_id)
        receipt = await self.expenses.get_receipt(receipt_id)
        if receipt is None:
            raise ReceiptNotFoundError(receipt_id)
        data = await asyncio.to_thread(self.images.read, f"{receipt.storage_prefix}/{variant}.webp")
        if data is None:
            raise ReceiptNotFoundError(receipt_id)
        return data

    # --- recurring ------------------------------------------------------------------

    async def create_recurring(
        self,
        business_id: UUID,
        *,
        account_id: UUID,
        description: str,
        total: Decimal,
        frequency: RecurrenceFrequency,
        starts_on: date,
        vat: Decimal | None = None,
        supplier_id: UUID | None = None,
        supplier_invoice_number: str | None = None,
        paid_from_account_id: UUID | None = None,
        location_id: UUID | None = None,
        end_on: date | None = None,
    ) -> RecurringExpense:
        await self.books.get_settings(business_id)
        await self._expense_account(business_id, account_id)
        if paid_from_account_id is not None:
            await self._paying_account(business_id, paid_from_account_id)
        if supplier_id is not None:
            await self.get_supplier(supplier_id)
        recurring = RecurringExpense(
            id=uuid4(),
            tenant_id=self.tenant_id,
            business_id=business_id,
            account_id=account_id,
            description=description.strip(),
            total=total,
            frequency=frequency,
            day_of_month=starts_on.day,
            next_run_on=starts_on,
            supplier_id=supplier_id,
            location_id=location_id,
            vat=vat,
            supplier_invoice_number=supplier_invoice_number,
            paid_from_account_id=paid_from_account_id,
            end_on=end_on,
        )
        recurring.validate()
        return await self.expenses.add_recurring(recurring)

    async def update_recurring(
        self, recurring_id: UUID, *, changes: dict[str, object]
    ) -> RecurringExpense:
        recurring = await self.expenses.get_recurring(recurring_id)
        if recurring is None:
            raise RecurringExpenseNotFoundError(recurring_id)
        for name, value in changes.items():
            setattr(recurring, name, value)
        recurring.validate()
        return await self.expenses.save_recurring(recurring)

    async def list_recurring(self, business_id: UUID) -> list[RecurringExpense]:
        await self.books.get_settings(business_id)
        return await self.expenses.list_recurring(business_id)

    async def run_recurring(self, business_id: UUID, *, today: date | None = None) -> int:
        """Posts every occurrence that has come due. Idempotent: an occurrence
        already posted is skipped, and the database refuses a second one."""
        settings = await self.books.find_settings(business_id)
        if settings is None:
            return 0
        today = today or local_today(settings)
        posted = 0
        for due in await self.expenses.list_recurring(business_id, due_by=today):
            recurring = await self.expenses.get_recurring(due.id, lock=True)
            if recurring is None:
                continue
            for day in recurring.due_dates(today):
                if not await self.expenses.occurrence_exists(recurring.id, day):
                    await self.record_expense(
                        business_id,
                        account_id=recurring.account_id,
                        expense_date=day,
                        description=recurring.description,
                        total=recurring.total,
                        vat=recurring.vat,
                        supplier_id=recurring.supplier_id,
                        supplier_invoice_number=recurring.supplier_invoice_number,
                        paid_from_account_id=recurring.paid_from_account_id,
                        location_id=recurring.location_id,
                        recurring_id=recurring.id,
                        occurrence_date=day,
                    )
                    posted += 1
                recurring.advance_past(day)
            await self.expenses.save_recurring(recurring)
        return posted

    # --- reports ----------------------------------------------------------------------

    async def by_category(
        self, business_id: UUID, *, date_from: date, date_to: date
    ) -> list[CategoryTotal]:
        await self.books.get_settings(business_id)
        accounts = {a.id: a for a in await self.books.list_accounts(business_id)}
        rows = await self.expenses.expenses_by_account(
            business_id, date_from=date_from, date_to=date_to
        )
        totals = [
            CategoryTotal(accounts[account_id], cost, vat, count)
            for account_id, cost, vat, count in rows
            if account_id in accounts
        ]
        return sorted(totals, key=lambda t: t.cost, reverse=True)


__all__ = ["RECEIPT_VARIANTS", "CategoryTotal", "ExpenseService", "ExpenseView"]
