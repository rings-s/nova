"""ai_agents · tools — the accountant: subscription, invoices, commission lines
and the financial summary of the one business the request named.
"""

from dataclasses import asdict
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID

from app.core.exceptions import NotFoundError
from app.modules.accounting.service import local_today

if TYPE_CHECKING:  # pragma: no cover
    from app.modules.ai_agents.service import TenantServices

from app.modules.ai_agents.tools.base import (
    Result,
    ToolkitBase,
    _iso,
    _text,
)


class AccountantTools(ToolkitBase):
    @staticmethod
    def _invoice(invoice: Any) -> Result:
        return {
            "invoice_id": str(invoice.id),
            "period_start": invoice.period.period_start.isoformat(),
            "period_end": invoice.period.period_end.isoformat(),
            "status": str(invoice.status),
            "subscription_amount": str(invoice.subscription_amount),
            "commission_amount": str(invoice.commission_amount),
            "processing_amount": str(invoice.processing_amount),
            "vat_amount": str(invoice.vat_amount),
            "settled_commission_amount": str(invoice.settled_commission_amount),
            "settled_processing_amount": str(invoice.settled_processing_amount),
            "already_settled_amount": str(invoice.already_settled_amount),
            "credit_brought_amount": str(invoice.credit_brought_amount),
            "credit_carried_amount": str(invoice.credit_carried_amount),
            "total_amount": str(invoice.total_amount),
            "currency": invoice.currency,
            "due_at": _iso(invoice.due_at),
        }

    async def get_subscription(self) -> Result:
        """The business's plan, what it costs, and its commission rate."""

        async def work(services: "TenantServices") -> Result:
            subscription = await services.billing.subscription_or_default(self._business())
            amount = subscription.subscription_amount()
            return {
                "tier": str(subscription.tier),
                "status": str(subscription.status),
                "monthly_amount": str(amount.amount),
                "currency": amount.currency,
                "seats": subscription.seats,
                "locations": subscription.locations,
                "new_client_commission_pct": str(subscription.plan.new_client_commission_pct),
                "processing_fee_pct": str(subscription.plan.processing_fee_pct),
                "period_end": subscription.current_period_end.isoformat(),
            }

        return await self._call("get_subscription", work)

    async def list_recent_invoices(self, limit: int = 6) -> Result:
        """Nuvyra's most recent invoices to this business."""

        async def work(services: "TenantServices") -> Result:
            invoices = await services.billing.list_invoices(
                self._business(), limit=max(1, min(limit, 12))
            )
            return {"invoices": [self._invoice(i) for i in invoices]}

        return await self._call("list_recent_invoices", work)

    async def get_invoice(self, invoice_id: UUID) -> Result:
        """One Nuvyra invoice to this business."""

        async def work(services: "TenantServices") -> Result:
            invoice = await services.billing.get_invoice(invoice_id)
            if invoice.business_id != self._business():
                raise NotFoundError("There is no such invoice for this business.")
            return self._invoice(invoice)

        return await self._call("get_invoice", work)

    async def explain_commission_line(self, line_id: UUID) -> Result:
        """Why one commission line cost what it cost, in BillingService's own words."""

        async def work(services: "TenantServices") -> Result:
            return await services.billing.explain_commission_line(line_id)

        return await self._call("explain_commission_line", work)

    async def get_plan_comparison(self) -> Result:
        """The published price list, docs/11 section 2."""

        async def work(services: "TenantServices") -> Result:
            return {"plans": services.billing.plan_comparison()}

        return await self._call("get_plan_comparison", work)

    async def get_financial_summary(
        self, date_from: date | None = None, date_to: date | None = None
    ) -> Result:
        """Earned, collected, refunded, paid out and invoiced for a period (default: 30 days)."""

        async def work(services: "TenantServices") -> Result:
            report = await services.analytics.financial_summary(
                self._business(), date_from=date_from, date_to=date_to
            )
            self.deps.artifacts.metrics_used |= {"revenue", "collected", "refunded"}
            return {
                "date_from": report.window.date_from.isoformat(),
                "date_to": report.window.date_to.isoformat(),
                **{key: _text(value) for key, value in asdict(report.summary).items()},
            }

        return await self._call("get_financial_summary", work)

    # --- the salon's own books (docs/16) ------------------------------------------

    async def _books_call(self, tool_name: str, work: Any) -> Result:
        """A ledger tool: answers `not_set_up` for a business without books."""

        async def guarded(services: "TenantServices") -> Result:
            if await services.books.find_settings(self._business()) is None:
                return {
                    "books": "not_set_up",
                    "note": "This business has not set up its books in Accounting yet.",
                }
            return await work(services)

        return await self._call(tool_name, guarded)

    async def _period(
        self, services: "TenantServices", date_from: date | None, date_to: date | None
    ) -> tuple[date, date]:
        settings = await services.books.get_settings(self._business())
        today = local_today(settings)
        return date_from or today - timedelta(days=29), date_to or today

    @staticmethod
    def _section(section: Any) -> Result:
        return {
            "total": _text(section.total),
            "accounts": [
                {"code": r.code, "name": r.name_en, "amount": _text(r.amount)} for r in section.rows
            ],
        }

    async def get_profit_and_loss(
        self, date_from: date | None = None, date_to: date | None = None
    ) -> Result:
        """Profit and loss from the books: revenue net of VAT and discounts, cost
        of services, expenses and net profit, for a period (default: 30 days)."""

        async def work(services: "TenantServices") -> Result:
            start, end = await self._period(services, date_from, date_to)
            report = await services.ledger.profit_and_loss(
                self._business(), date_from=start, date_to=end
            )
            self.deps.artifacts.metrics_used |= {"net_revenue", "net_profit"}
            return {
                "date_from": start.isoformat(),
                "date_to": end.isoformat(),
                "net_revenue": _text(report.net_revenue),
                "gross_profit": _text(report.gross_profit),
                "operating_profit": _text(report.operating_profit),
                "net_profit": _text(report.net_profit),
                "revenue": self._section(report.revenue),
                "cost_of_services": self._section(report.cost_of_services),
                "operating_expenses": self._section(report.operating_expenses),
                "other_expenses": self._section(report.other_expenses),
            }

        return await self._books_call("get_profit_and_loss", work)

    async def get_balance_sheet(self, as_of: date | None = None) -> Result:
        """What the business owns and owes, and the owner's stake, on a date (default: today)."""

        async def work(services: "TenantServices") -> Result:
            _, today = await self._period(services, None, None)
            report = await services.ledger.balance_sheet(self._business(), as_of=as_of or today)
            self.deps.artifacts.metrics_used |= {"total_assets", "total_liabilities"}
            return {
                "as_of": report.as_of.isoformat(),
                "total_assets": _text(report.total_assets),
                "total_liabilities": _text(report.total_liabilities),
                "total_equity": _text(report.total_equity),
                "current_year_earnings": _text(report.current_year_earnings),
                "current_assets": self._section(report.current_assets),
                "current_liabilities": self._section(report.current_liabilities),
                "balanced": report.balanced,
            }

        return await self._books_call("get_balance_sheet", work)

    async def get_cash_position(self) -> Result:
        """Cash on hand, in the bank, on the card terminal and held by Nuvyra,
        and what customers and suppliers owe or are owed, today."""

        async def work(services: "TenantServices") -> Result:
            _, today = await self._period(services, None, None)
            trial = await services.ledger.trial_balance(self._business(), as_of=today)
            accounts = await services.books.accounts.by_system_key(self._business())
            by_id = {str(a.id): key for key, a in accounts.items()}
            wanted = {
                "cash",
                "bank",
                "card_clearing",
                "due_from_nuvyra",
                "receivables",
                "payables",
                "due_to_nuvyra",
                "vat_payable",
                "output_vat",
                "input_vat",
                "tips_payable",
                "commissions_payable",
            }
            balances = {key: "0.00" for key in sorted(wanted)}
            for row in trial.rows:
                key = by_id.get(row.account_id)
                if key in wanted:
                    balances[key] = _text(row.debit - row.credit)
            self.deps.artifacts.metrics_used |= {"cash_position"}
            return {
                "as_of": today.isoformat(),
                "note": "Positive is a debit balance (owned), negative a credit (owed).",
                **balances,
            }

        return await self._books_call("get_cash_position", work)

    async def get_vat_return(self, period_start: date | None = None) -> Result:
        """The VAT return boxes for a period from the books; the current period by default."""

        async def work(services: "TenantServices") -> Result:
            settings = await services.books.get_settings(self._business())
            if not settings.vat_registered:
                return {"vat": "not_registered"}
            today = local_today(settings)
            start = period_start
            if start is None:
                months = 3 if str(settings.vat_filing_frequency) == "quarterly" else 1
                month = (today.month - 1) // months * months + 1
                start = date(today.year, month, 1)
            figures = await services.vat.preview(self._business(), period_start=start)
            self.deps.artifacts.metrics_used |= {"output_vat", "input_vat", "vat_payable"}
            return {
                "period_start": figures.period_start.isoformat(),
                "period_end": figures.period_end.isoformat(),
                "output_vat": _text(figures.output_vat),
                "input_vat": _text(figures.input_vat),
                "net_vat": _text(figures.net_vat),
                "payable": _text(figures.payable),
                "carried_forward": _text(figures.carried_forward),
                "boxes": [
                    {
                        "box": b.number,
                        "label": b.label_en,
                        "amount": _text(b.amount),
                        "adjustment": _text(b.adjustment),
                        "vat": _text(b.vat),
                    }
                    for b in figures.boxes
                    if b.amount or b.adjustment or b.vat
                ],
            }

        return await self._books_call("get_vat_return", work)

    async def get_expenses_by_category(
        self, date_from: date | None = None, date_to: date | None = None
    ) -> Result:
        """Recorded expenses by category for a period (default: 30 days), largest first."""

        async def work(services: "TenantServices") -> Result:
            start, end = await self._period(services, date_from, date_to)
            totals = await services.expenses.by_category(
                self._business(), date_from=start, date_to=end
            )
            self.deps.artifacts.metrics_used |= {"expenses"}
            return {
                "date_from": start.isoformat(),
                "date_to": end.isoformat(),
                "categories": [
                    {
                        "code": t.account.code,
                        "name": t.account.name_en,
                        "cost": _text(t.cost),
                        "vat_reclaimed": _text(t.vat),
                        "count": t.count,
                    }
                    for t in totals
                ],
            }

        return await self._books_call("get_expenses_by_category", work)

    async def get_sales_summary(
        self, date_from: date | None = None, date_to: date | None = None
    ) -> Result:
        """Invoiced sales for a period (default: 30 days): net, VAT, credit
        notes, tips, and how customers paid."""

        async def work(services: "TenantServices") -> Result:
            start, end = await self._period(services, date_from, date_to)
            totals = await services.sales.sales_summary(
                self._business(), date_from=start, date_to=end
            )
            self.deps.artifacts.metrics_used |= {"sales"}
            return {
                "date_from": start.isoformat(),
                "date_to": end.isoformat(),
                **{key: _text(value) for key, value in sorted(totals.items())},
            }

        return await self._books_call("get_sales_summary", work)

    async def get_provider_commissions(
        self, date_from: date | None = None, date_to: date | None = None
    ) -> Result:
        """Commission owed to each provider for a period (default: 30 days)."""

        async def work(services: "TenantServices") -> Result:
            start, end = await self._period(services, date_from, date_to)
            rows = await services.provider_commissions.totals(
                self._business(), date_from=start, date_to=end
            )
            names: dict[UUID, str] = {}
            for provider_id, _, _ in rows:
                try:
                    names[provider_id] = (await services.catalog.get_provider(provider_id)).name_en
                except NotFoundError:
                    names[provider_id] = "Former provider"
            self.deps.artifacts.metrics_used |= {"provider_commissions"}
            return {
                "date_from": start.isoformat(),
                "date_to": end.isoformat(),
                "providers": [
                    {"provider": names[pid], "commission": _text(amount), "lines": lines}
                    for pid, amount, lines in rows
                ],
            }

        return await self._books_call("get_provider_commissions", work)
