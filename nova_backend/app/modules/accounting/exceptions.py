"""accounting · DOMAIN layer — lookups that found nothing.

The rules that guard the ledger live in `domain.py` beside what they protect
(`UnbalancedEntryError`, `PeriodLockedError`, `SystemAccountProtectedError`);
this file holds the not-found errors.
"""

from app.core.exceptions import ConflictError, DomainError, NotFoundError


class AccountNotFoundError(NotFoundError):
    code = "account_not_found"

    def __init__(self, account_id: object) -> None:
        super().__init__(f"Account '{account_id}' was not found in this business's chart.")


class JournalEntryNotFoundError(NotFoundError):
    code = "journal_entry_not_found"

    def __init__(self, entry_id: object) -> None:
        super().__init__(f"Journal entry '{entry_id}' was not found.")


class DuplicateAccountCodeError(ConflictError):
    code = "duplicate_account_code"

    def __init__(self, code: str) -> None:
        super().__init__(f"Account code {code} is already used in this chart.")


class SalesDocumentNotFoundError(NotFoundError):
    code = "sales_document_not_found"

    def __init__(self, document_id: object) -> None:
        super().__init__(f"Invoice or credit note '{document_id}' was not found.")


class CashDrawerNotFoundError(NotFoundError):
    code = "cash_drawer_not_found"

    def __init__(self, session_id: object) -> None:
        super().__init__(f"Cash drawer session '{session_id}' was not found.")


class SupplierNotFoundError(NotFoundError):
    code = "supplier_not_found"

    def __init__(self, supplier_id: object) -> None:
        super().__init__(f"Supplier '{supplier_id}' was not found.")


class ExpenseNotFoundError(NotFoundError):
    code = "expense_not_found"

    def __init__(self, expense_id: object) -> None:
        super().__init__(f"Expense '{expense_id}' was not found.")


class RecurringExpenseNotFoundError(NotFoundError):
    code = "recurring_expense_not_found"

    def __init__(self, recurring_id: object) -> None:
        super().__init__(f"Recurring expense '{recurring_id}' was not found.")


class ReceiptNotFoundError(NotFoundError):
    code = "receipt_not_found"

    def __init__(self, receipt_id: object) -> None:
        super().__init__(f"Receipt '{receipt_id}' was not found.")


class ReceiptTooLargeError(DomainError):
    status_code = 413
    code = "receipt_too_large"

    def __init__(self, limit: int) -> None:
        super().__init__(f"A receipt photo can be at most {limit // (1024 * 1024)} MB.")


class VatReturnNotFoundError(NotFoundError):
    code = "vat_return_not_found"

    def __init__(self, return_id: object) -> None:
        super().__init__(f"VAT return '{return_id}' was not found.")
