"""Chaining free slots into a multi-service visit (ADR-0023). Pure: no database."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from app.core.values import TimeRange
from app.modules.booking.domain import (
    AvailabilitySlot,
    InvalidVisitError,
    assert_back_to_back,
    assert_visit_size,
    chain_visit_slots,
)

NINE = datetime(2027, 1, 4, 9, 0, tzinfo=UTC)
LOCATION = UUID(int=900)
CUT, COLOUR, NAILS = UUID(int=1), UUID(int=2), UUID(int=3)
SARA, HUDA = UUID(int=10), UUID(int=11)


def _slot(service: UUID, provider: UUID, start: datetime, minutes: int = 60) -> AvailabilitySlot:
    return AvailabilitySlot(
        starts_at=start,
        ends_at=start + timedelta(minutes=minutes),
        provider_id=provider,
        service_id=service,
        location_id=LOCATION,
        slot_id=f"{service.int}-{provider.int}-{start:%H%M}",
    )


def _hours(*hours: int) -> list[datetime]:
    return [NINE + timedelta(hours=h) for h in hours]


class TestChaining:
    def test_each_leg_starts_when_the_one_before_ends(self) -> None:
        cuts = [_slot(CUT, SARA, at) for at in _hours(0, 1)]
        colours = [_slot(COLOUR, SARA, at) for at in _hours(1, 2)]

        visits = chain_visit_slots([cuts, colours])

        assert [v.starts_at for v in visits] == _hours(0, 1)
        for visit in visits:
            assert visit.legs[1].starts_at == visit.legs[0].ends_at
            assert visit.ends_at == visit.legs[1].ends_at

    def test_a_start_with_no_free_next_leg_is_not_offered(self) -> None:
        cuts = [_slot(CUT, SARA, at) for at in _hours(0, 1)]
        # Nobody is free for colour at 10:00, so 9:00 cannot start the visit.
        colours = [_slot(COLOUR, HUDA, at) for at in _hours(2)]

        visits = chain_visit_slots([cuts, colours])

        assert [v.starts_at for v in visits] == _hours(1)

    def test_the_customer_stays_with_the_same_provider_when_free(self) -> None:
        cuts = [_slot(CUT, HUDA, NINE)]
        colours = [_slot(COLOUR, SARA, _hours(1)[0]), _slot(COLOUR, HUDA, _hours(1)[0])]

        (visit,) = chain_visit_slots([cuts, colours])

        assert [leg.provider_id for leg in visit.legs] == [HUDA, HUDA]

    def test_otherwise_the_lowest_provider_id_for_determinism(self) -> None:
        cuts = [_slot(CUT, UUID(int=99), NINE)]
        colours = [_slot(COLOUR, HUDA, _hours(1)[0]), _slot(COLOUR, SARA, _hours(1)[0])]

        (visit,) = chain_visit_slots([cuts, colours])

        assert visit.legs[1].provider_id == SARA

    def test_a_pinned_provider_is_the_only_one_for_its_leg(self) -> None:
        cuts = [_slot(CUT, SARA, NINE), _slot(CUT, HUDA, NINE)]
        colours = [_slot(COLOUR, SARA, _hours(1)[0]), _slot(COLOUR, HUDA, _hours(1)[0])]

        (visit,) = chain_visit_slots([cuts, colours], pinned=[None, HUDA])

        assert visit.legs[1].provider_id == HUDA

    def test_three_legs_of_different_lengths(self) -> None:
        cuts = [_slot(CUT, SARA, NINE, minutes=30)]
        colours = [_slot(COLOUR, SARA, NINE + timedelta(minutes=30), minutes=90)]
        nails = [_slot(NAILS, HUDA, NINE + timedelta(minutes=120), minutes=45)]

        (visit,) = chain_visit_slots([cuts, colours, nails])

        assert visit.ends_at == NINE + timedelta(minutes=165)
        assert [leg.service_id for leg in visit.legs] == [CUT, COLOUR, NAILS]

    def test_nothing_free_is_no_visits(self) -> None:
        assert chain_visit_slots([[_slot(CUT, SARA, NINE)], []]) == []


class TestRules:
    @pytest.mark.parametrize("count", [0, 1, 5])
    def test_a_visit_has_two_to_four_services(self, count: int) -> None:
        with pytest.raises(InvalidVisitError):
            assert_visit_size(count)

    def test_legs_must_follow_without_a_gap(self) -> None:
        first = TimeRange(starts_at=NINE, ends_at=NINE + timedelta(hours=1))
        later = TimeRange(
            starts_at=NINE + timedelta(hours=1, minutes=15), ends_at=NINE + timedelta(hours=2)
        )

        with pytest.raises(InvalidVisitError):
            assert_back_to_back([first, later])

    def test_one_pin_per_leg_or_none(self) -> None:
        with pytest.raises(InvalidVisitError):
            chain_visit_slots([[], []], pinned=[None])
