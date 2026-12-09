"""accounting · DOMAIN layer — the posting rules: a fact in, balanced lines out.

Pure. Each rule takes the amounts of one business fact (a payment captured, a
payout, an invoice from Nuvyra, a sale) and returns the lines to post, naming
accounts by their `system_key` in `chart.py`. Every rule is tested for balance
in `tests/modules/accounting/test_posting.py`; the service posts what they
return and nothing else, so this file is the whole of "what Nuvyra records, where".

VAT tags. A line the VAT return reads carries a tax code and role: the amount
VAT is charged on (`base`) and the VAT itself (`tax`). Sales sit on revenue and
liability accounts, purchases on expense and asset accounts; the return tells
them apart by account type.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING
from uuid import UUID

from app.modules.accounting.domain import (
    ZERO,
    CashFlowActivity,
    Leg,
    TaxCode,
    TaxRole,
    split_inclusive,
    to_fils,
)

if TYPE_CHECKING:
    from app.modules.accounting.invoicing import InvoiceLine

BASE = TaxRole.BASE
TAX = TaxRole.TAX


@dataclass(frozen=True)
class Posting:
    kind: str
    memo: str
    legs: list[Leg]
    activity: CashFlowActivity = CashFlowActivity.OPERATING

    @property
    def total(self) -> Decimal:
        return sum((leg.debit for leg in self.legs), ZERO)

    @property
    def balanced(self) -> bool:
        credit = sum((leg.credit for leg in self.legs), ZERO)
        return self.total == credit and self.total > 0


@dataclass(frozen=True)
class Dims:
    """What a line is about, beyond its account."""

    customer_id: UUID | None = None
    location_id: UUID | None = None
    provider_id: UUID | None = None
    supplier_id: UUID | None = None


NO_DIMS = Dims()


def leg(
    key: str,
    *,
    debit: Decimal = ZERO,
    credit: Decimal = ZERO,
    tax: TaxRole | None = None,
    memo: str | None = None,
    dims: Dims = NO_DIMS,
) -> Leg:
    return Leg(
        key=key,
        debit=to_fils(debit),
        credit=to_fils(credit),
        memo=memo,
        customer_id=dims.customer_id,
        location_id=dims.location_id,
        provider_id=dims.provider_id,
        supplier_id=dims.supplier_id,
        tax_code=TaxCode.STANDARD if tax else None,
        tax_role=tax,
    )


def signed(
    key: str,
    amount: Decimal,
    *,
    tax: TaxRole | None = None,
    memo: str | None = None,
    dims: Dims = NO_DIMS,
) -> Leg | None:
    """A debit for a positive amount, a credit for a negative one, nothing for zero."""
    amount = to_fils(amount)
    if amount > 0:
        return leg(key, debit=amount, tax=tax, memo=memo, dims=dims)
    if amount < 0:
        return leg(key, credit=-amount, tax=tax, memo=memo, dims=dims)
    return None


def legs(*items: Leg | None) -> list[Leg]:
    return [item for item in items if item is not None and (item.debit or item.credit)]


def _vat_tag(vat: bool, role: TaxRole) -> TaxRole | None:
    return role if vat else None


# --- online payments (money that went through Nuvyra's Moyasar account) ---------


def online_payment_captured(*, gross: Decimal, vat_applies: bool, dims: Dims) -> Posting:
    """A deposit or prepayment the customer paid online.

    Nuvyra holds the money until the daily payout (1140), and the salon owes the
    service (2300). VAT is due when an advance is received, so a registered
    business records its output VAT now; the sale's invoice later takes it back
    off the deposit and charges it on the whole price.
    """
    split = split_inclusive(gross)
    net, vat = (split.net, split.vat) if vat_applies else (split.gross, ZERO)
    return Posting(
        "captured",
        "Online payment received by Nuvyra",
        legs(
            leg("due_from_nuvyra", debit=split.gross, dims=dims),
            leg("customer_deposits", credit=net, tax=_vat_tag(vat_applies, BASE), dims=dims),
            leg("output_vat", credit=vat, tax=TAX, dims=dims),
        ),
    )


def online_deposit_refunded(*, gross: Decimal, vat_applies: bool, dims: Dims) -> Posting:
    """A deposit refunded before any sale used it: the capture, undone."""
    split = split_inclusive(gross)
    net, vat = (split.net, split.vat) if vat_applies else (split.gross, ZERO)
    return Posting(
        "refunded",
        "Online deposit refunded",
        legs(
            leg("customer_deposits", debit=net, tax=_vat_tag(vat_applies, BASE), dims=dims),
            leg("output_vat", debit=vat, tax=TAX, dims=dims),
            leg("due_from_nuvyra", credit=split.gross, dims=dims),
        ),
    )


# --- Nuvyra: payouts, invoices, the plan ---------------------------------------------


def nuvyra_payout(
    *,
    collected: Decimal,
    processing_fee: Decimal,
    commission_netted: Decimal,
    commission_credited: Decimal,
    refunds_clawed_back: Decimal,
    carried_in: Decimal,
    carried_out: Decimal,
    net: Decimal,
) -> Posting:
    """A day's payout from Nuvyra into the bank.

    What Nuvyra was holding for the salon (1140) moves by the day's captures,
    less refunds it made from them and the shortfall it carried; the fee and
    the netted commission are the salon's expenses, at their pre-VAT amounts
    (VAT on them arrives with the monthly invoice).
    """
    released = collected - refunds_clawed_back - carried_in + carried_out
    return Posting(
        "payout",
        "Payout from Nuvyra",
        legs(
            leg("bank", debit=net),
            leg("processing_fees", debit=processing_fee),
            leg("nuvyra_commission", debit=commission_netted),
            leg("nuvyra_commission", credit=commission_credited),
            signed("due_from_nuvyra", -released),
        ),
    )


def nuvyra_invoice(
    *,
    subscription: Decimal,
    commission: Decimal,
    processing: Decimal,
    settled_commission: Decimal,
    settled_processing: Decimal,
    vat: Decimal,
    vat_reclaimable: bool,
) -> Posting:
    """Nuvyra's monthly tax invoice to the salon.

    Charges not yet collected become expenses now. The ones payouts already
    took were expensed then, so they appear only as VAT base, in a pair of
    lines that net to zero on the account. The salon owes Nuvyra (2110) the
    rest: unsettled charges plus all the VAT; a credit from a negative month is
    simply a debit balance on 2110.
    """
    base = _vat_tag(vat_reclaimable, BASE)
    gross_due = subscription + commission + processing + vat
    items = legs(
        signed("nuvyra_subscription", subscription, tax=base, memo="Subscription"),
        signed("nuvyra_commission", commission, tax=base, memo="Marketplace commission"),
        signed("processing_fees", processing, tax=base, memo="Payment processing"),
        (
            signed("input_vat", vat, tax=TAX, memo="VAT on Nuvyra's charges")
            if vat_reclaimable
            else signed("nuvyra_subscription", vat, memo="VAT on Nuvyra's charges")
        ),
        signed("due_to_nuvyra", -gross_due),
    )
    if vat_reclaimable:
        memo = "Charged at payout; listed on the invoice for VAT"
        for key, amount in (
            ("nuvyra_commission", settled_commission),
            ("processing_fees", settled_processing),
        ):
            items += legs(signed(key, amount, tax=BASE, memo=memo), signed(key, -amount, memo=memo))
    return Posting("issued", "Invoice from Nuvyra", items)


def nuvyra_invoice_paid(*, amount: Decimal) -> Posting:
    return Posting(
        "paid",
        "Paid Nuvyra's invoice",
        legs(leg("due_to_nuvyra", debit=amount), leg("bank", credit=amount)),
    )


def months_covered(covers_from: date, covers_until: date) -> list[date]:
    """The first day of each month in `[covers_from, covers_until)`."""
    months, day = [], covers_from.replace(day=1)
    while day < covers_until:
        months.append(day)
        day = date(day.year + (day.month == 12), day.month % 12 + 1, 1)
    return months


def subscription_paid(
    *, net: Decimal, vat: Decimal, vat_reclaimable: bool, months: Iterable[date]
) -> tuple[Posting, list[tuple[date, Posting]]]:
    """A plan paid on Moyasar, and the months it covers.

    One month is an expense when paid. Several are prepaid (1300) and released
    to the expense one month at a time, on the first of each, so a year paid in
    January does not make January look twelve times as expensive.
    """
    months = list(months)
    cost = to_fils(net if vat_reclaimable else net + vat)
    target = "nuvyra_subscription" if len(months) <= 1 else "prepaid"
    payment = Posting(
        "paid",
        "Nuvyra plan paid",
        legs(
            leg(target, debit=cost, tax=_vat_tag(vat_reclaimable, BASE)),
            leg("input_vat", debit=vat, tax=TAX) if vat_reclaimable else None,
            leg("bank", credit=net + vat),
        ),
    )
    releases: list[tuple[date, Posting]] = []
    if len(months) > 1:
        share = to_fils(cost / len(months))
        for index, month in enumerate(months):
            # The last month takes the rounding, so the shares add up to the cost.
            amount = cost - share * (len(months) - 1) if index == len(months) - 1 else share
            releases.append(
                (
                    month,
                    Posting(
                        f"release:{month.isoformat()}",
                        "Nuvyra plan, this month's share",
                        legs(
                            leg("nuvyra_subscription", debit=amount),
                            leg("prepaid", credit=amount),
                        ),
                        CashFlowActivity.NONE,
                    ),
                )
            )
    return payment, releases


# --- sales at the counter ----------------------------------------------------------


def sale_issued(lines: "list[InvoiceLine]", *, vat_applies: bool, dims: Dims) -> Posting:
    """A tax invoice: the customer owes its total (1150).

    Revenue is the price before the discount, without VAT; the discount sits in
    its own contra account (4900), so the statements show what was given away.
    Both carry the VAT base tag, and so net to exactly what VAT was charged on.
    """
    items: list[Leg] = [leg("receivables", debit=sum((x.total for x in lines), ZERO), dims=dims)]
    for line in lines:
        line_dims = Dims(dims.customer_id, dims.location_id, line.provider_id)
        revenue = split_inclusive(line.gross).net if vat_applies else line.gross
        discount = revenue - line.net if vat_applies else line.discount
        items += legs(
            leg("service_revenue", credit=revenue, tax=_vat_tag(vat_applies, BASE), dims=line_dims),
            leg("discounts", debit=discount, tax=_vat_tag(vat_applies, BASE), dims=line_dims),
            leg("output_vat", credit=line.vat, tax=TAX, dims=line_dims),
        )
    return Posting("issued", "Sale", legs(*items))


def credit_note_issued(lines: "list[InvoiceLine]", *, dims: Dims) -> Posting:
    """A credit note: revenue and VAT given back, the customer owed it (1150)."""
    items: list[Leg] = [leg("receivables", credit=sum((x.total for x in lines), ZERO), dims=dims)]
    for line in lines:
        vat_applies = line.vat_rate > 0
        line_dims = Dims(dims.customer_id, dims.location_id, line.provider_id)
        items += legs(
            leg("sales_returns", debit=line.net, tax=_vat_tag(vat_applies, BASE), dims=line_dims),
            leg("output_vat", debit=line.vat, tax=TAX, dims=line_dims),
        )
    return Posting("issued", "Credit note", legs(*items))


def payment_received(*, account_key: str, amount: Decimal, dims: Dims) -> Posting:
    """Money taken at the counter against an invoice."""
    return Posting(
        "received",
        "Payment received",
        legs(
            leg(account_key, debit=amount, dims=dims), leg("receivables", credit=amount, dims=dims)
        ),
    )


def refund_paid(*, account_key: str, amount: Decimal, dims: Dims) -> Posting:
    """Money given back against a credit note, from the till, the terminal,
    the bank, or Nuvyra's gateway (1140)."""
    return Posting(
        "refunded",
        "Refund paid",
        legs(
            leg("receivables", debit=amount, dims=dims), leg(account_key, credit=amount, dims=dims)
        ),
    )


def deposit_applied(*, gross: Decimal, vat_applies: bool, dims: Dims) -> Posting:
    """An online deposit set against the invoice it was paid towards.

    The deposit's VAT was output VAT when it arrived; the invoice charges VAT
    on the whole price, so the deposit's share comes back off (a negative
    adjustment to the same base and tax).
    """
    split = split_inclusive(gross)
    net, vat = (split.net, split.vat) if vat_applies else (split.gross, ZERO)
    return Posting(
        "deposit_applied",
        "Online deposit applied",
        legs(
            leg("customer_deposits", debit=net, tax=_vat_tag(vat_applies, BASE), dims=dims),
            leg("output_vat", debit=vat, tax=TAX, dims=dims),
            leg("receivables", credit=split.gross, dims=dims),
        ),
    )


def tip_received(
    *, account_key: str, amount: Decimal, provider_id: UUID | None, dims: Dims
) -> Posting:
    """A tip, owed to the provider until their statement pays it."""
    owed = Dims(dims.customer_id, dims.location_id, provider_id)
    return Posting(
        "tip",
        "Tip for the provider",
        legs(
            leg(account_key, debit=amount, dims=dims), leg("tips_payable", credit=amount, dims=owed)
        ),
    )


def drawer_difference(*, difference: Decimal, location_id: UUID | None) -> Posting:
    """The till counted against what it should hold: over is a gain, short a loss."""
    dims = Dims(location_id=location_id)
    return Posting(
        "closed",
        "Cash drawer over" if difference > 0 else "Cash drawer short",
        legs(
            signed("cash", difference, dims=dims), signed("cash_over_short", -difference, dims=dims)
        ),
    )


def drawer_movement(
    *, kind: str, amount: Decimal, account_id: UUID | None, location_id: UUID | None
) -> Posting:
    """Cash moved in or out of the till other than by a sale.

    A drop to the bank moves money between the business's own accounts, so it
    is no cash flow at all. A paid-out is an expense, posted to the account the
    person chose; a pay-in comes from that account, the owner's capital unless
    another is chosen.
    """
    dims = Dims(location_id=location_id)
    if kind == "drop_to_bank":
        return Posting(
            "drop_to_bank",
            "Cash taken to the bank",
            legs(leg("bank", debit=amount, dims=dims), leg("cash", credit=amount, dims=dims)),
            CashFlowActivity.NONE,
        )
    counter = (
        Leg(
            account_id=account_id,
            debit=to_fils(amount) if kind == "paid_out" else ZERO,
            credit=to_fils(amount) if kind == "pay_in" else ZERO,
            location_id=location_id,
        )
        if account_id
        else leg(
            "other_expenses" if kind == "paid_out" else "owner_capital",
            debit=amount if kind == "paid_out" else ZERO,
            credit=amount if kind == "pay_in" else ZERO,
            dims=dims,
        )
    )
    cash = (
        leg("cash", credit=amount, dims=dims)
        if kind == "paid_out"
        else leg("cash", debit=amount, dims=dims)
    )
    return Posting(
        kind,
        "Paid out of the till" if kind == "paid_out" else "Paid into the till",
        legs(counter, cash),
        CashFlowActivity.OPERATING if kind == "paid_out" else CashFlowActivity.FINANCING,
    )


# --- what the salon spends --------------------------------------------------------


def _account_leg(
    account_id: UUID,
    *,
    debit: Decimal = ZERO,
    credit: Decimal = ZERO,
    tax: TaxRole | None = None,
    dims: Dims = NO_DIMS,
    memo: str | None = None,
) -> Leg:
    return Leg(
        account_id=account_id,
        debit=to_fils(debit),
        credit=to_fils(credit),
        memo=memo,
        location_id=dims.location_id,
        supplier_id=dims.supplier_id,
        tax_code=TaxCode.STANDARD if tax else None,
        tax_role=tax,
    )


def expense_recorded(
    *,
    account_id: UUID,
    cost: Decimal,
    vat: Decimal,
    reclaimable: bool,
    paid_from_account_id: UUID | None,
    dims: Dims,
    memo: str,
    activity: CashFlowActivity,
) -> Posting:
    """An expense: its cost to the account it belongs in, reclaimable VAT to
    input VAT (1200), and paid from cash or the bank, or owed to the supplier."""
    total = cost + (vat if reclaimable else ZERO)
    paid = (
        _account_leg(paid_from_account_id, credit=total, dims=dims)
        if paid_from_account_id
        else leg("payables", credit=total, dims=dims)
    )
    return Posting(
        "recorded",
        memo,
        legs(
            _account_leg(account_id, debit=cost, tax=BASE if reclaimable else None, dims=dims),
            leg("input_vat", debit=vat, tax=TAX, dims=dims) if reclaimable else None,
            paid,
        ),
        activity if paid_from_account_id else CashFlowActivity.NONE,
    )


def expense_paid(
    *, amount: Decimal, paid_from_account_id: UUID, dims: Dims, activity: CashFlowActivity
) -> Posting:
    """A bill paid: what was owed to the supplier (2100), out of cash or the bank."""
    return Posting(
        "paid",
        "Bill paid",
        legs(
            leg("payables", debit=amount, dims=dims),
            _account_leg(paid_from_account_id, credit=amount, dims=dims),
        ),
        activity,
    )


# --- VAT ------------------------------------------------------------------------------


def vat_return_filed(
    *, output_vat: Decimal, input_vat: Decimal, credit_used: Decimal, payable: Decimal
) -> Posting:
    """A filed return: the period's output and input VAT cleared into what is
    owed to ZATCA (2220), or into a credit refundable from it (1210)."""
    refundable = max(input_vat - output_vat, ZERO)
    return Posting(
        "filed",
        "VAT return filed",
        legs(
            signed("output_vat", output_vat),
            signed("input_vat", -input_vat),
            leg("vat_refundable", credit=credit_used),
            leg("vat_payable", credit=payable),
            leg("vat_refundable", debit=refundable),
        ),
        CashFlowActivity.NONE,
    )


def vat_paid(*, amount: Decimal, paid_from_account_id: UUID) -> Posting:
    return Posting(
        "paid",
        "VAT paid to ZATCA",
        legs(leg("vat_payable", debit=amount), _account_leg(paid_from_account_id, credit=amount)),
    )


# --- providers -------------------------------------------------------------------------


def provider_commission(*, amount: Decimal, provider_id: UUID, dims: Dims) -> Posting:
    """A provider's share of a sale (positive) or of its credit note (negative)."""
    owed = Dims(dims.customer_id, dims.location_id, provider_id)
    return Posting(
        "commission",
        "Provider commission",
        legs(
            signed("provider_commissions", amount, dims=owed),
            signed("commissions_payable", -amount, dims=owed),
        ),
        CashFlowActivity.NONE,
    )


def provider_paid(
    *, commission: Decimal, tips: Decimal, provider_id: UUID, paid_from_account_id: UUID
) -> Posting:
    """Commission and tips handed to a provider."""
    owed = Dims(provider_id=provider_id)
    return Posting(
        "paid",
        "Paid to provider",
        legs(
            signed("commissions_payable", commission, dims=owed),
            leg("tips_payable", debit=tips, dims=owed),
            _account_leg(paid_from_account_id, credit=commission + tips),
        ),
    )


__all__ = [
    "BASE",
    "NO_DIMS",
    "TAX",
    "Dims",
    "Posting",
    "credit_note_issued",
    "deposit_applied",
    "drawer_difference",
    "drawer_movement",
    "expense_paid",
    "expense_recorded",
    "leg",
    "legs",
    "months_covered",
    "nuvyra_invoice",
    "nuvyra_invoice_paid",
    "nuvyra_payout",
    "online_deposit_refunded",
    "online_payment_captured",
    "payment_received",
    "provider_commission",
    "provider_paid",
    "refund_paid",
    "sale_issued",
    "signed",
    "subscription_paid",
    "tip_received",
    "vat_paid",
    "vat_return_filed",
]
