"""The chart a question names (`ai_agents/chart_choice.py`). Pure."""

import pytest

from app.modules.ai_agents.chart_choice import asked_chart
from app.modules.analytics.domain import ChartId

ALL = frozenset(ChartId)


@pytest.mark.parametrize(
    ("message", "chart"),
    [
        ("How are bookings trending this quarter?", ChartId.BOOKINGS_TREND),
        ("كيف تسير الحجوزات هذا الربع؟", ChartId.BOOKINGS_TREND),
        ("Which services bring in the most revenue?", ChartId.REVENUE_BY_SERVICE),
        ("وش أكثر الخدمات دخل؟", ChartId.REVENUE_BY_SERVICE),
        ("When are our busiest hours?", ChartId.PEAK_HOURS),
        ("متى ساعات الذروة؟", ChartId.PEAK_HOURS),
        ("How much did we earn last month?", ChartId.REVENUE_TREND),
        ("Forecast bookings for next month", ChartId.BOOKINGS_FORECAST),
        ("Who are our best stylists?", ChartId.REVENUE_BY_PROVIDER),
    ],
)
def test_a_question_names_its_chart(message: str, chart: ChartId) -> None:
    assert asked_chart(message, ALL) is chart


def test_nothing_named_is_none() -> None:
    assert asked_chart("Hello there", ALL) is None


def test_a_chart_the_agent_cannot_draw_is_passed_over() -> None:
    allowed = ALL - {ChartId.REVENUE_BY_SERVICE}
    assert asked_chart("Which services earn the most revenue?", allowed) is ChartId.REVENUE_TREND


def test_a_word_inside_another_does_not_match() -> None:
    # "wait" is in "awaiting"; whole words only.
    assert asked_chart("Awaiting results", ALL) is None
