"""Background jobs.

Two kinds of work run here, and they are here for the same reason: neither
belongs on a request path.

  - The OUTBOX DISPATCHER delivers domain events. A WhatsApp call inside a
    booking request would put a third party's latency on the customer's tap.
  - MAINTENANCE jobs sweep expired state — tickets, slot holds, idempotency
    keys — which nobody's request should ever pay for.

Everything is scheduled by cron rather than triggered, so a job that fails
simply runs again next tick.
"""

import json
import logging
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from arq import cron
from arq.connections import RedisSettings
from sqlalchemy import select

from app.core.config import get_settings
from app.core.idempotency import IdempotencyKey
from app.core.logging import configure_logging
from app.core.values import Money
from app.db.session import (
    bypass_tenant_scope,
    enforce_rls_role,
    get_engine,
    get_session_factory,
    set_tenant_scope,
)
from app.modules.notification.dependencies import (
    build_notification_service,
    build_notification_sweeper,
)
from app.modules.payment.dependencies import build_settlement_reader
from app.modules.payment.domain import CapturedPayment, SettledRefund
from app.worker.outbox import dispatch_pending_events

logger = logging.getLogger(__name__)

_settings = get_settings()


async def ping(ctx: dict) -> str:
    """Trivial task proving the worker is wired to Redis correctly."""
    return "pong"


async def dispatch_outbox(ctx: dict) -> dict[str, int]:
    """Delivers pending domain events.

    The most important job in this file: without it, every event ever published
    sits in `domain_events` unread and no customer is ever notified of
    anything.
    """
    return await dispatch_pending_events(limit=200)


async def deliver_pending_notifications(ctx: dict) -> int:
    """Sends every message whose time has come.

    This is the job that turns a written notification into a sent one, and for
    the whole life of the codebase it delivered nothing. It filtered
    `scheduled_for IS NOT NULL`, which only marketing messages held by quiet
    hours ever satisfied; every booking confirmation, queue call and payment
    receipt sat PENDING forever.

    `scheduled_for` now means "not before" and is always set, so one comparison
    covers all three populations: send-now, held by quiet hours, and waiting
    out a retry backoff.

    The claim query is cross-tenant (`NotificationSweeper.list_due`); each
    message is then delivered in its own tenant's scoped session.
    """
    now = datetime.now(UTC)
    session_factory = get_session_factory()
    sent = 0

    async with session_factory() as session:
        await bypass_tenant_scope(session)
        due = await build_notification_sweeper(session).list_due(now=now)

    for notification_id, tenant_id in due:
        try:
            async with session_factory() as session:
                # Load-bearing. `notifications` and `customers` are both under
                # FORCE RLS, and only the *read* session above bypassed it. A
                # write session with no scope set matches zero rows, so
                # `deliver` would raise NotificationNotFoundError on the first
                # record and take the whole sweep down with it.
                await set_tenant_scope(session, tenant_id)
                service = build_notification_service(session, tenant_id)
                await service.deliver(notification_id, now=now)
                await session.commit()
                sent += 1
        except Exception:
            # One salon's bad record must not stop every other salon being
            # notified — the same isolation `close_monthly_invoices` uses.
            logger.exception(
                "notification_delivery_failed",
                extra={
                    "notification_id": str(notification_id),
                    "tenant_id": str(tenant_id),
                },
            )

    if sent:
        logger.info("notifications_delivered", extra={"count": sent})
    return sent


async def expire_stale_tickets(ctx: dict) -> int:
    """Moves ACTIVE tickets past their expiry to EXPIRED.

    Cosmetic for security — `Ticket.is_redeemable` already refuses an expired
    ticket at scan time — but it keeps reception's screen honest rather than
    showing a wall of tickets that look valid and are not.
    """
    from app.modules.queue.dependencies import build_ticket_sweeper

    session_factory = get_session_factory()

    async with session_factory() as session:
        await bypass_tenant_scope(session)
        expired = await build_ticket_sweeper(session).expire_stale(now=datetime.now(UTC))
        await session.commit()

    if expired:
        logger.info("tickets_expired", extra={"count": expired})
    return expired


async def cancel_stale_queue_entries(ctx: dict) -> int:
    """Cancels queue entries that joined more than `QUEUE_ENTRY_MAX_AGE_HOURS`
    ago and were never served.

    Not cosmetic: the line is ordered by arrival, so a walk-in left waiting at
    closing time would otherwise be at the head of tomorrow's line.
    """
    from app.modules.queue.dependencies import build_queue_sweeper

    session_factory = get_session_factory()
    cutoff = datetime.now(UTC) - timedelta(hours=get_settings().queue_entry_max_age_hours)

    async with session_factory() as session:
        await bypass_tenant_scope(session)
        cancelled = await build_queue_sweeper(session).cancel_stale(joined_before=cutoff)
        await session.commit()

    if cancelled:
        logger.info("queue_entries_cancelled", extra={"count": cancelled})
    return cancelled


async def purge_expired_slot_holds(ctx: dict) -> int:
    """Deletes slot holds that expired more than a day ago.

    Expiry is by timestamp, so an expired hold already stops blocking
    availability the moment it lapses. This just stops the table growing
    forever, and keeps a day of history for "why did my slot disappear".
    """
    from app.modules.booking.dependencies import build_slot_hold_sweeper

    cutoff = datetime.now(UTC) - timedelta(days=1)
    session_factory = get_session_factory()

    async with session_factory() as session:
        await bypass_tenant_scope(session)
        purged = await build_slot_hold_sweeper(session).purge_expired_before(cutoff)
        await session.commit()

    return purged


async def purge_expired_idempotency_keys(ctx: dict) -> int:
    """Idempotency keys have a 24-hour TTL; this is what enforces it."""
    now = datetime.now(UTC)
    session_factory = get_session_factory()

    async with session_factory() as session:
        await bypass_tenant_scope(session)
        result = await session.execute(
            select(IdempotencyKey).where(IdempotencyKey.expires_at < now).limit(1000)
        )
        stale = list(result.scalars().all())
        for key in stale:
            await session.delete(key)
        await session.commit()

    return len(stale)


async def close_monthly_invoices(ctx: dict) -> int:
    """Issues one invoice per business for the month just ended.

    docs/11 section 7 step 3: "On the 1st of each month an ARQ worker closes
    the previous period and issues one Invoice per tenant."

    Idempotent twice over — `close_period` returns the existing invoice for a
    period already closed, and a UNIQUE index on (business_id, period_start)
    catches two workers racing. So a re-run, a retry, or a manual invocation
    costs nothing.

    Each business commits in its own transaction: one salon with corrupt data
    must not stop every other salon on the platform being invoiced.
    """
    from app.modules.billing.dependencies import build_billing_service, build_billing_sweeper
    from app.modules.billing.domain import BillingPeriod

    now = datetime.now(UTC)
    period = BillingPeriod.previous_month(now.date())
    session_factory = get_session_factory()

    async with session_factory() as session:
        await bypass_tenant_scope(session)
        targets = await build_billing_sweeper(session).list_billable_subscriptions()

    issued = 0
    for tenant_id, business_id in targets:
        try:
            async with session_factory() as session:
                await set_tenant_scope(session, tenant_id)
                billing = build_billing_service(session, tenant_id)
                await billing.close_period(business_id=business_id, period=period, now=now)
                await session.commit()
                issued += 1
        except Exception:
            logger.exception(
                "monthly_close_failed",
                extra={"tenant_id": str(tenant_id), "business_id": str(business_id)},
            )

    logger.info(
        "monthly_invoices_closed",
        extra={"count": issued, "period_start": period.period_start.isoformat()},
    )
    return issued


@dataclass
class _DayTakings:
    """What one business collected on one day, as the payout needs it."""

    currency: str
    collected: Decimal = Decimal("0.00")
    booking_ids: list[UUID] = field(default_factory=list)
    refunded: Decimal = Decimal("0.00")
    refund_ids: list[UUID] = field(default_factory=list)


def _group_takings(
    payments: Sequence[CapturedPayment],
    business_of: dict[UUID, UUID],
    refunds: Sequence[SettledRefund] = (),
) -> dict[UUID, _DayTakings]:
    """Turns a day of payments into one settlement per business.

    Pure, so the arithmetic that decides what a salon is paid can be tested
    without a database or a worker.

    Two rows get dropped rather than guessed at, both logged:

      - a payment whose booking is not in `business_of`. Either it belongs to
        another tenant or the booking is gone; paying somebody for it means
        guessing who.
      - a payment in a second currency for the same business. A payout row
        carries one currency, and silently adding halalas to fils would corrupt
        the figure the salon reconciles against.
    """
    takings: dict[UUID, _DayTakings] = {}
    for payment in payments:
        business_id = business_of.get(payment.booking_id)
        if business_id is None:
            logger.warning(
                "payout_booking_unresolved", extra={"booking_id": str(payment.booking_id)}
            )
            continue

        day = takings.setdefault(business_id, _DayTakings(currency=payment.currency))
        if payment.currency != day.currency:
            logger.warning(
                "payout_currency_mismatch",
                extra={
                    "business_id": str(business_id),
                    "expected": day.currency,
                    "found": payment.currency,
                },
            )
            continue

        day.collected += payment.collected
        day.booking_ids.append(payment.booking_id)

    # A refund is clawed back from the payout for the day it was made, even a
    # day with no captures of its own.
    for refund in refunds:
        business_id = business_of.get(refund.booking_id)
        if business_id is None:
            logger.warning(
                "payout_refund_booking_unresolved", extra={"refund_id": str(refund.refund_id)}
            )
            continue
        day = takings.setdefault(business_id, _DayTakings(currency=refund.currency))
        if refund.currency != day.currency:
            logger.warning(
                "payout_currency_mismatch",
                extra={
                    "business_id": str(business_id),
                    "expected": day.currency,
                    "found": refund.currency,
                },
            )
            continue
        day.refunded += refund.amount
        day.refund_ids.append(refund.refund_id)
    return takings


async def settle_daily_payouts(ctx: dict) -> int:
    """Pays each business yesterday's takings (docs/11 section 8).

        payout = captures (gross) - 2.5% processing - commission due
                 + commission credited - refunds made yesterday - shortfall carried in

    A refund is clawed back on the day it is made, so a business with a
    refund and no captures still gets a (possibly zero) payout row, which
    carries any shortfall to the next one.

    Runs on yesterday rather than today because a day is only settleable once
    it is over: a capture at 23:50 has to land in the same payout as one at
    09:00, and a job running against the current day would split them.

    04:00 rather than midnight for the same reason `close_monthly_invoices`
    runs at 02:00 — the refund and completion events from late last night need
    to have made it through the outbox first, so that a booking refunded at
    23:55 is not paid out at 00:01 and clawed back afterwards.

    Idempotent per `(business_id, payout_date)`: `settle_payout` returns None
    for a day already settled, and a UNIQUE index catches two workers racing.
    Each tenant commits separately so one salon's bad data cannot stop the
    platform being paid.
    """
    from app.modules.billing.dependencies import build_billing_service
    from app.modules.booking.dependencies import build_booking_service

    now = datetime.now(UTC)
    payout_date = now.date() - timedelta(days=1)
    start = datetime.combine(payout_date, time.min, tzinfo=UTC)
    session_factory = get_session_factory()

    async with session_factory() as session:
        await bypass_tenant_scope(session)
        reader = build_settlement_reader(session)
        captured = await reader.list_captured_between(start=start, end=start + timedelta(days=1))
        refunded = await reader.list_refunds_between(start=start, end=start + timedelta(days=1))

    by_tenant: dict[UUID, list[CapturedPayment]] = defaultdict(list)
    for payment in captured:
        by_tenant[payment.tenant_id].append(payment)
    refunds_by_tenant: dict[UUID, list[SettledRefund]] = defaultdict(list)
    for refund in refunded:
        refunds_by_tenant[refund.tenant_id].append(refund)

    settled = 0
    for tenant_id in by_tenant.keys() | refunds_by_tenant.keys():
        payments = by_tenant.get(tenant_id, [])
        refunds = refunds_by_tenant.get(tenant_id, [])
        try:
            async with session_factory() as session:
                await set_tenant_scope(session, tenant_id)

                bookings = build_booking_service(session, tenant_id)
                business_of = await bookings.businesses_for(
                    list({p.booking_id for p in payments} | {r.booking_id for r in refunds})
                )

                billing = build_billing_service(session, tenant_id)
                for business_id, day in _group_takings(payments, business_of, refunds).items():
                    payout = await billing.settle_payout(
                        business_id=business_id,
                        payout_date=payout_date,
                        collected=Money(amount=day.collected, currency=day.currency),
                        booking_ids=day.booking_ids,
                        refunded=Money(amount=day.refunded, currency=day.currency),
                        refund_ids=day.refund_ids,
                        now=now,
                    )
                    if payout is not None:
                        settled += 1
                await session.commit()
        except Exception:
            logger.exception("payout_failed", extra={"tenant_id": str(tenant_id)})

    logger.info("payouts_settled", extra={"count": settled, "payout_date": payout_date.isoformat()})
    return settled


async def invoice_uncollected_completions(ctx: dict) -> int:
    """Invoices yesterday's completed visits nobody checked out (docs/16).

    A booking completed with the plain "Complete" button, or by a provider at
    the chair, still needs its tax invoice: it is issued here, owed by the
    customer until someone takes payment against it. Runs at 00:30 Riyadh;
    "yesterday" is each business's own, in its timezone. Each tenant commits
    separately.
    """
    from app.modules.accounting.dependencies import build_books_sweeper, build_sales_service

    session_factory = get_session_factory()
    async with session_factory() as session:
        await bypass_tenant_scope(session)
        books = await build_books_sweeper(session).list_books()

    issued = 0
    for tenant_id, business_id in books:
        try:
            async with session_factory() as session:
                await set_tenant_scope(session, tenant_id)
                sales = build_sales_service(session, tenant_id)
                issued += await sales.invoice_uncollected(business_id)
                await session.commit()
        except Exception:
            logger.exception(
                "uncollected_invoicing_failed",
                extra={"tenant_id": str(tenant_id), "business_id": str(business_id)},
            )
    logger.info("uncollected_completions_invoiced", extra={"count": issued})
    return issued


async def post_recurring_expenses(ctx: dict) -> int:
    """Posts each business's recurring expenses that came due (docs/16).

    Idempotent: an occurrence already posted is skipped, and a unique index
    refuses a second. Each tenant commits separately.
    """
    from app.modules.accounting.dependencies import build_books_sweeper, build_expense_service

    session_factory = get_session_factory()
    async with session_factory() as session:
        await bypass_tenant_scope(session)
        books = await build_books_sweeper(session).list_books()

    posted = 0
    for tenant_id, business_id in books:
        try:
            async with session_factory() as session:
                await set_tenant_scope(session, tenant_id)
                posted += await build_expense_service(session, tenant_id).run_recurring(business_id)
                await session.commit()
        except Exception:
            logger.exception(
                "recurring_expenses_failed",
                extra={"tenant_id": str(tenant_id), "business_id": str(business_id)},
            )
    logger.info("recurring_expenses_posted", extra={"count": posted})
    return posted


async def expire_trials(ctx: dict) -> int:
    """Locks every business whose free week ended without a payment.

    Locking hides the marketplace listing (through `SubscriptionLocked`) and
    shuts everything but Billing until the plan is paid. Idempotent: a trial
    paid for in the meantime, or one already locked, is left alone. Each
    business commits on its own, so one bad row cannot stop the rest.
    """
    from app.modules.billing.dependencies import build_billing_service, build_billing_sweeper

    now = datetime.now(UTC)
    session_factory = get_session_factory()

    async with session_factory() as session:
        await bypass_tenant_scope(session)
        expired = await build_billing_sweeper(session).list_expired_trials(now.date())

    locked = 0
    for tenant_id, business_id in expired:
        try:
            async with session_factory() as session:
                await set_tenant_scope(session, tenant_id)
                billing = build_billing_service(session, tenant_id)
                if await billing.expire_trial(business_id, now=now):
                    locked += 1
                await session.commit()
        except Exception:
            logger.exception("trial_expiry_failed", extra={"business_id": str(business_id)})

    if locked:
        logger.info("trials_expired", extra={"count": locked})
    return locked


async def advance_dunning(ctx: dict) -> int:
    """Chases unpaid invoices on the docs/11 section 7 step 5 schedule.

    Retries land on days 3, 7 and 14 past due; day 21 hides the marketplace
    listing. Nothing here touches the calendar, the queue, or a single existing
    booking — docs/11 is emphatic that non-payment removes Nuvyra's marketing and
    never the salon's operations.
    """
    from app.modules.billing.dependencies import build_billing_service, build_billing_sweeper

    now = datetime.now(UTC)
    session_factory = get_session_factory()

    async with session_factory() as session:
        await bypass_tenant_scope(session)
        payable = await build_billing_sweeper(session).list_payable_before(now)

    chased = 0
    for invoice_id, tenant_id in payable:
        try:
            async with session_factory() as session:
                await set_tenant_scope(session, tenant_id)
                billing = build_billing_service(session, tenant_id)
                await billing.advance_dunning(invoice_id, now=now)
                await session.commit()
                chased += 1
        except Exception:
            logger.exception("dunning_failed", extra={"invoice_id": str(invoice_id)})

    if chased:
        logger.info("dunning_advanced", extra={"count": chased})
    return chased


async def place_reminder_calls(ctx: dict) -> int:
    """Sara rings customers about tomorrow's confirmed bookings (ADR-0017).

    Only a customer who consented to calls, from the business's own line,
    during the day where the branch is, once per booking (a unique index, so a
    second sweep cannot ring twice). Without `VOICE_PUBLIC_BASE_URL` Telnyx
    would have nowhere to send the call's events, and without Telnyx's key and
    Call Control Application nothing can be dialled, so nothing is placed. Each booking
    commits on its own, and its call is committed before it is dialled. A dial
    that certainly did not ring removes the call, so the next hourly sweep
    tries again; one that may have rung (a timeout) is never tried again.
    """
    from app.modules.booking.dependencies import build_booking_reminder_reader
    from app.modules.call_center.dependencies import build_call_center_service
    from app.modules.call_center.service import REMINDER_LEAD

    settings = get_settings()
    if not (
        settings.voice_public_base_url
        and settings.telnyx_api_key
        and settings.telnyx_call_control_app_id
    ):
        return 0
    now = datetime.now(UTC)
    session_factory = get_session_factory()

    async with session_factory() as session:
        await bypass_tenant_scope(session)
        due = await build_booking_reminder_reader(session).list_due(
            start=now + REMINDER_LEAD,
            end=now + timedelta(hours=settings.voice_reminder_hours_ahead),
        )

    placed = 0
    for tenant_id, booking_id in due:
        try:
            async with session_factory() as session:
                await set_tenant_scope(session, tenant_id)
                service = build_call_center_service(session, tenant_id)
                plan = await service.prepare_reminder(
                    booking_id,
                    base_url=settings.voice_public_base_url,
                    now=now,
                    window=(settings.voice_call_window_start, settings.voice_call_window_end),
                    daily_cap=settings.voice_reminder_daily_cap,
                )
                # Committed before it rings: Telnyx's `call.answered` must find
                # the call, and so must the next sweep, whatever the dial does.
                await session.commit()
                if plan is None:
                    continue
                outcome = await service.dial_reminder(plan)
                await set_tenant_scope(session, tenant_id)
                await service.record_dial(plan, outcome)
                await session.commit()
                if outcome.placed:
                    placed += 1
        except Exception:
            logger.exception("reminder_call_failed", extra={"booking_id": str(booking_id)})

    if placed:
        logger.info("reminder_calls_placed", extra={"count": placed})
    return placed


async def end_abandoned_calls(ctx: dict) -> int:
    """Ends calls whose `call.hangup` never arrived, once their events URL no
    longer works (ADR-0017, ADR-0025). Telnyx's hang-up event ends the rest."""
    from app.modules.call_center.dependencies import build_call_sweeper

    session_factory = get_session_factory()

    async with session_factory() as session:
        await bypass_tenant_scope(session)
        ended = await build_call_sweeper(session).end_abandoned(now=datetime.now(UTC))
        await session.commit()

    if ended:
        logger.info("abandoned_calls_ended", extra={"count": ended})
    return ended


async def scrub_old_calls(ctx: dict) -> int:
    """Clears callers' numbers and Sara's words from calls past
    `VOICE_CALL_RETENTION_DAYS` (ADR-0017). The calls and their outcomes stay."""
    from app.modules.call_center.dependencies import build_call_sweeper

    cutoff = datetime.now(UTC) - timedelta(days=get_settings().voice_call_retention_days)
    session_factory = get_session_factory()

    async with session_factory() as session:
        await bypass_tenant_scope(session)
        scrubbed = await build_call_sweeper(session).scrub_started_before(cutoff)
        await session.commit()

    if scrubbed:
        logger.info("calls_scrubbed", extra={"count": scrubbed})
    return scrubbed


async def reindex_knowledge(ctx: dict) -> int:
    """Brings each subscribed business's knowledge base in line with its records
    (ADR-0020): new and changed text embedded, unchanged text skipped by hash,
    text whose record is gone removed. Off when no embedding server is set; a
    business whose embedding fails is retried at the next sweep."""
    if not get_settings().embedding_base_url:
        return 0
    from app.modules.billing.dependencies import build_billing_sweeper
    from app.modules.knowledge.dependencies import build_knowledge_service

    session_factory = get_session_factory()
    async with session_factory() as session:
        await bypass_tenant_scope(session)
        businesses = await build_billing_sweeper(session).list_billable_subscriptions()

    embedded = 0
    for tenant_id, business_id in businesses:
        try:
            async with session_factory() as session:
                await set_tenant_scope(session, tenant_id)
                embedded += await build_knowledge_service(session, tenant_id).reindex_business(
                    business_id
                )
                await session.commit()
        except Exception:
            logger.exception("knowledge_reindex_failed", extra={"business_id": str(business_id)})

    if embedded:
        logger.info("knowledge_reindexed", extra={"sources": embedded})
    return embedded


def encode_job(data: dict[str, Any]) -> bytes:
    """A job, or its result, as JSON rather than ARQ's default pickle.

    ARQ unpickles whatever it reads from its Redis queue, so anyone able to
    write there could run code in this process. Every job here is a cron job
    with no arguments and a plain result, so JSON loses nothing. `default=str`
    turns what it cannot encode, such as a failed job's exception, into text,
    rather than letting ARQ drop the result.
    """
    return json.dumps(data, default=str).encode()


def decode_job(raw: bytes) -> dict[str, Any]:
    return json.loads(raw)


async def startup(ctx: dict) -> None:
    configure_logging()
    await enforce_rls_role(get_engine(), env=_settings.env)
    logger.info("worker_started")


async def shutdown(ctx: dict) -> None:
    await get_engine().dispose()


class WorkerSettings:
    functions = [
        ping,
        dispatch_outbox,
        deliver_pending_notifications,
        expire_stale_tickets,
        cancel_stale_queue_entries,
        purge_expired_slot_holds,
        purge_expired_idempotency_keys,
        close_monthly_invoices,
        settle_daily_payouts,
        invoice_uncollected_completions,
        post_recurring_expenses,
        advance_dunning,
        expire_trials,
        place_reminder_calls,
        end_abandoned_calls,
        scrub_old_calls,
    ]

    cron_jobs = [
        # Every 10 seconds. This is the delivery latency a customer feels
        # between paying and receiving their confirmation, so it is the one
        # schedule here worth keeping tight.
        cron(dispatch_outbox, second={0, 10, 20, 30, 40, 50}, run_at_startup=True),
        # Every 30 seconds. The five-minute schedule this replaces was chosen
        # when the job only released quiet-hours marketing, where lateness is
        # free. It is now the delay a customer feels between booking and being
        # told they are booked, so it belongs next to `dispatch_outbox` in
        # cadence rather than next to the nightly sweeps.
        cron(deliver_pending_notifications, second={0, 30}),
        cron(expire_stale_tickets, minute={7, 37}),
        cron(cancel_stale_queue_entries, minute={9}),
        cron(purge_expired_slot_holds, hour={3}, minute={11}),
        cron(purge_expired_idempotency_keys, hour={3}, minute={21}),
        # docs/11 section 7 step 3: the 1st of each month. 02:00 rather than
        # midnight so a booking completed late on the last night of the month
        # has had its outbox event delivered and its commission accrued before
        # the period closes over it.
        cron(close_monthly_invoices, day={1}, hour={2}, minute={0}),
        # docs/11 section 8: "Payouts run daily". 04:00 settles the day that
        # just ended, once its refunds and completions have cleared the outbox.
        cron(settle_daily_payouts, hour={4}, minute={0}),
        # 00:30 in Riyadh: the salons' day just ended.
        cron(invoice_uncollected_completions, hour={21}, minute={30}),
        cron(post_recurring_expenses, hour={2}, minute={30}),
        # Daily. The retry schedule lives in the domain (days 3, 7, 14 past
        # due); this job only asks "is anything owing?" and lets
        # `advance_dunning` decide whether today is a retry day.
        cron(advance_dunning, hour={9}, minute={0}),
        # Hourly: a trial ends on a date, and the lock follows within the hour.
        cron(expire_trials, minute={5}),
        # Hourly, so each branch is reached once its local calling hours open.
        cron(place_reminder_calls, minute={15}),
        # Hourly: the call log shows a hung-up call as over within the hour.
        cron(end_abandoned_calls, minute={45}),
        cron(scrub_old_calls, hour={3}, minute={31}),
        # The knowledge base follows the records within minutes (ADR-0020).
        cron(reindex_knowledge, minute=set(range(2, 60, 5)), run_at_startup=True),
    ]

    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(str(_settings.redis_url))
    # JSON, never ARQ's default pickle: see `encode_job`. The worker is the only
    # process that enqueues, so both ends of the queue change together.
    job_serializer = encode_job
    job_deserializer = decode_job
