"""Named periods, resolved before the model runs (`ai_agents/periods.py`). Pure."""

from datetime import date

import pytest

from app.modules.ai_agents.periods import asked_day, asked_period, named_periods, periods_note

SATURDAY = date(2026, 11, 28)


@pytest.mark.parametrize(
    ("message", "period"),
    [
        ("What was our revenue last month?", "last month"),
        ("كم كانت الإيرادات الشهر الماضي؟", "last month"),
        ("كم دخلنا الشهر اللي فات", "last month"),
        ("How many bookings this week?", "this week (from Sunday)"),
        ("كم حجز هالأسبوع؟", "this week (from Sunday)"),
        ("Revenue in the last 30 days", "the last 30 days"),
        ("كم كانت إيراداتنا في آخر ٣٠ يوم؟", "the last 30 days"),
        ("How did we do yesterday?", "yesterday"),
        ("كيف كان أمس؟", "yesterday"),
        ("Bookings over the last three months", "the last 90 days"),
        ("كم إيرادات السنة الماضية؟", "last year"),
    ],
)
def test_the_period_a_question_names(message: str, period: str):
    found = asked_period(message, SATURDAY)
    assert found is not None
    assert found[0].casefold() == period.casefold()


@pytest.mark.parametrize(
    "message",
    [
        "How is business?",
        "Compare this month with last month.",
        "قارن هذا الشهر بالشهر الماضي",
        # Not a report period: a schedule's day, which `asked_day` reads.
        "What is on tomorrow?",
    ],
)
def test_no_period_or_two_periods_is_none(message: str):
    assert asked_period(message, SATURDAY) is None


@pytest.mark.parametrize(
    ("message", "day"),
    [
        ("What's on tomorrow?", date(2026, 11, 29)),
        ("وش عندنا بكرة؟", date(2026, 11, 29)),
        ("ماذا لدينا غداً؟", date(2026, 11, 29)),
        ("Who is next today?", SATURDAY),
        ("How was yesterday?", date(2026, 11, 27)),
        ("Who's next?", None),
        ("Today or tomorrow, which is busier?", None),
    ],
)
def test_the_day_a_schedule_question_names(message: str, day: date | None):
    assert asked_day(message, SATURDAY) == day


def periods(today: date) -> dict[str, tuple[date, date]]:
    return {name: (start, end) for name, start, end in named_periods(today)}


def test_a_saturday_in_november():
    # Saturday 28 November 2026: the GCC week began on Sunday the 22nd.
    got = periods(date(2026, 11, 28))
    assert got["today"] == (date(2026, 11, 28), date(2026, 11, 28))
    assert got["yesterday"] == (date(2026, 11, 27), date(2026, 11, 27))
    assert got["this week (from Sunday)"] == (date(2026, 11, 22), date(2026, 11, 28))
    assert got["last week"] == (date(2026, 11, 15), date(2026, 11, 21))
    assert got["this month"] == (date(2026, 11, 1), date(2026, 11, 28))
    assert got["last month"] == (date(2026, 10, 1), date(2026, 10, 31))
    assert got["the last 30 days"] == (date(2026, 10, 30), date(2026, 11, 28))
    assert got["this year"] == (date(2026, 1, 1), date(2026, 11, 28))
    assert got["last year"] == (date(2025, 1, 1), date(2025, 12, 31))


def test_a_sunday_starts_its_own_week_and_january_looks_back_a_year():
    got = periods(date(2026, 1, 4))  # a Sunday
    assert got["this week (from Sunday)"] == (date(2026, 1, 4), date(2026, 1, 4))
    assert got["last month"] == (date(2025, 12, 1), date(2025, 12, 31))


def test_march_after_a_leap_february():
    assert periods(date(2028, 3, 10))["last month"] == (date(2028, 2, 1), date(2028, 2, 29))


def test_no_period_ends_after_today_and_each_fits_a_report():
    today = date(2026, 11, 28)
    for name, start, end in named_periods(today):
        assert start <= end <= date(2026, 12, 31), name
        # A report covers at most 400 days (analytics MAX_WINDOW_DAYS).
        assert (end - start).days < 400, name


def test_the_note_gives_the_dates_to_copy():
    note = periods_note(date(2026, 11, 28))
    assert "- last month: 2026-10-01 to 2026-10-31" in note
    assert "today is 2026-11-28" in note
    assert "- tomorrow (a day's schedule only): 2026-11-29" in note
