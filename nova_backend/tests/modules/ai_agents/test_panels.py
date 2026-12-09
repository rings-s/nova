"""Panels: a staff agent's reads as cards (`ai_agents/panels.py`). Pure."""

from app.modules.ai_agents.panels import MAX_PANELS, MAX_ROWS, build_panels

OVERVIEW = {
    "date_from": "2026-11-06",
    "date_to": "2026-12-05",
    "currency": "SAR",
    "kpis": {
        "bookings": {"value": 4, "unit": "count", "suppressed": False},
        "revenue": {"value": "250.00", "unit": "money", "suppressed": False},
        "no_show_rate": {"value": None, "unit": "ratio", "suppressed": True},
        "average_ticket": {"value": "125.00", "unit": "money", "suppressed": False},
    },
}

SCHEDULE = {
    "branches": [
        {
            "branch": "Olaya",
            "day": "2026-12-05",
            "appointment_count": 3,
            "cancelled_or_no_show": 1,
            "next_up": [{"local_time": "15:00", "provider": "Noura", "service": "Haircut"}],
            "providers": [
                {"provider": "Noura", "free_gaps": ["16:00-17:00", "18:00-19:00"]},
                {"provider": "Sara", "free_gaps": []},
            ],
        }
    ]
}

QUEUE = {
    "queues": [
        {
            "branch": "Olaya",
            "queue": "Walk-ins",
            "is_open": True,
            "waiting": 1,
            "entries": [
                {
                    "place_in_line": 1,
                    "status": "waiting",
                    "service": "Blow dry",
                    "party_size": 1,
                    "estimated_wait_minutes": 12,
                }
            ],
        }
    ]
}


def test_the_overview_shows_its_figures_and_never_a_suppressed_one() -> None:
    [panel] = build_panels({"get_overview": OVERVIEW})

    assert panel.kind == "stats"
    assert panel.title == "overview"
    assert (panel.date_from, panel.date_to, panel.currency) == ("2026-11-06", "2026-12-05", "SAR")
    assert [(s.key, s.value, s.unit) for s in panel.stats] == [
        ("bookings", "4", "count"),
        ("revenue", "250.00", "money"),
        ("average_ticket", "125.00", "money"),
    ]


def test_the_day_shows_counts_who_is_next_and_only_providers_with_gaps() -> None:
    panels = build_panels({"get_day_schedule": SCHEDULE})

    assert [p.title for p in panels] == ["day", "next_up", "free_gaps"]
    assert panels[1].rows[0].title == "15:00"
    assert panels[1].rows[0].detail == "Haircut"
    assert [(r.title, r.detail) for r in panels[2].rows] == [("Noura", "16:00-17:00 · 18:00-19:00")]


def test_what_the_question_asks_for_comes_first() -> None:
    reads = {"get_day_schedule": SCHEDULE, "get_queue_board": QUEUE}

    panels = build_panels(reads, "How long is the walk-in line?")

    assert panels[0].title == "queue"
    assert panels[0].rows[0].meta == "12"
    assert panels[0].rows[0].status == "waiting"
    assert build_panels(reads, "مين التالي؟")[0].title == "next_up"
    assert len(build_panels(reads)) == MAX_PANELS


def test_the_latest_read_comes_first() -> None:
    finance = {"date_from": "2026-11-01", "date_to": "2026-11-30", "currency": "SAR"}
    finance |= {"revenue": "300.00", "collected": "200.00", "outstanding_invoices": 0}

    panels = build_panels({"get_overview": OVERVIEW, "get_financial_summary": finance})

    assert [p.title for p in panels] == ["financial_summary", "overview"]
    assert [s.key for s in panels[0].stats] == ["revenue", "collected"]


def test_listing_gaps_count_every_list_and_show_the_first_that_blocks_booking() -> None:
    items = [{"service": f"Service {n}", "reason": "no provider"} for n in range(7)]
    gaps = {
        "unbookable_services": {"count": 9, "items": items},
        "missing_translations": {"count": 2, "items": [{"service": "Nails", "missing": "x"}]},
        "providers_without_hours": {"count": 0, "items": []},
        "photos": {"count": 1, "has_cover": False, "too_few": True},
        "unplaced_branches": {"count": 0, "items": []},
    }

    stats, rows = build_panels({"list_listing_gaps": gaps})

    assert [(s.key, s.value) for s in stats.stats] == [
        ("unbookable_services", "9"),
        ("missing_translations", "2"),
        ("photos", "1"),
    ]
    assert rows.title == "unbookable_services"
    assert len(rows.rows) == MAX_ROWS
    assert rows.total == 9


def test_a_refusal_or_an_unknown_tool_makes_no_panel() -> None:
    assert build_panels({"get_subscription": {"tier": "studio"}}) == []
    assert build_panels({}) == []
