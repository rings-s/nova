"""Every route carries the guards the API rules require. Pure — no database.

`tests/test_architecture.py` checks what each file imports. This checks what
each endpoint actually depends on, which is where these rules live:

  - Fail closed (ADR-0006). Every route authenticates a principal, except the
    few that cannot have one: signing in, the signature-verified payment
    webhook, the signed voice webhooks (ADR-0017, ADR-0025), and the public marketplace
    (ADR-0010).
  - Tenant routes authorize the path's tenant (ADR-0003, ADR-0006) through
    `get_authorized_tenant`, and scope the request's connection for RLS through
    `get_tenant_context`. The AI routes are the exception to the second half:
    they hold no request transaction, and every unit of work a chat turn opens
    scopes itself.
  - Authenticated writes declare `write_rate_limit`.
  - Routes that move money or read what a business earns demand a role
    permission (`RequirePermission`), not merely staff.

When this file was written, `GET /tenants/{tenant_id}/ai/agents` broke the first
two rules and twenty authenticated writes broke the third.
"""

from collections.abc import Callable
from typing import Any

from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

from app.core.deps import get_authorized_tenant, get_db_session, get_tenant_context
from app.core.security import get_principal, require_staff
from app.core.throttling import write_rate_limit
from app.modules.admin.dependencies import get_admin_session
from app.modules.identity.dependencies import RequirePermission, require_superuser
from app.modules.identity.domain import StaffPermission
from app.modules.registry import routers

#: Routes with no principal to authenticate, each guarded by something else.
PUBLIC_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("POST", "/auth/register"),  # per-IP rate limit
        ("POST", "/auth/login"),  # per-IP rate limit, account lockout
        ("POST", "/auth/refresh"),  # the refresh token itself
        ("POST", "/auth/logout"),  # only deletes the caller's own cookie; per-IP limit
        ("POST", "/auth/password/forgot"),  # same answer for every address; per-IP limit
        ("POST", "/auth/password/reset"),  # the emailed purpose token; per-IP limit
        ("POST", "/auth/login/totp"),  # the login's purpose token + a code; per-IP limit
        ("POST", "/webhooks/moyasar"),  # the gateway's signature over the raw body
        ("POST", "/webhooks/tabby"),  # the header and value registered with Tabby
        ("POST", "/webhooks/tamara"),  # the notification token's HS256 JWT
        # Telnyx sends no Authorization header (ADR-0025): every event carries
        # its Ed25519 signature, the line's URL is HMAC-signed, and each call's
        # is a short-lived purpose token.
        ("POST", "/webhooks/voice/{tenant_id}/lines/{line_token}"),
        ("POST", "/webhooks/voice/{tenant_id}/calls/{call_token}"),
        # Sara's voice clips: the key is an HMAC, and no database is read.
        ("GET", "/webhooks/voice/audio/{key}.wav"),
    }
)
#: ADR-0010: read-only but for referrals, published rows only, per-IP limits.
PUBLIC_PREFIX = "/discovery/"

#: Tenant routes that hold no request transaction, so have no connection to
#: scope. A chat turn scopes each unit of work it opens (`TenantServiceScope`);
#: an open transaction here would hold a connection and locks across inference.
TRANSACTIONLESS_TENANT_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("POST", "/tenants/{tenant_id}/ai/chat"),
        ("GET", "/tenants/{tenant_id}/ai/agents"),
    }
)

#: Tenant routes that authorize *themselves* rather than depending on
#: `get_authorized_tenant`/`get_tenant_context` — because reaching a tenant
#: the caller is not yet authorized for is the entire point of the route.
#: `MembershipService.accept_invite` proves the right to act on the path's
#: tenant_id by validating the invite token, inside its own narrow
#: `bypass_tenant_scope` window — the same pattern `AuthService._issue_pair`
#: already uses to read `memberships` before any tenant is authorized. It
#: still depends on `get_principal` (any authenticated account may present a
#: token) and on `get_db_session` (it does write, and commits) — it is just
#: not gated on the caller already belonging to this tenant. See docs/14
#: TM-04.
SELF_AUTHORIZING_TENANT_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {("POST", "/tenants/{tenant_id}/memberships/invites/{invite_id}/accept")}
)

_BILLING = "/tenants/{tenant_id}/billing"
_ANALYTICS = "/tenants/{tenant_id}/analytics"
_MANAGE = frozenset({StaffPermission.MANAGE_SUBSCRIPTION})
_FINANCIALS = frozenset({StaffPermission.VIEW_FINANCIALS})
_INSIGHTS = frozenset({StaffPermission.VIEW_ANALYTICS})
_CATALOG = "/tenants/{tenant_id}/catalog"
_SCHEDULES = "/tenants/{tenant_id}/schedules"
_MANAGE_CATALOG = frozenset({StaffPermission.MANAGE_CATALOG})
_CUSTOMERS = "/tenants/{tenant_id}/customers"
_VIEW_CUSTOMERS = frozenset({StaffPermission.VIEW_CUSTOMERS})
_ACCOUNTING = "/tenants/{tenant_id}/accounting"
_BOOKS = f"{_ACCOUNTING}/businesses/{{business_id}}"
_KEEP_BOOKS = frozenset({StaffPermission.MANAGE_BOOKKEEPING})
_CLOSE_BOOKS = frozenset({StaffPermission.CLOSE_BOOKS})
_TAKE = frozenset({StaffPermission.TAKE_PAYMENTS})

#: Every billing route but the price list, the refund, and the analytics routes
#: that need more than the router's `view_analytics`, with what each demands.
#: A new billing route fails `test_money_routes_are_gated_by_role` until it is
#: classified here.
ROLE_GATED_ROUTES: dict[tuple[str, str], frozenset[StaffPermission]] = {
    ("POST", f"{_BILLING}/subscriptions"): _MANAGE,
    ("POST", f"{_BILLING}/subscriptions/{{business_id}}/plan"): _MANAGE,
    ("POST", f"{_BILLING}/subscriptions/{{business_id}}/cancel"): _MANAGE,
    ("POST", f"{_BILLING}/subscriptions/{{business_id}}/checkout"): _MANAGE,
    ("POST", f"{_BILLING}/checkouts/{{checkout_id}}/sync"): _MANAGE,
    ("GET", f"{_BILLING}/subscriptions/{{business_id}}"): _FINANCIALS,
    ("GET", f"{_BILLING}/invoices"): _FINANCIALS,
    ("GET", f"{_BILLING}/invoices/{{invoice_id}}"): _FINANCIALS,
    ("GET", f"{_BILLING}/invoices/{{invoice_id}}/lines"): _FINANCIALS,
    ("GET", f"{_BILLING}/commission-lines/{{line_id}}/explain"): _FINANCIALS,
    ("GET", f"{_BILLING}/payouts"): _FINANCIALS,
    ("POST", "/tenants/{tenant_id}/payments/{payment_id}/refund"): frozenset(
        {StaffPermission.REFUND_PAYMENTS}
    ),
    ("GET", f"{_ANALYTICS}/financial-summary"): _INSIGHTS | _FINANCIALS,
    # A salon's own books (docs/16): reading them, keeping them, closing them.
    ("POST", f"{_BOOKS}/setup"): _KEEP_BOOKS,
    ("GET", f"{_BOOKS}/settings"): _FINANCIALS,
    ("PATCH", f"{_BOOKS}/settings"): _KEEP_BOOKS,
    ("GET", f"{_BOOKS}/accounts"): _FINANCIALS,
    ("POST", f"{_BOOKS}/accounts"): _KEEP_BOOKS,
    ("PATCH", f"{_ACCOUNTING}/accounts/{{account_id}}"): _KEEP_BOOKS,
    ("GET", f"{_BOOKS}/journal-entries"): _FINANCIALS,
    ("POST", f"{_BOOKS}/journal-entries"): _KEEP_BOOKS,
    ("GET", f"{_ACCOUNTING}/journal-entries/{{entry_id}}"): _FINANCIALS,
    ("POST", f"{_ACCOUNTING}/journal-entries/{{entry_id}}/reverse"): _KEEP_BOOKS,
    ("POST", f"{_BOOKS}/opening-balances"): _KEEP_BOOKS,
    ("GET", f"{_BOOKS}/periods"): _FINANCIALS,
    ("POST", f"{_BOOKS}/periods/close"): _CLOSE_BOOKS,
    ("POST", f"{_BOOKS}/periods/reopen"): _CLOSE_BOOKS,
    **{
        ("GET", f"{_BOOKS}/reports/{report}{suffix}"): _FINANCIALS
        for report in (
            "trial-balance",
            "profit-and-loss",
            "balance-sheet",
            "cash-flow",
            "general-ledger",
        )
        for suffix in ("", "/export")
    },
    # The counter: taking payment is the front desk's; refunding needs refunds.
    ("GET", f"{_BOOKS}/books-status"): _TAKE,
    ("GET", f"{_ACCOUNTING}/bookings/{{booking_id}}/checkout"): _TAKE,
    ("POST", f"{_ACCOUNTING}/bookings/{{booking_id}}/checkout"): _TAKE,
    ("POST", f"{_BOOKS}/sales"): _TAKE,
    ("GET", f"{_BOOKS}/invoices/unpaid"): _TAKE,
    ("GET", f"{_ACCOUNTING}/invoices/{{document_id}}"): _TAKE,
    ("POST", f"{_ACCOUNTING}/invoices/{{document_id}}/payments"): _TAKE,
    ("POST", f"{_ACCOUNTING}/invoices/{{document_id}}/credit-notes"): frozenset(
        {StaffPermission.REFUND_PAYMENTS}
    ),
    ("GET", f"{_BOOKS}/invoices"): _FINANCIALS,
    ("GET", f"{_BOOKS}/reports/sales-summary"): _FINANCIALS,
    ("GET", f"{_BOOKS}/cash-drawers/current"): _TAKE,
    ("POST", f"{_BOOKS}/cash-drawers"): _TAKE,
    ("GET", f"{_BOOKS}/cash-drawers"): _FINANCIALS,
    ("GET", f"{_ACCOUNTING}/cash-drawers/{{session_id}}"): _TAKE,
    ("POST", f"{_ACCOUNTING}/cash-drawers/{{session_id}}/movements"): _TAKE,
    ("POST", f"{_ACCOUNTING}/cash-drawers/{{session_id}}/close"): _TAKE,
    # What the salon spends.
    ("GET", f"{_BOOKS}/suppliers"): _FINANCIALS,
    ("POST", f"{_BOOKS}/suppliers"): _KEEP_BOOKS,
    ("PATCH", f"{_ACCOUNTING}/suppliers/{{supplier_id}}"): _KEEP_BOOKS,
    ("GET", f"{_BOOKS}/expenses"): _FINANCIALS,
    ("POST", f"{_BOOKS}/expenses"): _KEEP_BOOKS,
    ("GET", f"{_ACCOUNTING}/expenses/{{expense_id}}"): _FINANCIALS,
    ("POST", f"{_ACCOUNTING}/expenses/{{expense_id}}/payments"): _KEEP_BOOKS,
    ("POST", f"{_ACCOUNTING}/expenses/{{expense_id}}/void"): _KEEP_BOOKS,
    ("POST", f"{_ACCOUNTING}/expenses/{{expense_id}}/receipts"): _KEEP_BOOKS,
    ("GET", f"{_ACCOUNTING}/expense-receipts/{{receipt_id}}/{{variant}}"): _FINANCIALS,
    ("GET", f"{_BOOKS}/recurring-expenses"): _FINANCIALS,
    ("POST", f"{_BOOKS}/recurring-expenses"): _KEEP_BOOKS,
    ("PATCH", f"{_ACCOUNTING}/recurring-expenses/{{recurring_id}}"): _KEEP_BOOKS,
    ("GET", f"{_BOOKS}/reports/expenses-by-category"): _FINANCIALS,
    # VAT: the owner files; keeping the books pays what was filed.
    ("GET", f"{_BOOKS}/vat/returns/preview"): _FINANCIALS,
    ("GET", f"{_BOOKS}/vat/returns"): _FINANCIALS,
    ("POST", f"{_BOOKS}/vat/returns"): _CLOSE_BOOKS,
    ("POST", f"{_ACCOUNTING}/vat/returns/{{return_id}}/payment"): _KEEP_BOOKS,
    ("GET", f"{_BOOKS}/vat/threshold"): _FINANCIALS,
    # Provider commission.
    ("GET", f"{_BOOKS}/providers/{{provider_id}}/commission-rules"): _FINANCIALS,
    ("PUT", f"{_BOOKS}/providers/{{provider_id}}/commission-rules"): _KEEP_BOOKS,
    ("GET", f"{_BOOKS}/provider-statements"): _FINANCIALS,
    ("GET", f"{_BOOKS}/provider-payouts"): _FINANCIALS,
    ("POST", f"{_BOOKS}/provider-payouts"): _KEEP_BOOKS,
    ("GET", f"{_BOOKS}/reports/provider-commissions"): _FINANCIALS,
}
#: The published price list: any authenticated caller on the tenant, by design.
#: And whether the business is locked, which every staff role's dashboard needs
#: (no amounts in it; `require_staff`).
UNGATED_BILLING_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", f"{_BILLING}/plans"),
        ("GET", f"{_BILLING}/subscriptions/{{business_id}}/standing"),
    }
)

WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _routes() -> list[tuple[str, str, APIRoute]]:
    return [
        (method, route.path, route)
        for router in routers
        for route in router.routes
        if isinstance(route, APIRoute)
        for method in sorted(route.methods)
    ]


def _depends_on(dependant: Dependant, target: Callable[..., Any]) -> bool:
    return any(sub.call is target or _depends_on(sub, target) for sub in dependant.dependencies)


def _permissions(dependant: Dependant) -> frozenset[StaffPermission]:
    found: set[StaffPermission] = set()
    for sub in dependant.dependencies:
        if isinstance(sub.call, RequirePermission):
            found.add(sub.call.permission)
        found |= _permissions(sub)
    return frozenset(found)


def _is_public(method: str, path: str) -> bool:
    return (method, path) in PUBLIC_ROUTES or path.startswith(PUBLIC_PREFIX)


def test_every_route_authenticates_unless_it_cannot() -> None:
    unauthenticated = [
        f"{method} {path}"
        for method, path, route in _routes()
        if not _is_public(method, path) and not _depends_on(route.dependant, get_principal)
    ]
    assert unauthenticated == []


def test_every_tenant_route_is_authorized_for_its_tenant() -> None:
    unauthorized = [
        f"{method} {path}"
        for method, path, route in _routes()
        if path.startswith("/tenants/{tenant_id}")
        and (method, path) not in SELF_AUTHORIZING_TENANT_ROUTES
        and not _depends_on(route.dependant, get_authorized_tenant)
    ]
    assert unauthorized == []


def test_every_tenant_route_scopes_its_connection_unless_it_holds_none() -> None:
    unscoped = [
        f"{method} {path}"
        for method, path, route in _routes()
        if path.startswith("/tenants/{tenant_id}")
        and (method, path) not in TRANSACTIONLESS_TENANT_ROUTES
        and (method, path) not in SELF_AUTHORIZING_TENANT_ROUTES
        and not _depends_on(route.dependant, get_tenant_context)
    ]
    assert unscoped == []


def test_self_authorizing_routes_still_authenticate_and_hold_a_transaction() -> None:
    """The exemption above is from tenant *authorization*, not from
    authentication or from having a session — `accept_invite` still needs
    both, it just proves tenant access itself instead of assuming it."""
    for method, path, route in _routes():
        if (method, path) not in SELF_AUTHORIZING_TENANT_ROUTES:
            continue
        assert _depends_on(route.dependant, get_principal), f"{method} {path}"
        assert _depends_on(route.dependant, get_db_session), f"{method} {path}"


def test_the_ai_routes_hold_no_request_transaction() -> None:
    """A dependency on the request session would hold a connection across inference."""
    holding = [
        f"{method} {path}"
        for method, path, route in _routes()
        if (method, path) in TRANSACTIONLESS_TENANT_ROUTES
        and _depends_on(route.dependant, get_db_session)
    ]
    assert holding == []


def test_every_authenticated_write_is_rate_limited() -> None:
    unthrottled = [
        f"{method} {path}"
        for method, path, route in _routes()
        if method in WRITE_METHODS
        and _depends_on(route.dependant, get_principal)
        and not _depends_on(route.dependant, write_rate_limit)
    ]
    assert unthrottled == []


def test_money_routes_are_gated_by_role() -> None:
    """`require_staff` alone would let a stylist refund a customer or read payouts."""
    wrong = []
    for method, path, route in _routes():
        key = (method, path)
        if key in UNGATED_BILLING_ROUTES:
            continue
        if key in ROLE_GATED_ROUTES:
            expected = ROLE_GATED_ROUTES[key]
        elif path.startswith(_ANALYTICS):
            expected = _INSIGHTS
        elif path.startswith((_BILLING, _ACCOUNTING)):
            wrong.append(f"{method} {path}: not classified in ROLE_GATED_ROUTES")
            continue
        else:
            continue
        actual = _permissions(route.dependant)
        if actual != expected:
            wrong.append(f"{method} {path}: demands {sorted(actual)}, expected {sorted(expected)}")
    assert wrong == []


def test_catalog_writes_need_the_catalog_permission() -> None:
    """What the salon sells, at what price, and whether it is advertised at all:
    owner and manager work. `require_staff` alone let a receptionist hide the
    business from the marketplace (found 2026-09-22)."""
    writes = [
        (method, path, route)
        for method, path, route in _routes()
        if path.startswith(_CATALOG) and method in WRITE_METHODS
    ]
    assert writes, "no catalog writes found; did the prefix change?"
    wrong = [
        f"{method} {path}: demands {sorted(_permissions(route.dependant))}"
        for method, path, route in writes
        if _permissions(route.dependant) != _MANAGE_CATALOG
    ]
    assert wrong == []


def test_catalog_reads_are_staff_only() -> None:
    """Any authenticated principal reaches any tenant (a marketplace), so an open
    catalog read showed an unlisted business's prices and branches to every
    customer. The public view is `/discovery`, which shows published rows only."""
    reads = [
        (method, path, route)
        for method, path, route in _routes()
        if (path.startswith(_CATALOG) or path.startswith(_SCHEDULES)) and method == "GET"
    ]
    assert reads, "no catalog reads found; did the prefix change?"
    open_reads = [
        f"{method} {path}"
        for method, path, route in reads
        if not _depends_on(route.dependant, require_staff)
    ]
    assert open_reads == []


def test_reading_the_customer_book_needs_the_customers_permission() -> None:
    """Names, phone numbers and emails: a provider has no business paging through
    everyone who ever visited. The `/me` routes are the customer's own."""
    reads = [
        (method, path, route)
        for method, path, route in _routes()
        if path.startswith(_CUSTOMERS) and method == "GET" and "/me" not in path
    ]
    assert reads, "no customer reads found; did the prefix change?"
    wrong = [
        f"{method} {path}: demands {sorted(_permissions(route.dependant))}"
        for method, path, route in reads
        if _permissions(route.dependant) != _VIEW_CUSTOMERS
    ]
    assert wrong == []


def test_the_follow_up_inbox_needs_the_customers_permission() -> None:
    """A follow-up holds a customer's name, number and own words: the same
    permission as the customer book and the call log."""
    routes = [
        (method, path, route)
        for method, path, route in _routes()
        if path.startswith("/tenants/{tenant_id}/follow-ups")
    ]
    assert routes, "no follow-up routes found; did the prefix change?"
    wrong = [
        f"{method} {path}: demands {sorted(_permissions(route.dependant))}"
        for method, path, route in routes
        if _permissions(route.dependant) != _VIEW_CUSTOMERS
    ]
    assert wrong == []


def test_every_exemption_still_names_a_real_route() -> None:
    """An exemption for a route that no longer exists is waiting to cover the
    next unguarded endpoint someone adds at that path."""
    routes = {(method, path) for method, path, _ in _routes()}
    assert routes >= PUBLIC_ROUTES
    assert routes >= TRANSACTIONLESS_TENANT_ROUTES
    assert routes >= SELF_AUTHORIZING_TENANT_ROUTES
    assert routes >= set(ROLE_GATED_ROUTES) | UNGATED_BILLING_ROUTES
    assert any(path.startswith(PUBLIC_PREFIX) for _, path in routes)


def test_the_platform_console_is_superuser_only_and_the_only_admin_bypass() -> None:
    """`/admin/tables` reads every tenant (`get_admin_session` opens
    `bypass_tenant_scope`), so a route there without `require_superuser` would
    hand every salon's data to any signed-in account. And the bypass must stay
    on `/admin/tables`: anywhere else it would be an unaudited one."""
    console = [(m, p, r) for m, p, r in _routes() if p.startswith("/admin/tables")]
    assert console, "no console routes found; did the prefix change?"
    for method, path, route in console:
        assert _depends_on(route.dependant, require_superuser), f"{method} {path}"
    bypassing = [
        f"{method} {path}"
        for method, path, route in _routes()
        if _depends_on(route.dependant, get_admin_session) and not path.startswith("/admin/tables")
    ]
    assert bypassing == []


def test_the_marketplace_assistant_authenticates_although_it_sits_under_discovery() -> None:
    """`/discovery/` is otherwise anonymous (ADR-0010). The assistant books in the
    caller's name, so its routes must know who the caller is."""
    assistant = [(m, p, r) for m, p, r in _routes() if p.startswith("/discovery/ai/")]
    assert {(m, p) for m, p, _ in assistant} == {
        ("POST", "/discovery/ai/chat"),
        ("GET", "/discovery/ai/status"),
    }
    for _, path, route in assistant:
        assert _depends_on(route.dependant, get_principal), path
