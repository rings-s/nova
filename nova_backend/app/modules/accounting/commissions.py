"""accounting · DOMAIN layer — what a salon owes its providers per service.

Pure. Not payroll: a provider's commission is a share of what each service
they performed earned the salon (a percent of the line's net, VAT and discount
excluded), or a fixed amount per service. It accrues when the invoice is
issued (Dr 5100 cost of services, Cr 2400 owed to the provider) and a credit
note gives back the same share of what it credits.

Rules change over time. Setting new ones supersedes the old from a date, so a
sale is always priced by the rule in force on its own day.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from app.core.exceptions import ConflictError, ValidationDomainError
from app.modules.accounting.domain import ZERO, to_fils


class CommissionBasis(StrEnum):
    PERCENT_OF_NET = "percent_of_net"
    FIXED_PER_SERVICE = "fixed_per_service"


class NothingToPayOutError(ConflictError):
    code = "nothing_to_pay_out"

    def __init__(self) -> None:
        super().__init__("Nothing is owed to this provider for that period.")


@dataclass(frozen=True)
class CommissionRule:
    id: UUID
    tenant_id: UUID
    business_id: UUID
    provider_id: UUID
    basis: CommissionBasis
    effective_from: date
    #: A rule for one service overrides the provider's general rule.
    service_id: UUID | None = None
    rate_pct: Decimal | None = None
    fixed_amount: Decimal | None = None
    superseded_on: date | None = None

    def __post_init__(self) -> None:
        if self.basis is CommissionBasis.PERCENT_OF_NET:
            if self.rate_pct is None or not ZERO <= self.rate_pct <= Decimal(100):
                raise ValidationDomainError("A commission rate is a percent from 0 to 100.")
        elif self.fixed_amount is None or self.fixed_amount < 0:
            raise ValidationDomainError("A fixed commission is an amount, zero or more.")

    def in_force_on(self, day: date) -> bool:
        return self.effective_from <= day and (
            self.superseded_on is None or day < self.superseded_on
        )

    def commission_on(self, *, net: Decimal, quantity: int) -> Decimal:
        if self.basis is CommissionBasis.PERCENT_OF_NET:
            assert self.rate_pct is not None
            return to_fils(net * self.rate_pct / Decimal(100))
        assert self.fixed_amount is not None
        return to_fils(self.fixed_amount * quantity)


def rule_for(
    rules: list[CommissionRule], *, service_id: UUID | None, on: date
) -> CommissionRule | None:
    """The rule in force on `on`: the service's own, else the provider's general one."""
    in_force = [rule for rule in rules if rule.in_force_on(on)]
    specific = [r for r in in_force if service_id is not None and r.service_id == service_id]
    general = [r for r in in_force if r.service_id is None]
    for candidates in (specific, general):
        if candidates:
            return max(candidates, key=lambda r: r.effective_from)
    return None


def reversal_share(accrued: Decimal, *, original_net: Decimal, credited_net: Decimal) -> Decimal:
    """The part of an accrual a credit note gives back: in proportion to the
    net it credits, never more than was accrued."""
    if original_net <= 0:
        return ZERO
    return min(to_fils(accrued * credited_net / original_net), accrued)


__all__ = [
    "CommissionBasis",
    "CommissionRule",
    "NothingToPayOutError",
    "reversal_share",
    "rule_for",
]
