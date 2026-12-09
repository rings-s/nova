"""accounting · APPLICATION layer — the VAT return, and the registration threshold.

Layer rule: as `service.py`. A preview reads the tagged journal for a period;
filing keeps the boxes as they were, posts the settlement that clears the
period's VAT into what is owed to ZATCA, and closes the books through the
period's end so nothing can move under the filed figures.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from app.core.exceptions import ValidationDomainError
from app.modules.accounting.domain import VAT_MANDATORY_THRESHOLD, AccountType, SourceType
from app.modules.accounting.exceptions import AccountNotFoundError, VatReturnNotFoundError
from app.modules.accounting.posting import vat_paid, vat_return_filed
from app.modules.accounting.repository import ReportRepository, VatRepository
from app.modules.accounting.service import AccountingService, local_today
from app.modules.accounting.vat import (
    VatNotRegisteredError,
    VatPeriodNotOverError,
    VatReturn,
    VatReturnAlreadyFiledError,
    VatReturnFigures,
    VatReturnStatus,
    VatThresholdStatus,
    figures_snapshot,
    return_period,
    threshold_status,
    vat_return,
)


class VatService:
    def __init__(
        self,
        *,
        tenant_id: UUID,
        books: AccountingService,
        vat: VatRepository,
        reports: ReportRepository,
    ) -> None:
        self.tenant_id = tenant_id
        self.books = books
        self.vat = vat
        self.reports = reports

    async def preview(self, business_id: UUID, *, period_start: date) -> VatReturnFigures:
        settings = await self.books.get_settings(business_id)
        start, end = return_period(period_start, settings.vat_filing_frequency)
        if not settings.vat_registered or (
            settings.vat_effective_from and settings.vat_effective_from > end
        ):
            raise VatNotRegisteredError()
        totals = await self.vat.tagged_totals(business_id, date_from=start, date_to=end)
        refundable = (await self.books.accounts.by_system_key(business_id))["vat_refundable"]
        debit, credit = await self.reports.account_sum_before(
            business_id, refundable.id, before=end + timedelta(days=1)
        )
        return vat_return(
            totals,
            period_start=start,
            period_end=end,
            credit_brought=max(debit - credit, Decimal(0)),
        )

    async def file(
        self, business_id: UUID, *, period_start: date, actor_id: UUID | None
    ) -> VatReturn:
        settings = await self.books.get_settings(business_id)
        if await self.vat.find_return(business_id, period_start) is not None:
            raise VatReturnAlreadyFiledError()
        figures = await self.preview(business_id, period_start=period_start)
        if local_today(settings) <= figures.period_end:
            raise VatPeriodNotOverError(figures.period_end)
        filed = await self.vat.add_return(
            VatReturn(
                id=uuid4(),
                tenant_id=self.tenant_id,
                business_id=business_id,
                period_start=figures.period_start,
                period_end=figures.period_end,
                figures=figures_snapshot(figures),
                output_vat=figures.output_vat,
                input_vat=figures.input_vat,
                net_vat=figures.net_vat,
                credit_used=figures.credit_used,
                payable=figures.payable,
                carried_forward=figures.carried_forward,
                filed_by=actor_id,
                status=VatReturnStatus.PAID if figures.payable == 0 else VatReturnStatus.FILED,
            )
        )
        posting = vat_return_filed(
            output_vat=figures.output_vat,
            input_vat=figures.input_vat,
            credit_used=figures.credit_used,
            payable=figures.payable,
        )
        if posting.legs:
            await self.books.post(
                business_id=business_id,
                on=figures.period_end,
                source_type=SourceType.VAT_SETTLEMENT,
                source_id=filed.id,
                kind=posting.kind,
                legs=posting.legs,
                memo=f"VAT return {figures.period_start:%Y-%m} to {figures.period_end:%Y-%m}",
                activity=posting.activity,
                created_by=actor_id,
            )
        if settings.lock_date is None or settings.lock_date < figures.period_end:
            await self.books.close_period(
                business_id, through=figures.period_end, actor_id=actor_id
            )
        return filed

    async def get_return(self, return_id: UUID) -> VatReturn:
        found = await self.vat.get_return(return_id)
        if found is None:
            raise VatReturnNotFoundError(return_id)
        return found

    async def list_returns(self, business_id: UUID) -> list[VatReturn]:
        await self.books.get_settings(business_id)
        return await self.vat.list_returns(business_id)

    async def pay(
        self,
        return_id: UUID,
        *,
        paid_on: date,
        paid_from_account_id: UUID,
        actor_id: UUID | None,
    ) -> VatReturn:
        filed = await self.get_return(return_id)
        if filed.status is VatReturnStatus.PAID:
            return filed
        account = await self.books.get_account(paid_from_account_id)
        if account.business_id != filed.business_id:
            raise AccountNotFoundError(paid_from_account_id)
        if not account.is_cash and account.account_type is not AccountType.ASSET:
            raise ValidationDomainError("Pay ZATCA from a cash or bank account.")
        posting = vat_paid(amount=filed.payable, paid_from_account_id=paid_from_account_id)
        await self.books.post(
            business_id=filed.business_id,
            on=paid_on,
            source_type=SourceType.VAT_SETTLEMENT,
            source_id=filed.id,
            kind=posting.kind,
            legs=posting.legs,
            memo=posting.memo,
            activity=posting.activity,
            created_by=actor_id,
            manual=True,
        )
        return await self.vat.mark_paid(filed.id, at=datetime.now(UTC))

    async def threshold(self, business_id: UUID) -> tuple[Decimal, VatThresholdStatus, bool]:
        """Taxable supplies over the last 12 months, against ZATCA's thresholds."""
        settings = await self.books.get_settings(business_id)
        today = local_today(settings)
        supplies = await self.vat.revenue_between(
            business_id, date_from=today - timedelta(days=365), date_to=today
        )
        return supplies, threshold_status(supplies), settings.vat_applies_on(today)


__all__ = ["VAT_MANDATORY_THRESHOLD", "VatService"]
