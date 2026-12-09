"""billing · APPLICATION layer — use cases.

Layer rule: domain, repository, events, integrations, and other modules'
*services*. Must not import fastapi or another module's models/repository.

Services flush, never commit. The router (or the worker job) owns the
transaction boundary.

The billing cycle, docs/11 section 7, is implemented across three entry points:

    booking completes  ->  accrue_for_booking       (event handler)
    payment refunded   ->  reverse_for_booking      (event handler)
    1st of the month   ->  close_period             (ARQ cron)
    daily              ->  settle_payout            (ARQ cron)
    dunning schedule   ->  advance_dunning          (ARQ cron)
"""

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from app.core.events import publish_event
from app.core.values import Money
from app.integrations.payments.moyasar import (
    MIN_INVOICE_AMOUNT_MINOR,
    NotConfiguredPaymentGateway,
    PaymentGateway,
)
from app.modules.billing.domain import (
    PLANS,
    TRIAL_DAYS,
    BillingPeriod,
    CheckoutStatus,
    CommissionClass,
    CommissionLine,
    CommissionLineStatus,
    Invoice,
    Payout,
    Plan,
    PlanFeatureRequiredError,
    PlanTier,
    Subscription,
    SubscriptionCheckout,
    SubscriptionRequiredError,
    SubscriptionStatus,
    build_commission_line,
    build_payout,
    build_reversal,
    checkout_for,
    percentage_of,
    to_fils,
)
from app.modules.billing.events import (
    CommissionAccrued,
    CommissionReversed,
    InvoiceIssued,
    InvoiceOverdue,
    InvoicePaid,
    PayoutSettled,
    PlanChanged,
    SubscriptionActivated,
    SubscriptionCancelled,
    SubscriptionCheckoutPaid,
    SubscriptionLocked,
    SubscriptionTrialStarted,
)
from app.modules.billing.exceptions import (
    CheckoutNotFoundError,
    InvoiceNotFoundError,
    PayoutNotFoundError,
    SubscriptionAlreadyExistsError,
    SubscriptionNotAwaitingPaymentError,
    SubscriptionNotFoundError,
)
from app.modules.billing.repository import (
    CommissionLineRepository,
    FirstBookingRepository,
    InvoiceRepository,
    PayoutRepository,
    SubscriptionCheckoutRepository,
    SubscriptionRepository,
    UnscopedInvoiceRepository,
)
from app.modules.payment.domain import (
    CheckoutAmountTooSmallError,
    PaymentAmountMismatchError,
    PaymentCheckoutMismatchError,
    assert_return_url_allowed,
    paid_amount_matches,
    to_minor_units,
    with_query,
)
from app.modules.payment.service import PaymentFormConfig

logger = logging.getLogger(__name__)

#: docs/11 section 7 step 5: "retry on days 3, 7, 14". Day 21 hides the
#: marketplace listing (step 6) and nothing else.
DUNNING_RETRY_DAYS = (3, 7, 14)
LISTING_HIDDEN_AFTER_DAYS = 21

#: How long after issue an invoice is due. Dunning days are measured from here.
INVOICE_DUE_DAYS = 7

#: Moyasar statuses: money arrived, an attempt failed, a checkout can no longer
#: be paid. The same readings `payment.service` uses for a booking's deposit.
_PAID_STATUSES = frozenset({"paid", "captured"})
_FAILED_STATUSES = frozenset({"failed", "voided"})
_CLOSED_CHECKOUT_STATUSES = frozenset({"expired", "canceled", "voided", "failed"})


@dataclass(frozen=True)
class CheckoutStart:
    """A checkout, and how the owner pays it: Moyasar's Payment Form embedded in
    Nuvyra's own page (`form`, with a publishable key configured), else
    Moyasar's hosted page (`redirect_url`)."""

    checkout: SubscriptionCheckout
    redirect_url: str | None
    form: PaymentFormConfig | None = None


class BillingService:
    def __init__(
        self,
        *,
        subscriptions: SubscriptionRepository,
        lines: CommissionLineRepository,
        invoices: InvoiceRepository,
        first_bookings: FirstBookingRepository,
        payouts: PayoutRepository,
        tenant_id: UUID,
        checkouts: SubscriptionCheckoutRepository | None = None,
        gateway: PaymentGateway | None = None,
        public_app_url: str = "",
        checkout_ttl_minutes: int = 30,
        publishable_key: str | None = None,
        apple_pay_label: str | None = None,
    ) -> None:
        self.subscriptions = subscriptions
        self.lines = lines
        self.invoices = invoices
        self.first_bookings = first_bookings
        self.payouts = payouts
        self.tenant_id = tenant_id
        self.checkouts = checkouts or SubscriptionCheckoutRepository(
            subscriptions.session, tenant_id
        )
        self.gateway: PaymentGateway = gateway or NotConfiguredPaymentGateway()
        self.public_app_url = public_app_url
        self.checkout_ttl_minutes = checkout_ttl_minutes
        self.publishable_key = publishable_key
        self.apple_pay_label = apple_pay_label

    @property
    def session(self):
        return self.subscriptions.session

    # --- plans ------------------------------------------------------------

    def plans(self) -> list[Plan]:
        """The published price list (docs/11 section 2)."""
        return [PLANS[tier] for tier in PlanTier]

    # --- subscriptions ----------------------------------------------------

    async def get_subscription(self, business_id: UUID) -> Subscription:
        subscription = await self.subscriptions.get_for_business(business_id)
        if subscription is None:
            raise SubscriptionNotFoundError(business_id)
        return subscription

    async def find_subscription(self, business_id: UUID) -> Subscription | None:
        """The business's subscription, or None if it never chose a plan."""
        return await self.subscriptions.get_for_business(business_id)

    async def subscription_or_default(self, business_id: UUID) -> Subscription:
        """The subscription, or a notional unpaid Solo one.

        A business that never chose a plan has nothing to use until it does
        (choosing one starts its trial): the default is locked, and costs
        nothing. Returning a default rather than raising means commission
        accrual still works for a salon that took bookings before billing
        existed.
        """
        subscription = await self.subscriptions.get_for_business(business_id)
        if subscription is not None:
            return subscription

        today = datetime.now(UTC).date()
        period = BillingPeriod.month_containing(today)
        return Subscription(
            id=uuid4(),
            tenant_id=self.tenant_id,
            business_id=business_id,
            tier=PlanTier.SOLO,
            status=SubscriptionStatus.PENDING_PAYMENT,
            current_period_start=period.period_start,
            current_period_end=period.period_end,
        )

    async def require_feature(self, business_id: UUID, feature: str) -> Plan:
        """The business's plan, provided it includes `feature` (docs/11 section 2).

        A locked business (no plan, a trial run out, an unpaid or lapsed plan)
        has no features at all: 402 `subscription_required`.
        """
        subscription = await self.require_unlocked(business_id)
        plan = subscription.plan
        if feature not in plan.included_features:
            raise PlanFeatureRequiredError(feature, plan.tier)
        return plan

    async def require_unlocked(self, business_id: UUID) -> Subscription:
        """The subscription, provided the business may use Nuvyra today: on a
        paid plan, or within its trial week. Else 402 `subscription_required`."""
        subscription = await self.subscription_or_default(business_id)
        if subscription.locked_on(datetime.now(UTC).date()):
            raise SubscriptionRequiredError()
        return subscription

    async def require_ai(self, business_id: UUID, *, spends_trial: bool) -> Subscription:
        """Before the model runs: may this business's assistant answer?

        Locked: 402 `subscription_required`. With `spends_trial` (the owner's
        own agents), a trial that has used its `TRIAL_AI_MESSAGES` answers 402
        `trial_ai_limit_reached`. Nothing is counted here: `use_ai_message`
        does that once a model has actually answered.
        """
        subscription = await self.require_unlocked(business_id)
        if spends_trial:
            subscription.require_trial_ai_message()
        return subscription

    async def use_ai_message(self, business_id: UUID) -> None:
        """Counts one answered AI message against a trial's allowance.

        After the turn, so a refused, busy or unanswered turn costs nothing.
        Never refuses: the answer is already given, and a turn that raced
        another to the last message is let through rather than thrown away.
        """
        subscription = await self.subscription_or_default(business_id)
        if not subscription.trialing or subscription.trial_ai_messages_left == 0:
            return
        subscription.use_trial_ai_message()
        await self.subscriptions.save(subscription)

    async def expire_trial(self, business_id: UUID, *, now: datetime | None = None) -> bool:
        """Locks a business whose trial ran out unpaid. Returns whether it did.

        Idempotent: a paid, still-running or already-locked subscription is
        left alone, so a re-run of the cron changes nothing.
        """
        today = (now or datetime.now(UTC)).date()
        subscription = await self.subscriptions.get_for_business(business_id)
        if subscription is None or not subscription.trial_over_on(today):
            return False
        subscription.lock()
        saved = await self.subscriptions.save(subscription)
        await publish_event(
            self.session,
            SubscriptionLocked(
                tenant_id=self.tenant_id,
                subscription_id=saved.id,
                business_id=business_id,
                tier=str(saved.tier),
            ),
        )
        return True

    async def subscribe(
        self,
        *,
        business_id: UUID,
        tier: PlanTier = PlanTier.SOLO,
        seats: int = 1,
        locations: int = 1,
        annual: bool = False,
        now: datetime | None = None,
    ) -> Subscription:
        """Chooses a plan, starting its free week (`TRIAL_DAYS`).

        One subscription per business, so one trial per business: changing
        plan later keeps the trial's end date.
        """
        now = now or datetime.now(UTC)
        if await self.subscriptions.get_for_business(business_id) is not None:
            raise SubscriptionAlreadyExistsError(business_id)

        period = BillingPeriod.month_containing(now.date())
        subscription = Subscription(
            id=uuid4(),
            tenant_id=self.tenant_id,
            business_id=business_id,
            tier=tier,
            # Every plan starts with its free week; paying for it
            # (`start_checkout`) at any point activates it.
            status=SubscriptionStatus.TRIALING,
            current_period_start=period.period_start,
            current_period_end=period.period_end,
            seats=seats,
            locations=locations,
            annual=annual,
            trial_ends_at=now.date() + timedelta(days=TRIAL_DAYS),
        )
        # Validates seats/locations against the tier before anything is stored.
        subscription.change_plan(tier, annual=annual)
        saved = await self.subscriptions.add_subscription(subscription)

        # The listing goes up for the trial (`app/worker/handlers.py`).
        await publish_event(
            self.session,
            SubscriptionTrialStarted(
                tenant_id=self.tenant_id,
                subscription_id=saved.id,
                business_id=business_id,
                tier=str(saved.tier),
            ),
        )
        return saved

    async def change_plan(
        self, business_id: UUID, *, tier: PlanTier, annual: bool = False
    ) -> Subscription:
        subscription = await self.get_subscription(business_id)
        previous = subscription.tier
        # Raises DowngradeBelowUsageError if the footprint does not fit.
        subscription.change_plan(tier, annual=annual)
        saved = await self.subscriptions.save(subscription)

        await publish_event(
            self.session,
            PlanChanged(
                tenant_id=self.tenant_id,
                subscription_id=saved.id,
                business_id=business_id,
                previous_tier=str(previous),
                tier=str(saved.tier),
            ),
        )
        return saved

    async def cancel_subscription(
        self, business_id: UUID, *, at_period_end: bool = True, now: datetime | None = None
    ) -> Subscription:
        subscription = await self.get_subscription(business_id)
        subscription.cancel(at_period_end=at_period_end, now=now or datetime.now(UTC))
        saved = await self.subscriptions.save(subscription)

        await publish_event(
            self.session,
            SubscriptionCancelled(
                tenant_id=self.tenant_id,
                subscription_id=saved.id,
                business_id=business_id,
                access_until=saved.current_period_end if at_period_end else None,
            ),
        )
        return saved

    # --- paying for a plan ---------------------------------------------------

    async def start_checkout(
        self, business_id: UUID, *, return_url: str, now: datetime | None = None
    ) -> CheckoutStart:
        """Opens a Moyasar invoice to pay for the chosen plan.

        Paid in the embedded Payment Form when a publishable key is set, else on
        Moyasar's hosted page; either way the invoice fixes the amount.

        Only for a subscription waiting on payment. The owner comes back to
        `return_url` with `?checkout=<id>`, and that page calls `sync_checkout`;
        the webhook does the same thing independently.
        """
        assert_return_url_allowed(return_url, app_url=self.public_app_url)
        now = now or datetime.now(UTC)
        subscription = await self.get_subscription(business_id)
        if not subscription.awaiting_payment:
            raise SubscriptionNotAwaitingPaymentError()

        checkout = checkout_for(subscription, today=now.date(), checkout_id=uuid4())
        amount_minor = to_minor_units(checkout.total)
        if amount_minor < MIN_INVOICE_AMOUNT_MINOR:
            raise CheckoutAmountTooSmallError(checkout.total)
        checkout = await self.checkouts.add_checkout(checkout)

        landing = with_query(return_url, checkout=str(checkout.id))
        description = f"Nuvyra {checkout.tier} plan" + (" (annual)" if checkout.annual else "")
        invoice = await self.gateway.create_invoice(
            amount_minor=amount_minor,
            currency=checkout.total.currency,
            description=description,
            success_url=landing,
            back_url=landing,
            expired_at=now + timedelta(minutes=self.checkout_ttl_minutes),
            metadata={
                "purpose": "subscription",
                "tenant_id": str(self.tenant_id),
                "business_id": str(business_id),
                "checkout_id": str(checkout.id),
            },
        )
        form: PaymentFormConfig | None = None
        if invoice.get("id"):
            invoice_id = str(invoice["id"])
            checkout.gateway_invoice_id = invoice_id
            checkout = await self.checkouts.save(checkout)
            if self.publishable_key:
                form = PaymentFormConfig(
                    publishable_api_key=self.publishable_key,
                    invoice_id=invoice_id,
                    amount=amount_minor,
                    currency=checkout.total.currency,
                    description=description,
                    callback_url=landing,
                    apple_pay_label=self.apple_pay_label,
                )
        return CheckoutStart(checkout=checkout, redirect_url=invoice.get("url"), form=form)

    async def get_checkout(self, checkout_id: UUID) -> SubscriptionCheckout:
        checkout = await self.checkouts.get_checkout(checkout_id)
        if checkout is None:
            raise CheckoutNotFoundError(checkout_id)
        return checkout

    async def sync_checkout(self, checkout_id: UUID) -> SubscriptionCheckout:
        """Asks Moyasar how a checkout went, on the owner's return from it.

        The redirect proves nothing (anyone can type the URL), so this reads
        Moyasar's own record and checks it before activating anything. Safe to
        call any number of times.
        """
        checkout = await self.get_checkout(checkout_id)
        if checkout.status is not CheckoutStatus.PENDING or not checkout.gateway_invoice_id:
            return checkout
        invoice = await self.gateway.fetch_invoice(checkout.gateway_invoice_id)
        paid = next(
            (
                attempt
                for attempt in invoice.get("payments") or []
                if str(attempt.get("status") or "").lower() in _PAID_STATUSES
            ),
            None,
        )
        if paid is not None and paid.get("id"):
            # The payment itself, not the invoice's summary of it, is what the
            # amount is checked against.
            remote = await self.gateway.fetch_payment(str(paid["id"]))
            return await self._apply_remote_payment(checkout, remote)
        status = str(invoice.get("status") or "").lower()
        if status in _CLOSED_CHECKOUT_STATUSES:
            checkout.mark_failed(code=f"checkout_{status}")
            return await self.checkouts.save(checkout)
        return checkout

    async def apply_gateway_payment(
        self, *, gateway_payment_id: str, gateway_invoice_id: str, gateway_status: str
    ) -> SubscriptionCheckout | None:
        """The webhook's half: applies Moyasar's own record of a payment on a
        checkout. Returns None when no checkout here opened that invoice."""
        checkout = await self.checkouts.find_by_gateway_invoice(gateway_invoice_id)
        if checkout is None:
            return None
        if gateway_status.lower() not in _PAID_STATUSES | _FAILED_STATUSES:
            return checkout
        remote = await self.gateway.fetch_payment(gateway_payment_id)
        return await self._apply_remote_payment(checkout, remote)

    async def _apply_remote_payment(
        self, checkout: SubscriptionCheckout, remote: dict[str, Any], *, now: datetime | None = None
    ) -> SubscriptionCheckout:
        """The single place a Moyasar payment becomes a paid plan."""
        if checkout.status is CheckoutStatus.PAID:
            return checkout
        actual = str(remote.get("status") or "").lower()
        if actual in _PAID_STATUSES:
            if str(remote.get("invoice_id") or "") != checkout.gateway_invoice_id:
                raise PaymentCheckoutMismatchError(
                    expected_invoice_id=checkout.gateway_invoice_id or "",
                    invoice_id=remote.get("invoice_id"),
                )
            amount_minor, currency = remote.get("amount"), remote.get("currency")
            if not paid_amount_matches(
                checkout.total, amount_minor=amount_minor, currency=currency
            ):
                raise PaymentAmountMismatchError(
                    expected=checkout.total, amount_minor=amount_minor, currency=currency
                )
            now = now or datetime.now(UTC)
            checkout.mark_paid(now=now, gateway_payment_id=str(remote.get("id") or "") or None)
            saved = await self.checkouts.save(checkout)
            await self._activate_paid_plan(saved)
            await publish_event(
                self.session,
                SubscriptionCheckoutPaid(
                    tenant_id=self.tenant_id,
                    checkout_id=saved.id,
                    business_id=saved.business_id,
                    net_amount=str(saved.net.amount),
                    vat_amount=str(saved.vat.amount),
                    currency=saved.net.currency,
                    covers_from=saved.covers_from,
                    covers_until=saved.covers_until,
                    paid_at=saved.paid_at or now,
                ),
            )
            return saved
        if actual in _FAILED_STATUSES and checkout.gateway_invoice_id:
            # A declined card is not a failed checkout: the owner may still be
            # on Moyasar's page trying another. Only a closed one has failed.
            invoice = await self.gateway.fetch_invoice(checkout.gateway_invoice_id)
            status = str(invoice.get("status") or "").lower()
            if status in _CLOSED_CHECKOUT_STATUSES:
                checkout.mark_failed(code=f"checkout_{status}")
                return await self.checkouts.save(checkout)
        return checkout

    async def _activate_paid_plan(self, checkout: SubscriptionCheckout) -> None:
        subscription = await self.get_subscription(checkout.business_id)
        # The plan paid for is the plan that applies, even if the owner picked
        # another while this checkout was open.
        subscription.tier = checkout.tier
        subscription.annual = checkout.annual
        subscription.activate()
        subscription.current_period_start = checkout.covers_from
        subscription.current_period_end = checkout.covers_until
        saved = await self.subscriptions.save(subscription)
        await publish_event(
            self.session,
            SubscriptionActivated(
                tenant_id=self.tenant_id,
                subscription_id=saved.id,
                business_id=saved.business_id,
                tier=str(saved.tier),
            ),
        )

    # --- commission -------------------------------------------------------

    async def accrue_for_booking(
        self,
        *,
        booking_id: UUID,
        business_id: UUID,
        customer_id: UUID,
        source: str,
        price: Money,
        completed: bool = True,
        discount: Money | None = None,
        now: datetime | None = None,
    ) -> CommissionLine | None:
        """Records what this booking is worth in commission.

        `discount` is what the salon took off at the counter: commission is on
        the price net of it (docs/11 section 3 rule 7).

        Called from the `BookingCompleted` handler. Returns None when a line
        already exists — the outbox delivers at-least-once, and billing a salon
        twice for one appointment is the worst bug this module could have.

        The ordering here is deliberate and load-bearing:

          1. Look for an existing accrual. Idempotency first.
          2. Attempt the first-booking claim. This is a write, and the database
             decides who wins — see `FirstBookingRepository.claim_first_booking`.
          3. Classify and rate using the plan **in force right now**, which is
             what docs/11 section 5 means by "the plan in force at booking
             completion".

        Step 2 only runs for a marketplace booking. Claiming for a direct
        booking would burn the customer's one chargeable slot on a booking that
        was never billable, and Nuvyra could then never charge for the
        introduction it later actually makes.
        """
        now = now or datetime.now(UTC)

        existing = await self.lines.find_accrual_for_booking(booking_id)
        if existing is not None:
            logger.debug("commission_already_accrued", extra={"booking_id": str(booking_id)})
            return None

        subscription = await self.subscription_or_default(business_id)

        is_first = False
        if completed and source == "marketplace":
            is_first = await self.first_bookings.claim_first_booking(
                business_id=business_id,
                customer_id=customer_id,
                booking_id=booking_id,
                source=source,
                now=now,
            )

        line = build_commission_line(
            id=uuid4(),
            tenant_id=self.tenant_id,
            business_id=business_id,
            booking_id=booking_id,
            customer_id=customer_id,
            source=source,
            plan=subscription.plan,
            service_price_gross=price,
            is_first_booking_with_business=is_first,
            completed=completed,
            discount=discount,
            now=now,
        )
        saved = await self.lines.add_line(line)

        await publish_event(
            self.session,
            CommissionAccrued(
                tenant_id=self.tenant_id,
                line_id=saved.id,
                business_id=business_id,
                booking_id=booking_id,
                commission_class=str(saved.commission_class),
                amount=str(saved.amount.amount),
                currency=saved.amount.currency,
            ),
        )
        return saved

    async def reverse_for_booking(
        self, *, booking_id: UUID, now: datetime | None = None
    ) -> CommissionLine | None:
        """Writes the offsetting line a refund requires (section 3 rule 6).

        Idempotent: a second refund webhook for the same booking finds the
        original already flagged `reversed` and does nothing.
        """
        now = now or datetime.now(UTC)

        original = await self.lines.find_accrual_for_booking(booking_id)
        if original is None or original.reversed:
            return None

        reversal = build_reversal(original, id=uuid4(), now=now)
        saved = await self.lines.add_line(reversal)
        await self.lines.mark_reversed(original.id)

        # Give the "new customer" claim back. A refunded first booking must not
        # spend the one chance Nuvyra has to bill this introduction.
        if original.commission_class is CommissionClass.NEW_MARKETPLACE:
            await self.first_bookings.release(
                business_id=original.business_id,
                customer_id=original.customer_id,
                booking_id=booking_id,
            )

        await publish_event(
            self.session,
            CommissionReversed(
                tenant_id=self.tenant_id,
                line_id=saved.id,
                reverses_line_id=original.id,
                business_id=original.business_id,
                booking_id=booking_id,
                amount=str(saved.amount.amount),
                currency=saved.amount.currency,
            ),
        )
        return saved

    async def list_commission_lines(
        self, business_id: UUID, *, limit: int = 50, offset: int = 0
    ) -> list[CommissionLine]:
        del limit, offset  # the invoice view is the paginated one
        return await self.lines.list_open_for_business(business_id, until=datetime.now(UTC))

    # --- invoicing --------------------------------------------------------

    async def close_period(
        self,
        *,
        business_id: UUID,
        period: BillingPeriod | None = None,
        processing_base: Money | None = None,
        now: datetime | None = None,
    ) -> Invoice:
        """Closes a month into one invoice (docs/11 section 7 step 3).

        Idempotent per `(business_id, period)`, as section 10 requires: a close
        that runs twice — a retried cron, two workers, a manual re-run — returns
        the invoice it already issued rather than issuing a second one. The
        UNIQUE index on `(business_id, period_start)` is the backstop if two
        run concurrently.

        On `processing_base`, and why the cron leaves it None
        ----------------------------------------------------
        docs/11 is in two minds about the 2.5% processing fee. Section 1 puts
        it in the monthly bill; section 8 deducts it from each day's payout.
        Charging it in both places would bill every prepaid booking twice, so
        exactly one of them has to own it, and section 8 does: it is the more
        specific rule, it is the one the salon sees on the settlement it
        actually receives, and netting at payout means Nuvyra never has to invoice
        for money it already holds.

        So `settle_daily_payouts` deducts the fee and the monthly close does
        not — the cron never passes `processing_base`, and invoices show 0.00
        processing. The parameter stays for the case section 8 does not cover:
        a business taking online payment through a gateway Nuvyra does not settle,
        where there is no payout to net against and the fee has to be invoiced.
        Nothing calls it that way today.
        """
        now = now or datetime.now(UTC)
        period = period or BillingPeriod.previous_month(now.date())

        existing = await self.invoices.find_for_period(business_id, period)
        if existing is not None:
            return existing

        subscription = await self.subscription_or_default(business_id)
        open_lines = await self.lines.list_open_for_business(
            business_id, until=datetime.combine(period.period_end, datetime.min.time(), tzinfo=UTC)
        )

        # Net of accruals and reversals. Can be negative — a month spent
        # refunding last month's bookings owes less than nothing.
        commission_net = sum((line.signed_amount for line in open_lines), Decimal("0.00"))

        currency = subscription.plan.currency
        processing = (
            percentage_of(processing_base, subscription.plan.processing_fee_pct)
            if processing_base is not None
            else Money(amount=Decimal("0.00"), currency=currency)
        )

        invoice = Invoice(
            id=uuid4(),
            tenant_id=self.tenant_id,
            business_id=business_id,
            period=period,
            currency=currency,
        )
        # What this month's payouts already took (docs/11 section 8). Listed on
        # the invoice so VAT is charged on it and the salon holds a tax invoice
        # for it, then deducted, so it is never collected twice.
        payouts = await self.payouts.list_for_period(business_id, period)
        settled_commission = sum(
            (
                p.commission_netted.amount
                - (p.commission_credited.amount if p.commission_credited else Decimal(0))
                for p in payouts
            ),
            Decimal("0.00"),
        )
        settled_processing = Money(
            amount=sum((p.processing_fee.amount for p in payouts), Decimal("0.00")),
            currency=currency,
        )
        netted_lines = await self.lines.list_netted_uninvoiced(
            business_id, payout_ids=[p.id for p in payouts]
        )

        previous = await self.invoices.latest_before(business_id, period.period_start)
        credit = Money(
            amount=previous.credit_carried_amount if previous else Decimal("0.00"),
            currency=currency,
        )

        # A month already paid for up front (`start_checkout`) is not charged again.
        prepaid = await self.checkouts.is_period_prepaid(business_id, period.period_start)
        invoice.set_charges(
            subscription=(
                Money(amount=Decimal("0.00"), currency=currency)
                if prepaid
                else subscription.subscription_amount()
            ),
            commission=commission_net,
            processing=processing,
            settled_commission=settled_commission,
            settled_processing=settled_processing,
            credit_available=credit,
        )
        invoice.issue(now=now, due_at=now + timedelta(days=INVOICE_DUE_DAYS))

        saved = await self.invoices.add_invoice(invoice)
        await self.lines.attach_to_invoice(
            [line.id for line in open_lines] + [line.id for line in netted_lines], saved.id
        )

        await publish_event(
            self.session,
            InvoiceIssued(
                tenant_id=self.tenant_id,
                invoice_id=saved.id,
                business_id=business_id,
                period_start=period.period_start,
                period_end=period.period_end,
                total_amount=str(saved.total_amount),
                currency=saved.currency,
            ),
        )
        return saved

    async def get_invoice(self, invoice_id: UUID) -> Invoice:
        invoice = await self.invoices.get_invoice(invoice_id)
        if invoice is None:
            raise InvoiceNotFoundError(invoice_id)
        return invoice

    async def list_invoices(
        self, business_id: UUID, *, limit: int = 20, offset: int = 0
    ) -> list[Invoice]:
        return await self.invoices.list_for_business(business_id, limit=limit, offset=offset)

    async def invoice_lines(self, invoice_id: UUID) -> list[CommissionLine]:
        return await self.lines.list_for_invoice(invoice_id)

    # --- ledger reads for analytics (docs/13 section 6.2) -----------------

    async def list_commission_lines_between(
        self, business_id: UUID, *, starts_at: datetime, ends_at: datetime, limit: int
    ) -> list[CommissionLine]:
        return await self.lines.list_accrued_between(
            business_id, starts_at=starts_at, ends_at=ends_at, limit=limit
        )

    async def list_invoices_between(
        self, business_id: UUID, *, date_from: date, date_to: date, limit: int
    ) -> list[Invoice]:
        return await self.invoices.list_between(
            business_id, date_from=date_from, date_to=date_to, limit=limit
        )

    async def list_payouts_between(
        self, business_id: UUID, *, date_from: date, date_to: date, limit: int
    ) -> list[Payout]:
        return await self.payouts.list_between(
            business_id, date_from=date_from, date_to=date_to, limit=limit
        )

    async def mark_invoice_paid(self, invoice_id: UUID, *, now: datetime | None = None) -> Invoice:
        """Collection succeeded (docs/11 section 7 step 4).

        Also restores the marketplace listing — the listing is hidden by
        non-payment and nothing else, so payment is the only thing that should
        bring it back.
        """
        now = now or datetime.now(UTC)
        invoice = await self.get_invoice(invoice_id)
        invoice.mark_paid(now=now)
        saved = await self.invoices.save(invoice)

        subscription = await self.subscriptions.get_for_business(invoice.business_id)
        if subscription is not None:
            subscription.activate()
            await self.subscriptions.save(subscription)

        await publish_event(
            self.session,
            InvoicePaid(
                tenant_id=self.tenant_id,
                invoice_id=saved.id,
                business_id=saved.business_id,
                total_amount=str(saved.total_amount),
                currency=saved.currency,
            ),
        )
        return saved

    async def advance_dunning(self, invoice_id: UUID, *, now: datetime | None = None) -> Invoice:
        """Moves an unpaid invoice along the retry schedule (section 7 step 5).

        Retries land on days 3, 7 and 14 after the due date, each publishing an
        `InvoiceOverdue` the notification module turns into a WhatsApp and email
        notice. At day 21 the marketplace listing is hidden.

        What this deliberately does NOT do is touch the calendar, the queue, or
        any existing booking. docs/11: "Non-payment removes Nuvyra's marketing,
        never the business's operations."
        """
        now = now or datetime.now(UTC)
        invoice = await self.get_invoice(invoice_id)

        if not invoice.is_payable or invoice.due_at is None:
            return invoice

        days_overdue = (now - invoice.due_at).days
        if days_overdue < DUNNING_RETRY_DAYS[0]:
            return invoice

        invoice.mark_overdue()
        invoice.record_dunning_attempt()
        saved = await self.invoices.save(invoice)

        listing_hidden = False
        subscription = await self.subscriptions.get_for_business(invoice.business_id)
        if subscription is not None:
            subscription.mark_past_due()
            if days_overdue >= LISTING_HIDDEN_AFTER_DAYS:
                subscription.hide_marketplace_listing()
                listing_hidden = True
            await self.subscriptions.save(subscription)

        await publish_event(
            self.session,
            InvoiceOverdue(
                tenant_id=self.tenant_id,
                invoice_id=saved.id,
                business_id=saved.business_id,
                attempt=saved.dunning_attempts,
                listing_hidden=listing_hidden,
            ),
        )
        return saved

    # --- payouts ----------------------------------------------------------

    async def settle_payout(
        self,
        *,
        business_id: UUID,
        payout_date: date,
        collected: Money,
        booking_ids: list[UUID],
        refunded: Money | None = None,
        refund_ids: list[UUID] | None = None,
        now: datetime | None = None,
    ) -> Payout | None:
        """One day's settlement (docs/11 section 8).

            payout = collected (gross) - 2.5% processing - commission due
                     + commission credited - refunds made today - shortfall carried in

        Commission is netted here rather than invoiced when a prepayment
        exists, which is the section's rule. Each line is collected exactly
        once: this marks the lines it nets, the monthly close skips them, and a
        line the close already invoiced is never netted.

        A refund made after the money was paid out is clawed back here, from
        the payout for the day it was made; a payout too small to cover it
        pays nothing and carries the rest forward. Idempotent per
        `(business_id, payout_date)`.
        """
        now = now or datetime.now(UTC)

        if await self.payouts.find_for_date(business_id, payout_date) is not None:
            return None

        subscription = await self.subscription_or_default(business_id)
        currency = collected.currency
        refunded = refunded or Money(amount=Decimal("0.00"), currency=currency)

        # Commission netted here is the commission on exactly the bookings this
        # payout settles — not the month's running total, which the monthly
        # invoice handles — and only what nothing has collected yet.
        to_net: list[CommissionLine] = []
        for booking_id in booking_ids:
            line = await self.lines.find_accrual_for_booking(booking_id)
            if (
                line is not None
                and line.is_billable
                and line.status is CommissionLineStatus.DRAFT
                and not line.is_netted
            ):
                to_net.append(line)
        due = sum((line.amount.amount for line in to_net), Decimal("0.00"))

        # Commission an earlier payout netted and a refund then reversed: the
        # salon paid it from its takings, so it is paid back the same way.
        to_credit = await self.lines.list_reversals_of_netted(business_id)
        credited = sum((line.amount.amount for line in to_credit), Decimal("0.00"))

        previous = await self.payouts.latest_before(business_id, payout_date)
        carried_in = previous.carried_out if previous is not None else Decimal("0.00")

        payout = build_payout(
            id=uuid4(),
            tenant_id=self.tenant_id,
            business_id=business_id,
            payout_date=payout_date,
            collected=collected,
            plan=subscription.plan,
            commission_due=Money(amount=to_fils(due), currency=currency),
            booking_ids=booking_ids,
            refunded=refunded,
            commission_credited=Money(amount=to_fils(credited), currency=currency),
            carried_in=Money(amount=to_fils(carried_in), currency=currency),
            refund_ids=refund_ids,
        )
        for line in to_net + to_credit:
            line.net_into_payout(payout.id)
        record = await self.payouts.add_payout(payout)
        await self.lines.mark_netted([line.id for line in to_net + to_credit], record.id)

        await publish_event(
            self.session,
            PayoutSettled(
                tenant_id=self.tenant_id,
                payout_id=record.id,
                business_id=business_id,
                payout_date=payout_date,
                net_amount=str(record.net_amount),
                currency=record.currency,
            ),
        )
        return payout

    async def get_payout(self, payout_id: UUID) -> Payout:
        payout = await self.payouts.get_payout(payout_id)
        if payout is None:
            raise PayoutNotFoundError(payout_id)
        return payout

    async def list_payouts(self, business_id: UUID, *, limit: int = 30, offset: int = 0):
        return await self.payouts.list_for_business(business_id, limit=limit, offset=offset)

    # --- read helpers for the billing agent (docs/10 section 10) ----------

    async def explain_commission_line(self, line_id: UUID) -> dict[str, str]:
        """Why this line cost what it cost.

        Shaped for `billing_agent`, which docs/10 section 10 requires to read
        plan and rate figures from here rather than recalling them. Every value
        is a string the agent can quote verbatim.
        """
        line = await self.lines.get_line(line_id)
        if line is None:
            from app.modules.billing.exceptions import CommissionLineNotFoundError

            raise CommissionLineNotFoundError(line_id)

        reasons = {
            CommissionClass.NEW_MARKETPLACE: (
                "Nuvyra introduced this customer through the marketplace and this was "
                "their first booking with you."
            ),
            CommissionClass.REPEAT: (
                "This customer had booked with you before, so the booking is free "
                "of commission — and every future booking by them will be too."
            ),
            CommissionClass.DIRECT: (
                "This booking came through your own channel, so no commission applies."
            ),
            CommissionClass.EXEMPT: (
                "This booking was cancelled, a no-show, or refunded, so no commission is due."
            ),
        }
        return {
            "commission_class": str(line.commission_class),
            "reason": reasons[line.commission_class],
            "source": line.source,
            "base_amount": str(line.base_amount.amount),
            "rate_pct": str(line.rate_pct),
            "amount": str(line.amount.amount),
            "currency": line.amount.currency,
            "reversed": str(line.reversed).lower(),
        }

    def plan_comparison(self) -> list[dict[str, str]]:
        """The price list, flattened for the billing agent to quote."""
        return [
            {
                "tier": str(plan.tier),
                "monthly_price": str(plan.monthly_price),
                "annual_price": str(plan.annual_price) if plan.annual_price else "",
                "currency": plan.currency,
                "new_client_commission_pct": str(plan.new_client_commission_pct),
                "repeat_commission_pct": str(plan.repeat_commission_pct),
                "processing_fee_pct": str(plan.processing_fee_pct),
                "priced_per_location": str(plan.priced_per_location).lower(),
            }
            for plan in self.plans()
        ]


__all__ = ["DUNNING_RETRY_DAYS", "LISTING_HIDDEN_AFTER_DAYS", "BillingService"]


class BillingSweeper:
    """What the billing cron jobs ask across every tenant.

    Only questions: each answer is then acted on per tenant, through
    `BillingService`, in that tenant's own scoped session.
    """

    def __init__(self, invoices: UnscopedInvoiceRepository) -> None:
        self.invoices = invoices

    async def list_expired_trials(self, today: date) -> list[tuple[UUID, UUID]]:
        """`(tenant_id, business_id)` for every trial whose free week is over;
        each is then locked in its own tenant's session (`expire_trial`)."""
        return await self.invoices.list_expired_trials(today)

    async def list_billable_subscriptions(self) -> list[tuple[UUID, UUID]]:
        """`(tenant_id, business_id)` for every subscription the monthly close bills."""
        return await self.invoices.list_active_subscription_ids()

    async def list_payable_before(self, moment: datetime) -> list[tuple[UUID, UUID]]:
        """`(invoice_id, tenant_id)` for every unpaid invoice due by `moment`."""
        found: list[tuple[UUID, UUID]] = []
        for invoice_id in await self.invoices.list_payable_before(moment):
            tenant_id = await self.invoices.tenant_of(invoice_id)
            if tenant_id is not None:
                found.append((invoice_id, tenant_id))
        return found
