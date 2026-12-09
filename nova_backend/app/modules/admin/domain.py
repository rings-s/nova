"""admin · DOMAIN layer — what the platform console may show and do.

Pure: no FastAPI, no SQLAlchemy. The repository hands this layer plain Python
values and column names; the rules about which of them a superuser may see,
which curated actions exist, and which rows the console may add, edit or delete
live here so they can be tested without a database.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum, StrEnum
from typing import Any
from uuid import UUID

#: What a masked value reads as. Never the value's length or a prefix of it.
MASK = "••••••"

#: Column names whose value is a credential or a derivative of one: a hash
#: still identifies a token, and a hold token or fingerprint can be replayed.
_SECRET_FRAGMENTS = ("password", "secret", "token", "fingerprint")

#: Column names shown with all but their last four characters masked. The
#: gateway's own references: enough to find the record in Moyasar's dashboard,
#: not enough to be someone else's handle on it.
_PARTIAL_PREFIXES = ("gateway_", "provider_message_id", "external_event_id")

#: JSON keys scrubbed anywhere in a JSONB value (webhook payloads, idempotency
#: replays, notification payloads), for the same reason as the columns above.
#: `qr` covers a ticket's QR payload, which is itself the credential.
_SECRET_JSON_FRAGMENTS = (*_SECRET_FRAGMENTS, "qr", "hash", "authorization", "api_key")


def is_secret_column(name: str) -> bool:
    lowered = name.lower()
    return any(fragment in lowered for fragment in _SECRET_FRAGMENTS)


def is_partial_column(name: str) -> bool:
    return name.lower().startswith(_PARTIAL_PREFIXES)


def is_masked_column(name: str) -> bool:
    """Whether a superuser sees less than the stored value. Masked columns are
    neither searched nor filtered on, or a search would leak them one guess at
    a time."""
    return is_secret_column(name) or is_partial_column(name)


def _partial(value: str) -> str:
    return MASK if len(value) <= 8 else f"{MASK}{value[-4:]}"


def scrub_json(value: Any) -> Any:
    """A copy of a JSON value with every secret-looking key's value masked."""
    if isinstance(value, dict):
        return {
            key: (
                MASK
                if any(fragment in str(key).lower() for fragment in _SECRET_JSON_FRAGMENTS)
                else scrub_json(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [scrub_json(item) for item in value]
    return value


def display_value(column: str, value: Any) -> Any:
    """A stored value as the console shows it: JSON-safe, and masked where the
    column calls for it. `None` stays `None`, so "not set" is still visible."""
    if value is None:
        return None
    if is_secret_column(column):
        return MASK
    if is_partial_column(column):
        return _partial(str(value))
    return _jsonable(value)


def _jsonable(value: Any) -> Any:
    if isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, UUID | Decimal):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, dict | list):
        return scrub_json(_jsonable_tree(value))
    if isinstance(value, tuple | set | frozenset):
        return [_jsonable(item) for item in value]
    return str(value)


def _jsonable_tree(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _jsonable_tree(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_jsonable_tree(item) for item in value]
    return _jsonable(value)


# --- row identity ------------------------------------------------------------

#: Joins a composite primary key into one path segment (`provider_services`).
ROW_ID_SEPARATOR = "~"


def encode_row_id(values: list[Any]) -> str:
    return ROW_ID_SEPARATOR.join(str(value) for value in values)


def decode_row_id(row_id: str, key_length: int) -> list[str] | None:
    parts = row_id.split(ROW_ID_SEPARATOR)
    return parts if len(parts) == key_length and all(parts) else None


# --- grouping ----------------------------------------------------------------

#: Which module owns each table, for the console's sidebar. A table missing
#: here is listed under "platform" rather than hidden.
TABLE_GROUPS: dict[str, str] = {
    "tenants": "identity",
    "users": "identity",
    "memberships": "identity",
    "membership_invites": "identity",
    "customers": "identity",
    "businesses": "catalog",
    "business_photos": "catalog",
    "locations": "catalog",
    "services": "catalog",
    "service_categories": "catalog",
    "providers": "catalog",
    "provider_services": "catalog",
    "marketplace_referrals": "discovery",
    "bookings": "booking",
    "provider_schedules": "booking",
    "schedule_exceptions": "booking",
    "slot_holds": "booking",
    "queues": "queue",
    "queue_entries": "queue",
    "tickets": "queue",
    "reviews": "review",
    "payments": "payment",
    "payment_refunds": "payment",
    "webhook_events": "payment",
    "subscriptions": "billing",
    "subscription_checkouts": "billing",
    "invoices": "billing",
    "commission_lines": "billing",
    "payouts": "billing",
    "customer_business_first_bookings": "billing",
    "accounting_settings": "accounting",
    "ledger_accounts": "accounting",
    "journal_entries": "accounting",
    "journal_lines": "accounting",
    "accounting_period_closes": "accounting",
    "document_sequences": "accounting",
    "tax_invoices": "accounting",
    "tax_invoice_lines": "accounting",
    "sale_payments": "accounting",
    "sale_tips": "accounting",
    "cash_drawer_sessions": "accounting",
    "cash_drawer_movements": "accounting",
    "suppliers": "accounting",
    "expenses": "accounting",
    "expense_payments": "accounting",
    "expense_receipts": "accounting",
    "recurring_expenses": "accounting",
    "vat_returns": "accounting",
    "provider_commission_rules": "accounting",
    "provider_commission_accruals": "accounting",
    "provider_payouts": "accounting",
    "provider_payout_items": "accounting",
    "notifications": "notification",
    "domain_events": "platform",
    "idempotency_keys": "platform",
    "admin_audit_log": "platform",
}


def group_of(table: str) -> str:
    return TABLE_GROUPS.get(table, "platform")


# --- audit -------------------------------------------------------------------


class AdminAuditKind(StrEnum):
    """What a superuser did. Every read of tenant data is recorded, not only
    writes: the console's reach across tenants is the thing worth auditing."""

    LIST = "list"
    VIEW = "view"
    ACTION = "action"
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"


# --- direct edits ------------------------------------------------------------

#: Tables the console never writes to directly. The audit log is the record of
#: what superusers did; the app role cannot update or delete it either
#: (migration `d2e3f4a5b6c7`), so a superuser cannot tidy away their own trail.
#: A salon's journal is append-only for the same kind of reason (`d9e0f1a2b3c4`):
#: a correction is a reversal entry, never an edit to a posted one.
READ_ONLY_TABLES = frozenset(
    {
        "admin_audit_log",
        "journal_entries",
        "journal_lines",
        "tax_invoices",
        "tax_invoice_lines",
        "sale_payments",
        "sale_tips",
        "expense_payments",
        "provider_commission_accruals",
        "provider_payouts",
        "provider_payout_items",
    }
)


def is_editable_table(table: str) -> bool:
    return table not in READ_ONLY_TABLES


def contains_mask(value: Any) -> bool:
    """Whether a submitted value still holds the console's mask somewhere: a
    masked field sent back unchanged would overwrite the secret with `••••••`."""
    if isinstance(value, str):
        return MASK in value
    if isinstance(value, dict):
        return any(contains_mask(item) for item in value.values())
    if isinstance(value, list):
        return any(contains_mask(item) for item in value)
    return False


def self_edit_refusal(
    table: str, row_id: Any, actor_id: Any, *, deleting: bool, changes: dict[str, Any]
) -> str | None:
    """Why a superuser may not make this change to their own account, if they
    may not: deleting it, deactivating it, or giving up superuser locks them
    out of the console mid-request, with nobody else necessarily left to undo it."""
    if table != "users" or actor_id is None or str(row_id) != str(actor_id):
        return None
    if deleting:
        return "You can't delete your own account."
    if changes.get("is_active") is False:
        return "You can't deactivate your own account."
    if changes.get("is_superuser") is False:
        return "You can't remove your own superuser access."
    return None


# --- curated actions ---------------------------------------------------------


class AdminAction(StrEnum):
    """Writes that run through the owning module's service, so state machines,
    events and policies still apply. Prefer one of these over a direct edit
    when it exists: a direct edit changes the row and nothing else."""

    DEACTIVATE_USER = "deactivate_user"
    REACTIVATE_USER = "reactivate_user"
    REVOKE_SESSIONS = "revoke_sessions"
    HIDE_LISTING = "hide_listing"
    SHOW_LISTING = "show_listing"
    CANCEL_BOOKING = "cancel_booking"


@dataclass(frozen=True, slots=True)
class ActionSpec:
    action: AdminAction
    table: str
    label: str
    #: Asks for a confirmation in the console before running.
    destructive: bool = False
    #: A free-text reason the console must collect (and the audit log keeps).
    requires_reason: bool = False


ACTIONS: tuple[ActionSpec, ...] = (
    ActionSpec(AdminAction.DEACTIVATE_USER, "users", "Deactivate account", destructive=True),
    ActionSpec(AdminAction.REACTIVATE_USER, "users", "Reactivate account"),
    ActionSpec(AdminAction.REVOKE_SESSIONS, "users", "Sign out everywhere", destructive=True),
    ActionSpec(AdminAction.HIDE_LISTING, "businesses", "Hide from marketplace", destructive=True),
    ActionSpec(AdminAction.SHOW_LISTING, "businesses", "Show on marketplace"),
    ActionSpec(
        AdminAction.CANCEL_BOOKING,
        "bookings",
        "Cancel booking",
        destructive=True,
        requires_reason=True,
    ),
)


def actions_for(table: str) -> list[ActionSpec]:
    return [spec for spec in ACTIONS if spec.table == table]


def action_spec(table: str, action: str) -> ActionSpec | None:
    return next(
        (spec for spec in ACTIONS if spec.table == table and spec.action.value == action), None
    )


#: The longest reason kept. Long enough for a sentence or two.
MAX_REASON_LENGTH = 500


def clean_reason(spec: ActionSpec, reason: str | None) -> str | None:
    """The reason as it will be stored, or a message saying why it is refused."""
    reason = (reason or "").strip() or None
    if spec.requires_reason and reason is None:
        raise ValueError("This action needs a reason.")
    if reason is not None and len(reason) > MAX_REASON_LENGTH:
        raise ValueError(f"Keep the reason under {MAX_REASON_LENGTH} characters.")
    return reason
