"""Multi-service visits end to end (ADR-0023): availability that chains legs,
booking every leg or none, one payment for the visit, and cancelling it whole.
Needs Postgres.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import set_tenant_scope
from app.integrations.payments.bnpl import BnplStatus
from app.modules.booking.dependencies import build_booking_service
from app.modules.booking.domain import WorkingWindow
from app.modules.booking.exceptions import SlotUnavailableError
from app.modules.booking.models import BookingRecord
from app.modules.booking.service import VisitLegChoice
from app.modules.payment.dependencies import get_bnpl_gateways
from tests.modules.payment.test_bnpl import FakeBnpl

ALL_WEEK = [WorkingWindow(weekday=day, start_minute=0, end_minute=24 * 60) for day in range(7)]


@pytest.fixture
async def salon(
    db_session,
    tenant_factory,
    business_factory,
    location_factory,
    service_factory,
    provider_factory,
    qualify,
    customer_factory,
):
    tenant = await tenant_factory()
    business = await business_factory(tenant, slug="visit-salon")
    location = await location_factory(business)
    cut = await service_factory(location, name_en="Cut", price=Decimal("150.00"))
    colour = await service_factory(location, name_en="Colour", price=Decimal("200.00"))
    sara = await provider_factory(location, name_en="Sara")
    huda = await provider_factory(location, name_en="Huda")
    for provider in (sara, huda):
        await qualify(provider, cut)
        await qualify(provider, colour)
    customer = await customer_factory(tenant)
    await set_tenant_scope(db_session, tenant.id)
    bookings = build_booking_service(db_session, tenant.id)
    for provider in (sara, huda):
        await bookings.set_provider_schedule(provider_id=provider.id, windows=ALL_WEEK)
    return {
        "tenant": tenant,
        "location": location,
        "cut": cut,
        "colour": colour,
        "sara": sara,
        "huda": huda,
        "customer": customer,
    }


async def _first_visit(db_session, salon):
    now = datetime.now(UTC)
    visits = await build_booking_service(db_session, salon["tenant"].id).availability_for_visit(
        service_ids=[salon["cut"].id, salon["colour"].id],
        date_from=now + timedelta(days=1),
        date_to=now + timedelta(days=2),
        now=now,
    )
    assert visits, "both providers work around the clock"
    return visits[0]


def _body(salon, visit, **extra):
    return {
        "location_id": str(salon["location"].id),
        "legs": [
            {
                "service_id": str(leg.service_id),
                "provider_id": str(leg.provider_id),
                "starts_at": leg.starts_at.isoformat(),
                "slot_id": leg.slot_id,
            }
            for leg in visit.legs
        ],
        "on_behalf_of_customer_id": str(salon["customer"].id),
        **extra,
    }


async def _book(client: AsyncClient, salon, visit):
    return await client.post(
        f"/api/v1/tenants/{salon['tenant'].id}/bookings/visits", json=_body(salon, visit)
    )


class TestAvailability:
    async def test_the_second_service_starts_when_the_first_ends(self, db_session, salon) -> None:
        visit = await _first_visit(db_session, salon)

        cut, colour = visit.legs
        assert cut.service_id == salon["cut"].id
        assert colour.service_id == salon["colour"].id
        assert colour.starts_at == cut.ends_at
        # Free with the same stylist, so the customer stays in one chair.
        assert cut.provider_id == colour.provider_id

    async def test_the_public_route_offers_visits_with_signed_legs(
        self, client: AsyncClient, salon
    ) -> None:
        now = datetime.now(UTC)

        response = await client.get(
            "/api/v1/discovery/businesses/visit-salon/visits/availability",
            params={
                "service_ids": [str(salon["cut"].id), str(salon["colour"].id)],
                "date_from": (now + timedelta(days=1)).isoformat(),
                "date_to": (now + timedelta(days=2)).isoformat(),
            },
        )

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["tenant_id"] == str(salon["tenant"].id)
        assert Decimal(body["price"]) == Decimal("350.00")
        assert body["duration_minutes"] == 120
        first = body["visits"][0]
        assert len(first["legs"]) == 2
        assert first["legs"][1]["starts_at"] == first["legs"][0]["ends_at"]
        assert all(leg["slot_id"] for leg in first["legs"])

    async def test_one_service_is_not_a_visit(self, client: AsyncClient, salon) -> None:
        now = datetime.now(UTC)

        response = await client.get(
            "/api/v1/discovery/businesses/visit-salon/visits/availability",
            params={
                "service_ids": [str(salon["cut"].id)],
                "date_from": now.isoformat(),
                "date_to": (now + timedelta(days=1)).isoformat(),
            },
        )

        assert response.status_code == 422


class TestBooking:
    async def test_every_leg_is_booked_under_one_visit(
        self, client: AsyncClient, db_session, salon
    ) -> None:
        visit = await _first_visit(db_session, salon)

        response = await _book(client, salon, visit)

        assert response.status_code == 201, response.text
        body = response.json()
        assert Decimal(body["price"]) == Decimal("350.00")
        legs = body["bookings"]
        assert [leg["visit_position"] for leg in legs] == [0, 1]
        assert {leg["visit_id"] for leg in legs} == {body["visit_id"]}
        assert [leg["status"] for leg in legs] == ["draft", "draft"]
        assert legs[1]["starts_at"] == legs[0]["ends_at"]

        again = await client.get(
            f"/api/v1/tenants/{salon['tenant'].id}/bookings/visits/{body['visit_id']}"
        )
        assert [leg["id"] for leg in again.json()["bookings"]] == [leg["id"] for leg in legs]

    async def test_legs_with_a_gap_are_refused(
        self, client: AsyncClient, db_session, salon
    ) -> None:
        visit = await _first_visit(db_session, salon)
        body = _body(salon, visit)
        later = visit.legs[1].starts_at + timedelta(minutes=30)
        body["legs"][1]["starts_at"] = later.isoformat()
        body["legs"][1]["slot_id"] = None

        response = await client.post(
            f"/api/v1/tenants/{salon['tenant'].id}/bookings/visits", json=body
        )

        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_visit"

    async def test_a_leg_already_taken_books_none_of_them(self, db_session, salon) -> None:
        visit = await _first_visit(db_session, salon)
        colour = visit.legs[1]
        db_session.add(
            BookingRecord(
                tenant_id=salon["tenant"].id,
                business_id=salon["location"].business_id,
                location_id=salon["location"].id,
                service_id=colour.service_id,
                provider_id=colour.provider_id,
                customer_id=salon["customer"].id,
                starts_at=colour.starts_at,
                ends_at=colour.ends_at,
                price=Decimal("200.00"),
                currency="SAR",
                status="confirmed",
                source="walk_in",
            )
        )
        await db_session.flush()
        bookings = build_booking_service(db_session, salon["tenant"].id)

        with pytest.raises(SlotUnavailableError):
            async with db_session.begin_nested():
                await bookings.create_visit(
                    location_id=salon["location"].id,
                    legs=[
                        VisitLegChoice(
                            service_id=leg.service_id,
                            provider_id=leg.provider_id,
                            starts_at=leg.starts_at,
                            slot_id=leg.slot_id,
                        )
                        for leg in visit.legs
                    ],
                    customer_reference_id=salon["customer"].id,
                    self_service=False,
                )

        legs = await db_session.execute(
            select(BookingRecord).where(BookingRecord.visit_id.is_not(None))
        )
        assert legs.scalars().all() == []

    async def test_cancelling_the_visit_cancels_every_leg(
        self, client: AsyncClient, db_session, salon
    ) -> None:
        visit = await _first_visit(db_session, salon)
        visit_id = (await _book(client, salon, visit)).json()["visit_id"]

        response = await client.post(
            f"/api/v1/tenants/{salon['tenant'].id}/bookings/visits/{visit_id}/cancel",
            json={"reason": "Changed plans"},
        )

        assert response.status_code == 200, response.text
        assert [leg["status"] for leg in response.json()["bookings"]] == [
            "cancelled",
            "cancelled",
        ]


class TestPayment:
    async def test_one_payment_prices_and_confirms_the_whole_visit(
        self, app: FastAPI, client: AsyncClient, db_session, salon
    ) -> None:
        tabby = FakeBnpl("tabby")
        app.dependency_overrides[get_bnpl_gateways] = lambda: {"tabby": tabby}
        visit = await _first_visit(db_session, salon)
        legs = (await _book(client, salon, visit)).json()["bookings"]
        base = f"/api/v1/tenants/{salon['tenant'].id}/payments"

        options = await client.get(f"{base}/options", params={"booking_id": legs[1]["id"]})
        by_method = {o["method"]: o for o in options.json()}
        assert Decimal(by_method["tabby"]["amount"]) == Decimal("350.00")

        intent = await client.post(
            f"{base}/intents",
            json={
                # Any leg names the visit.
                "booking_id": legs[1]["id"],
                "return_url": f"{get_settings().public_app_url}/bookings",
                "method": "tabby",
            },
        )
        assert intent.status_code == 201, intent.text
        (opened,) = tabby.opened
        assert opened.amount == Decimal("350.00")
        assert [line.unit_amount for line in opened.lines] == [
            Decimal("150.00"),
            Decimal("200.00"),
        ]

        tabby.status = BnplStatus.AUTHORIZED
        synced = await client.post(f"{base}/{intent.json()['payment']['id']}/sync")

        assert synced.json()["status"] == "captured"
        rows = await db_session.execute(
            select(BookingRecord).where(BookingRecord.visit_id == legs[0]["visit_id"])
        )
        statuses = []
        for row in rows.scalars().all():
            await db_session.refresh(row)
            statuses.append(row.status)
        assert statuses == ["confirmed", "confirmed"]
