"""accounting · APPLICATION layer — provider commission and payouts.

Layer rule: as `service.py`. Called by the sales service as each document is
issued: an invoice accrues each provider's share of their lines, a credit note
gives back the same share of what it credits. A payout pays everything owed
through a date, commission and tips together, and marks each item paid once.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from app.core.exceptions import ValidationDomainError
from app.modules.accounting.commissions import (
    CommissionBasis,
    CommissionRule,
    NothingToPayOutError,
    reversal_share,
    rule_for,
)
from app.modules.accounting.domain import ZERO, AccountingSettings, AccountType, SourceType
from app.modules.accounting.exceptions import AccountNotFoundError
from app.modules.accounting.invoicing import DocumentType, TaxInvoice
from app.modules.accounting.models import (
    ProviderCommissionAccrualRecord,
    ProviderPayoutRecord,
    SaleTipRecord,
)
from app.modules.accounting.posting import Dims, provider_commission, provider_paid
from app.modules.accounting.repository import CommissionRepository
from app.modules.accounting.service import AccountingService
from app.modules.catalog.service import CatalogService


@dataclass(frozen=True)
class RuleIn:
    basis: CommissionBasis
    service_id: UUID | None = None
    rate_pct: Decimal | None = None
    fixed_amount: Decimal | None = None


@dataclass(frozen=True)
class ProviderStatement:
    provider_id: UUID
    through: date
    accruals: list[ProviderCommissionAccrualRecord]
    tips: list[SaleTipRecord]

    @property
    def commission(self) -> Decimal:
        return sum((a.amount for a in self.accruals), ZERO)

    @property
    def tips_total(self) -> Decimal:
        return sum((t.amount for t in self.tips), ZERO)

    @property
    def total(self) -> Decimal:
        return self.commission + self.tips_total


class CommissionService:
    def __init__(
        self,
        *,
        tenant_id: UUID,
        books: AccountingService,
        commissions: CommissionRepository,
        catalog: CatalogService,
    ) -> None:
        self.tenant_id = tenant_id
        self.books = books
        self.commissions = commissions
        self.catalog = catalog

    async def _provider_of(self, business_id: UUID, provider_id: UUID) -> None:
        provider = await self.catalog.get_provider(provider_id)
        location = await self.catalog.get_location(provider.location_id)
        if location.business_id != business_id:
            raise ValidationDomainError("That provider works at another business.")

    async def rules(self, business_id: UUID, provider_id: UUID) -> list[CommissionRule]:
        await self.books.get_settings(business_id)
        return await self.commissions.rules_for(business_id, provider_id)

    async def set_rules(
        self,
        business_id: UUID,
        provider_id: UUID,
        *,
        rules: list[RuleIn],
        effective_from: date,
    ) -> list[CommissionRule]:
        """Replaces a provider's rules from a date. Earlier sales keep theirs."""
        await self.books.get_settings(business_id)
        await self._provider_of(business_id, provider_id)
        services = [r.service_id for r in rules]
        if len(services) != len(set(services)):
            raise ValidationDomainError("One rule per service, and one general rule.")
        built = [
            CommissionRule(
                id=uuid4(),
                tenant_id=self.tenant_id,
                business_id=business_id,
                provider_id=provider_id,
                basis=rule.basis,
                effective_from=effective_from,
                service_id=rule.service_id,
                rate_pct=rule.rate_pct,
                fixed_amount=rule.fixed_amount,
            )
            for rule in rules
        ]
        await self.commissions.replace_rules(
            business_id, provider_id, built, from_day=effective_from
        )
        return await self.commissions.rules_for(business_id, provider_id)

    async def accrue(
        self, settings: AccountingSettings, document: TaxInvoice, *, original: TaxInvoice | None
    ) -> None:
        """Each provider's share of a document's lines, posted as it is issued."""
        prior = (
            {a.line_no: a for a in await self.commissions.accruals_for_document(original.id)}
            if original
            else {}
        )
        rules_cache: dict[UUID, list[CommissionRule]] = {}
        for number, line in enumerate(document.lines, start=1):
            if line.provider_id is None:
                continue
            if document.doc_type is DocumentType.CREDIT_NOTE:
                accrued = prior.get(number)
                if accrued is None or original is None:
                    continue
                original_line = original.lines[number - 1]
                amount = -reversal_share(
                    accrued.amount, original_net=original_line.net, credited_net=line.net
                )
                rule_id = accrued.rule_id
            else:
                if line.provider_id not in rules_cache:
                    rules_cache[line.provider_id] = await self.commissions.rules_for(
                        document.business_id, line.provider_id
                    )
                rule = rule_for(
                    rules_cache[line.provider_id],
                    service_id=line.service_id,
                    on=document.issue_date,
                )
                if rule is None:
                    continue
                amount = rule.commission_on(net=line.net, quantity=line.quantity)
                rule_id = rule.id
            if amount == 0:
                continue
            record = await self.commissions.add_accrual(
                ProviderCommissionAccrualRecord(
                    id=uuid4(),
                    tenant_id=self.tenant_id,
                    business_id=document.business_id,
                    provider_id=line.provider_id,
                    document_id=document.id,
                    line_no=number,
                    rule_id=rule_id,
                    base_amount=line.net,
                    amount=amount,
                    accrued_on=document.issue_date,
                )
            )
            if record is None:
                continue
            posting = provider_commission(
                amount=amount,
                provider_id=line.provider_id,
                dims=Dims(location_id=document.location_id),
            )
            await self.books.post(
                business_id=document.business_id,
                on=document.issue_date,
                source_type=SourceType.PROVIDER_COMMISSION,
                source_id=record.id,
                kind=posting.kind,
                legs=posting.legs,
                memo=f"Commission on {document.number}",
                activity=posting.activity,
                location_id=document.location_id,
            )

    async def statement(
        self, business_id: UUID, provider_id: UUID, *, through: date
    ) -> ProviderStatement:
        await self.books.get_settings(business_id)
        return ProviderStatement(
            provider_id=provider_id,
            through=through,
            accruals=await self.commissions.unpaid_accruals(
                business_id, provider_id, through=through
            ),
            tips=await self.commissions.unpaid_tips(business_id, provider_id, through=through),
        )

    async def pay(
        self,
        business_id: UUID,
        provider_id: UUID,
        *,
        through: date,
        paid_from_account_id: UUID,
        paid_on: date,
        actor_id: UUID | None,
    ) -> ProviderPayoutRecord:
        """Pays everything owed through `through`, commission and tips, once."""
        statement = await self.statement(business_id, provider_id, through=through)
        if statement.total <= 0:
            raise NothingToPayOutError()
        account = await self.books.get_account(paid_from_account_id)
        if account.business_id != business_id:
            raise AccountNotFoundError(paid_from_account_id)
        if not account.is_cash and account.account_type is not AccountType.ASSET:
            raise ValidationDomainError("Pay a provider from a cash or bank account.")
        payout = await self.commissions.add_payout(
            ProviderPayoutRecord(
                id=uuid4(),
                tenant_id=self.tenant_id,
                business_id=business_id,
                provider_id=provider_id,
                through=through,
                commission_total=statement.commission,
                tips_total=statement.tips_total,
                total=statement.total,
                paid_from_account_id=paid_from_account_id,
                paid_on=paid_on,
                paid_by=actor_id,
            ),
            accrual_ids=[a.id for a in statement.accruals],
            tip_ids=[t.id for t in statement.tips],
        )
        posting = provider_paid(
            commission=statement.commission,
            tips=statement.tips_total,
            provider_id=provider_id,
            paid_from_account_id=paid_from_account_id,
        )
        await self.books.post(
            business_id=business_id,
            on=paid_on,
            source_type=SourceType.PROVIDER_PAYOUT,
            source_id=payout.id,
            kind=posting.kind,
            legs=posting.legs,
            memo=posting.memo,
            activity=posting.activity,
            created_by=actor_id,
            manual=True,
        )
        return payout

    async def payouts(
        self, business_id: UUID, *, provider_id: UUID | None = None
    ) -> list[ProviderPayoutRecord]:
        await self.books.get_settings(business_id)
        return await self.commissions.list_payouts(business_id, provider_id=provider_id, limit=200)

    async def totals(
        self, business_id: UUID, *, date_from: date, date_to: date
    ) -> list[tuple[UUID, Decimal, int]]:
        await self.books.get_settings(business_id)
        return await self.commissions.totals_by_provider(
            business_id, date_from=date_from, date_to=date_to
        )


__all__ = ["CommissionService", "ProviderStatement", "RuleIn"]
