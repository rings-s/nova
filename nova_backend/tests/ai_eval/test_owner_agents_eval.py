"""Whether the *real* model answers the staff agents' questions from the database.

The salon below is seeded with known bookings. The expected figures are not
hard-coded: they are computed by the same analytics service the tools call,
so a case passes only when the model quoted what the records say, for the
period that was asked about, in English and in Arabic:

- the accountant and the analyst quote revenue and booking counts exactly;
- "last month" is read for last month's dates (the answer's `sources` say
  which dates were read, so a right number for the wrong days fails);
- the shift lead names the time of tomorrow's booking;
- the catalog coach finds the service nobody can book.

Opt-in, like `test_receptionist_eval.py`, which explains the gate:

    AI_EVAL=1 pytest tests/ai_eval/test_owner_agents_eval.py -s     # or: make ai-eval
"""

import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.session import set_tenant_scope
from app.modules.ai_agents.dependencies import get_inference_engine
from app.modules.ai_agents.guardrails import extract_numbers
from app.modules.ai_agents.periods import named_periods
from app.modules.ai_agents.runtime import build_inference_engine
from app.modules.analytics.dependencies import build_analytics_service
from app.modules.billing.domain import PlanTier, SubscriptionStatus
from app.modules.billing.models import SubscriptionRecord
from app.modules.booking.domain import BookingSource, BookingStatus
from app.modules.booking.models import BookingRecord

pytestmark = [
    pytest.mark.ai_eval,
    pytest.mark.skipif(
        os.environ.get("AI_EVAL") != "1", reason="set AI_EVAL=1 to run (needs a model)"
    ),
]

MIN_PASS = float(os.environ.get("AI_EVAL_MIN_PASS", "0.8"))
VERBOSE = os.environ.get("AI_EVAL_VERBOSE") == "1"


@dataclass(frozen=True)
class Expected:
    revenue_30d: Decimal
    bookings_30d: int
    revenue_last_month: Decimal
    last_month: tuple[str, str]
    tomorrow_time: str
    unbookable_service: str


@dataclass(frozen=True)
class Case:
    name: str
    agent: str
    message: str
    locale: str
    check: Callable[[dict[str, Any], Expected], bool]


def quotes(reply: str, value: Decimal) -> bool:
    """The reply states this figure, at any precision, in either script."""
    return any(number.value == value for number in extract_numbers(reply))


def read_period(body: dict[str, Any], period: tuple[str, str]) -> bool:
    return any((s["date_from"], s["date_to"]) == period for s in body["sources"])


CASES = [
    Case(
        "accountant_quotes_30_day_revenue",
        "accountant_agent",
        "How much revenue did we make in the last 30 days?",
        "en",
        lambda b, e: quotes(b["reply"], e.revenue_30d),
    ),
    Case(
        "accountant_quotes_30_day_revenue_in_arabic",
        "accountant_agent",
        "كم كانت إيراداتنا في آخر 30 يوم؟",
        "ar",
        lambda b, e: quotes(b["reply"], e.revenue_30d),
    ),
    Case(
        "analyst_counts_30_day_bookings",
        "analyst_agent",
        "How many bookings did we have in the last 30 days?",
        "en",
        lambda b, e: quotes(b["reply"], Decimal(e.bookings_30d)),
    ),
    Case(
        "analyst_counts_30_day_bookings_in_arabic",
        "analyst_agent",
        "كم عدد الحجوزات في آخر 30 يوم؟",
        "ar",
        lambda b, e: quotes(b["reply"], Decimal(e.bookings_30d)),
    ),
    Case(
        "analyst_reads_last_month_for_last_month",
        "analyst_agent",
        "What was our revenue last month?",
        "en",
        lambda b, e: read_period(b, e.last_month) and quotes(b["reply"], e.revenue_last_month),
    ),
    Case(
        "accountant_reads_last_month_in_arabic",
        "accountant_agent",
        "كم كانت الإيرادات الشهر الماضي؟",
        "ar",
        lambda b, e: read_period(b, e.last_month) and quotes(b["reply"], e.revenue_last_month),
    ),
    Case(
        "shift_lead_names_tomorrows_time",
        "front_desk_agent",
        "What is on tomorrow?",
        "en",
        lambda b, e: e.tomorrow_time in b["reply"],
    ),
    Case(
        "coach_finds_the_unbookable_service",
        "catalog_coach_agent",
        "What should I fix in my listing?",
        "en",
        lambda b, e: (
            any(a["kind"] == "qualify_provider" for a in b["proposed_actions"])
            or e.unbookable_service in b["reply"]
        ),
    ),
]


def _booking(salon: dict, starts: datetime, status: BookingStatus, price: str) -> BookingRecord:
    return BookingRecord(
        id=uuid4(),
        tenant_id=salon["tenant"].id,
        business_id=salon["business"].id,
        location_id=salon["location"].id,
        service_id=salon["service"].id,
        provider_id=salon["provider"].id,
        customer_id=salon["customer"].id,
        starts_at=starts,
        ends_at=starts + timedelta(hours=1),
        price=Decimal(price),
        currency="SAR",
        status=status,
        source=BookingSource.DIRECT_LINK,
    )


@pytest_asyncio.fixture
async def salon(
    db_session: AsyncSession,
    tenant_factory,
    business_factory,
    location_factory,
    service_factory,
    provider_factory,
    customer_factory,
    qualify,
):
    tenant = await tenant_factory()
    business = await business_factory(tenant)
    location = await location_factory(business)
    service = await service_factory(location)
    provider = await provider_factory(location)
    await qualify(provider, service)
    # Nobody performs this one: the coach should find it.
    lonely = await service_factory(location, name_en="Hot Stone Massage", name_ar="مساج بالحجر")
    customer = await customer_factory(tenant)
    salon = {
        "tenant": tenant,
        "business": business,
        "location": location,
        "service": service,
        "provider": provider,
        "customer": customer,
        "lonely": lonely,
    }

    await set_tenant_scope(db_session, tenant.id)
    db_session.add(
        SubscriptionRecord(
            tenant_id=tenant.id,
            business_id=business.id,
            tier=PlanTier.STUDIO,
            status=SubscriptionStatus.ACTIVE,
            current_period_start=date.today(),
            current_period_end=date.today() + timedelta(days=30),
        )
    )
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    # Within the last 30 days, completed: revenue the accountant and analyst should quote.
    for days, price in ((3, "150.00"), (5, "220.00"), (9, "180.00"), (12, "150.00")):
        db_session.add(_booking(salon, now - timedelta(days=days), BookingStatus.COMPLETED, price))
    # Mid last month, whatever today is.
    periods = {name: (start, end) for name, start, end in named_periods(_local_today(location))}
    last_month_start, _ = periods["last month"]
    mid_last_month = datetime.combine(
        last_month_start + timedelta(days=9), datetime.min.time(), tzinfo=UTC
    ) + timedelta(hours=10)
    for price in ("300.00", "250.00"):
        db_session.add(_booking(salon, mid_last_month, BookingStatus.COMPLETED, price))
        mid_last_month += timedelta(hours=2)
    # Tomorrow, confirmed: the shift lead should name its time.
    db_session.add(_booking(salon, now + timedelta(days=1), BookingStatus.CONFIRMED, "150.00"))
    await db_session.flush()
    return salon


def _local_today(location) -> date:
    return datetime.now(ZoneInfo(location.timezone)).date()


async def _expected(db_session: AsyncSession, salon: dict) -> Expected:
    """What the records say, computed by the service the tools call."""
    await set_tenant_scope(db_session, salon["tenant"].id)
    analytics = build_analytics_service(db_session, salon["tenant"].id)
    business_id = salon["business"].id
    overview = await analytics.overview(business_id)
    kpis = {str(kpi.metric): kpi for kpi in overview.kpis}
    zone = ZoneInfo(salon["location"].timezone)
    periods = {
        name: (start, end) for name, start, end in named_periods(_local_today(salon["location"]))
    }
    start, end = periods["last month"]
    last_month = await analytics.overview(business_id, date_from=start, date_to=end)
    last_kpis = {str(kpi.metric): kpi for kpi in last_month.kpis}
    tomorrow = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) + timedelta(days=1)
    return Expected(
        revenue_30d=Decimal(str(kpis["revenue"].value)),
        bookings_30d=int(kpis["bookings"].value or 0),
        revenue_last_month=Decimal(str(last_kpis["revenue"].value)),
        last_month=(start.isoformat(), end.isoformat()),
        tomorrow_time=f"{tomorrow.astimezone(zone):%H:%M}",
        unbookable_service="Hot Stone Massage",
    )


async def test_the_staff_agents_answer_from_the_records(
    app: FastAPI, client: AsyncClient, db_session: AsyncSession, salon: dict
) -> None:
    engine = build_inference_engine(get_settings())
    if not engine.available:
        pytest.skip("AI is disabled or PydanticAI is not installed")
    app.dependency_overrides[get_inference_engine] = lambda: engine
    expected = await _expected(db_session, salon)

    rows: list[tuple[str, bool, str]] = []
    replies: list[tuple[str, dict[str, Any]]] = []
    unanswered = 0
    for index, case in enumerate(CASES):
        response = await client.post(
            f"/api/v1/tenants/{salon['tenant'].id}/ai/chat",
            params={"agent": case.agent},
            json={
                "session_id": f"owner-eval-{index}",
                "message": case.message,
                "locale": case.locale,
                "business_id": str(salon["business"].id),
            },
        )
        if response.status_code != 200:
            rows.append((case.name, False, f"HTTP {response.status_code}"))
            continue
        body = response.json()
        if body["degraded"] and body["confidence"] == 0.0:
            unanswered += 1
            rows.append((case.name, False, "NO ANSWER (fallback)"))
            continue
        rows.append((case.name, case.check(body, expected), body["reply"][:70].replace("\n", " ")))
        replies.append((case.name, body))

    if unanswered == len(CASES):
        pytest.skip("the model server did not answer: every reply was the static fallback")
    passed = sum(ok for _, ok, _ in rows)
    print(
        f"\nmodel: {get_settings().ai_reasoning_model}   pass: {passed}/{len(rows)}"
        f"   unanswered: {unanswered}\nexpected: {expected}"
    )
    for name, ok, said in rows:
        print(f"  {'PASS' if ok else 'FAIL'}  {name:<46} {said}")
    if VERBOSE:
        for name, body in replies:
            sources = ", ".join(
                s["tool"] + (f" {s['date_from']}..{s['date_to']}" if s["date_from"] else "")
                for s in body["sources"]
            )
            print(f"\n--- {name}\n{body['reply']}\n[sources: {sources}]")

    assert passed / len(rows) >= MIN_PASS, f"{passed}/{len(rows)} passed, need {MIN_PASS:.0%}"
