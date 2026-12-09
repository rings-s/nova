"""Domain rules for the identity module.

Per the architecture decision recorded in docs 06, `identity` is a module whose
invariants are field-level validation rather than a state machine, so it keeps
the pure-function style rather than a separate rich entity — the ORM `Tenant`
is the domain object. Modules with real lifecycles (booking, queue, payment)
define entity classes here instead.

The generic validators live in `app.core.validators` because `catalog` needs
the same rules.
"""

from enum import StrEnum

from app.core.validators import (
    generate_slug,
    require_bilingual_text,
    validate_gcc_phone,
    validate_timezone,
)


class MembershipRole(StrEnum):
    """What a user may do inside one tenant.

    Domain vocabulary, so it lives here rather than in `models.py` — schemas,
    the router, and the pure rule below all need it, and importing it from the
    ORM module would drag SQLAlchemy into every one of them.
    """

    OWNER = "owner"
    MANAGER = "manager"
    RECEPTIONIST = "receptionist"
    PROVIDER = "provider"


#: Who may hand out which role. Roles a rank cannot grant are simply absent,
#: so the rule reads as "what this role can do" rather than a list of denials.
_ROLE_GRANTS: dict[MembershipRole, frozenset[MembershipRole]] = {
    MembershipRole.OWNER: frozenset(MembershipRole),
    # A manager runs the salon day to day but cannot appoint a peer or an
    # owner — otherwise "manager" is just "owner" with one extra step.
    MembershipRole.MANAGER: frozenset({MembershipRole.RECEPTIONIST, MembershipRole.PROVIDER}),
    MembershipRole.RECEPTIONIST: frozenset(),
    MembershipRole.PROVIDER: frozenset(),
}


def may_manage_role(
    actor: MembershipRole | None,
    target: MembershipRole,
    *,
    actor_is_service: bool = False,
) -> bool:
    """Whether `actor` may grant, change, or revoke a membership at `target`.

    `actor` is None when the caller holds no active membership in this tenant.
    That is the important case: a customer principal now reaches every tenant,
    and a staff member of one salon reaches their own — neither may administer
    a salon they are not part of, and None is what both look like here.

    Deliberately *not* driven by `Principal.roles`: that claim is minted from
    every active membership a user holds across all tenants, flattened into one
    set with no tenant key. Someone who owns salon A and answers the phone at
    salon B carries {"owner", "receptionist"} everywhere, so a role check
    against the token would let them administer salon B. The caller's role has
    to be read for the tenant in hand.
    """
    if actor_is_service:
        return True
    if actor is None:
        return False
    return target in _ROLE_GRANTS[actor]


class ConsentSource(StrEnum):
    """Who changed a customer's consent. PDPL asks the salon to be able to show
    that consent was given; who gave it is most of that answer."""

    CUSTOMER = "customer"
    STAFF = "staff"


def may_grant_consent(source: ConsentSource, *, marketing: bool) -> bool:
    """Whether `source` may turn a consent flag on.

    WhatsApp consent covers the transactional messages — the confirmation, the
    reminder, "you're next" — and reception records it at the counter for a
    walk-in, or those customers would never hear from the salon at all.
    Marketing consent is the customer's alone to give: a salon that could
    opt its own customers in to promotions has consent in name only.

    Withdrawing either is open to both. Only the turning on is gated.
    """
    return source is ConsentSource.CUSTOMER or not marketing


class StaffPermission(StrEnum):
    """What a role unlocks beyond a staff member's day-to-day work.

    Ordinary operations — the calendar, the queue, check-in — stay open to every
    member of the salon (`require_staff`). These are the actions that move
    money, commit the business to spend, or read what it earns.
    """

    #: Subscribe, change plan, cancel: what the business pays Nuvyra.
    MANAGE_SUBSCRIPTION = "manage_subscription"
    #: Money leaving the business, back to a customer.
    REFUND_PAYMENTS = "refund_payments"
    #: Invoices, commission lines, payouts, the subscription's terms, the
    #: financial summary, and the accountant agent.
    VIEW_FINANCIALS = "view_financials"
    #: The analytics dashboards, revenue by provider among them, and the analyst
    #: and business manager agents.
    VIEW_ANALYTICS = "view_analytics"
    #: What the salon sells and where: services and their prices, branches and
    #: their map pins, providers and what they are qualified for, and whether
    #: the business is listed on the marketplace at all. Providers' working
    #: hours are deliberately not here — keeping the rota is front-desk work.
    MANAGE_CATALOG = "manage_catalog"
    #: The customer book: names, phone numbers, emails and consent. The front
    #: desk needs it to check people in; a provider sees only the bookings and
    #: queue entries that name them, not everyone who ever visited.
    VIEW_CUSTOMERS = "view_customers"
    #: Taking money at the counter: checking a customer out, recording what they
    #: paid in cash or on the card terminal, and opening and closing the cash
    #: drawer. The front desk's job, so the receptionist holds it; it reveals
    #: one sale at a time, never the books.
    TAKE_PAYMENTS = "take_payments"
    #: Keeping the books (docs/16): the chart of accounts, manual journal
    #: entries, expenses and suppliers, opening balances, provider commission
    #: rules and payouts.
    MANAGE_BOOKKEEPING = "manage_bookkeeping"
    #: Locking a period and filing a VAT return: what the owner signs for.
    CLOSE_BOOKS = "close_books"


#: Which role holds which permission, in one table so a salon's policy can be
#: read, and changed, in one place.
_ROLE_PERMISSIONS: dict[MembershipRole, frozenset[StaffPermission]] = {
    MembershipRole.OWNER: frozenset(StaffPermission),
    # Runs the salon day to day: refunds a customer, reads the numbers, and
    # keeps the menu and prices current, but does not decide what the business
    # pays Nuvyra.
    MembershipRole.MANAGER: frozenset(
        {
            StaffPermission.REFUND_PAYMENTS,
            StaffPermission.VIEW_FINANCIALS,
            StaffPermission.VIEW_ANALYTICS,
            StaffPermission.MANAGE_CATALOG,
            StaffPermission.VIEW_CUSTOMERS,
            StaffPermission.TAKE_PAYMENTS,
            StaffPermission.MANAGE_BOOKKEEPING,
        }
    ),
    # The front desk and the chair: the calendar, the queue and the till, and
    # nothing that reveals what the business earns or changes what it sells. A
    # stylist has no business reading a colleague's takings, or repricing the
    # menu.
    MembershipRole.RECEPTIONIST: frozenset(
        {StaffPermission.VIEW_CUSTOMERS, StaffPermission.TAKE_PAYMENTS}
    ),
    MembershipRole.PROVIDER: frozenset(),
}


def role_allows(
    role: MembershipRole | None,
    permission: StaffPermission,
    *,
    actor_is_service: bool = False,
) -> bool:
    """Whether a caller holding `role` in this tenant may do what `permission` names.

    `role` is None for a caller with no active membership here, and None allows
    nothing. Like `may_manage_role`, this is never decided from
    `Principal.roles`, which is flattened across every tenant a user belongs to.
    """
    if actor_is_service:
        return True
    return role is not None and permission in _ROLE_PERMISSIONS[role]


__all__ = [
    "MembershipRole",
    "StaffPermission",
    "generate_slug",
    "may_manage_role",
    "require_bilingual_text",
    "role_allows",
    "validate_gcc_phone",
    "validate_timezone",
]


def permissions_for(
    role: MembershipRole | None, *, actor_is_service: bool = False
) -> frozenset[StaffPermission]:
    """Everything `role` unlocks in one tenant — what a client needs in order to
    show only the screens and controls the caller can use. The server still
    checks every request (`role_allows`); this only saves them a 403."""
    return frozenset(
        p for p in StaffPermission if role_allows(role, p, actor_is_service=actor_is_service)
    )


def manageable_roles(
    role: MembershipRole | None, *, actor_is_service: bool = False
) -> frozenset[MembershipRole]:
    """The roles `role` may grant, change, or revoke (see `may_manage_role`)."""
    return frozenset(
        r for r in MembershipRole if may_manage_role(role, r, actor_is_service=actor_is_service)
    )
