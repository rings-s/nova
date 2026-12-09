"""ai_agents · panels: what a staff agent's reads showed, as cards for the screen.

A small model reads figures out badly: it drops some, garbles others and makes
the answer long. So the reads themselves are shown, built here from what the
tools returned this turn, and the model's reply only has to say what they mean.
The web app draws each panel with OpenUI (`nova-frontend/src/lib/genui`).

Pure: no I/O, and nothing here is the model's. A panel's figures are exactly
the tool's, so the grounding guardrail never needs to see them.

- `stats` is a row of figures: each a `key` the client labels (a metric or a
  field name), its value as text, and its unit.
- `list` is a short list of rows: a title, a detail and a meta line, each a
  name or time the tool already wrote in the reader's language.
"""

from dataclasses import dataclass, field
from typing import Any

from app.modules.ai_agents.periods import _names, _normalise

#: Panels per answer: a reply is a few cards, never a report.
MAX_PANELS = 3
#: Figures in one stats panel.
MAX_STATS = 6
#: Rows in one list panel.
MAX_ROWS = 5

#: The overview's KPIs worth a card, in order. The rest stay the model's to cite.
_OVERVIEW_KPIS = (
    "bookings",
    "completed",
    "revenue",
    "average_ticket",
    "completion_rate",
    "no_show_rate",
    "new_customers",
    "returning_customers",
)
#: The financial summary's fields worth a card, in order.
_FINANCE_FIELDS = (
    "revenue",
    "collected",
    "refunded",
    "payouts_net",
    "invoiced_total",
    "outstanding_total",
)


@dataclass(frozen=True)
class Stat:
    key: str
    value: str
    #: count, money, ratio, hours or minutes (analytics' `MetricUnit`).
    unit: str = "count"


@dataclass(frozen=True)
class Row:
    title: str
    detail: str | None = None
    meta: str | None = None
    #: A status key the client may label ("confirmed", "waiting", …).
    status: str | None = None


@dataclass(frozen=True)
class Panel:
    kind: str
    #: What the panel shows, as a key the client labels ("overview", "next_up", …).
    title: str
    #: The branch or queue it is about, as the tool named it.
    subject: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    currency: str | None = None
    stats: tuple[Stat, ...] = ()
    rows: tuple[Row, ...] = ()
    #: How many rows there were before `MAX_ROWS`.
    total: int | None = None


@dataclass
class _Builder:
    panels: list[Panel] = field(default_factory=list)

    def stats(self, title: str, stats: list[Stat], **extra: Any) -> None:
        if stats:
            self.panels.append(
                Panel(kind="stats", title=title, stats=tuple(stats[:MAX_STATS]), **extra)
            )

    def rows(self, title: str, rows: list[Row], *, total: int | None = None, **extra: Any) -> None:
        """`total` is how many there are when the tool listed only some."""
        if rows:
            self.panels.append(
                Panel(
                    kind="list",
                    title=title,
                    rows=tuple(rows[:MAX_ROWS]),
                    total=max(total or 0, len(rows)),
                    **extra,
                )
            )


def _text(value: Any) -> str | None:
    if value is None or isinstance(value, (dict, list)):
        return None
    return str(value)


def _overview(b: _Builder, read: dict[str, Any]) -> None:
    kpis = read.get("kpis") or {}
    stats = [
        Stat(key=key, value=str(kpi["value"]), unit=str(kpi.get("unit") or "count"))
        for key in _OVERVIEW_KPIS
        if isinstance(kpi := kpis.get(key), dict)
        and not kpi.get("suppressed")
        and kpi.get("value") is not None
    ]
    b.stats(
        "overview",
        stats,
        date_from=read.get("date_from"),
        date_to=read.get("date_to"),
        currency=read.get("currency"),
    )


def _finance(b: _Builder, read: dict[str, Any]) -> None:
    stats = [
        Stat(key=key, value=str(read[key]), unit="money")
        for key in _FINANCE_FIELDS
        if read.get(key) is not None
    ]
    if (count := read.get("outstanding_invoices")) and read.get("outstanding_total") is not None:
        stats.append(Stat(key="outstanding_invoices", value=str(count)))
    b.stats(
        "financial_summary",
        stats,
        date_from=read.get("date_from"),
        date_to=read.get("date_to"),
        currency=read.get("currency"),
    )


def _breakdown(b: _Builder, read: dict[str, Any]) -> None:
    rows = [
        Row(
            title=str(row.get("label") or row.get("key") or ""),
            detail=_text(row.get("revenue")),
            meta=_text(row.get("bookings")),
        )
        for row in read.get("rows") or []
        if isinstance(row, dict)
    ]
    b.rows(
        f"breakdown_{read.get('dimension') or 'rows'}",
        rows,
        date_from=read.get("date_from"),
        date_to=read.get("date_to"),
        currency=read.get("currency"),
    )


def _schedule(b: _Builder, read: dict[str, Any]) -> None:
    for branch in read.get("branches") or []:
        if not isinstance(branch, dict):
            continue
        subject = _text(branch.get("branch"))
        b.stats(
            "day",
            [
                Stat(key="appointments", value=str(branch.get("appointment_count") or 0)),
                Stat(
                    key="cancelled_or_no_show",
                    value=str(branch.get("cancelled_or_no_show") or 0),
                ),
            ],
            subject=subject,
            date_from=branch.get("day"),
            date_to=branch.get("day"),
        )
        b.rows(
            "next_up",
            [
                Row(
                    title=str(item.get("local_time") or ""),
                    detail=_text(item.get("service")),
                    meta=_text(item.get("provider")),
                )
                for item in branch.get("next_up") or []
                if isinstance(item, dict)
            ],
            subject=subject,
        )
        b.rows(
            "free_gaps",
            [
                Row(title=str(provider.get("provider") or ""), detail=" · ".join(gaps))
                for provider in branch.get("providers") or []
                if isinstance(provider, dict) and (gaps := provider.get("free_gaps"))
            ],
            subject=subject,
        )


def _queue(b: _Builder, read: dict[str, Any]) -> None:
    for queue in read.get("queues") or []:
        if not isinstance(queue, dict):
            continue
        b.rows(
            "queue",
            [
                Row(
                    title=f"#{entry.get('place_in_line')}",
                    detail=_text(entry.get("service")),
                    meta=_text(entry.get("estimated_wait_minutes")),
                    status=_text(entry.get("status")),
                )
                for entry in queue.get("entries") or []
                if isinstance(entry, dict)
            ],
            subject=" · ".join(
                part for part in (_text(queue.get("branch")), _text(queue.get("queue"))) if part
            )
            or None,
        )
        if not queue.get("entries"):
            b.stats(
                "queue",
                [Stat(key="waiting", value=str(queue.get("waiting") or 0))],
                subject=_text(queue.get("queue")),
            )


#: Gap lists in the order the coach fixes them, with the field naming each item.
_GAP_LISTS = (
    ("unbookable_services", "service", "reason"),
    ("providers_without_hours", "provider", "branch"),
    ("missing_translations", "service", "missing"),
    ("unplaced_branches", "branch", None),
)


def _gaps(b: _Builder, read: dict[str, Any]) -> None:
    stats: list[Stat] = []
    for name, _, _ in _GAP_LISTS:
        section = read.get(name)
        if isinstance(section, dict) and section.get("count"):
            stats.append(Stat(key=name, value=str(section["count"])))
    photos = read.get("photos")
    if isinstance(photos, dict) and photos.get("too_few"):
        stats.append(Stat(key="photos", value=str(photos.get("count") or 0)))
    b.stats("listing_gaps", stats)
    # The first list with anything in it: what stops a customer booking first.
    for name, title_field, detail_field in _GAP_LISTS:
        section = read.get(name)
        if not isinstance(section, dict) or not section.get("items"):
            continue
        count = section.get("count")
        b.rows(
            name,
            [
                Row(
                    title=str(item.get(title_field) or item.get("what") or ""),
                    detail=_text(item.get(detail_field)) if detail_field else None,
                )
                for item in section["items"]
                if isinstance(item, dict)
            ],
            total=count if isinstance(count, int) else None,
        )
        break


_BUILDERS = {
    "get_overview": _overview,
    "get_financial_summary": _finance,
    "get_breakdown": _breakdown,
    "get_day_schedule": _schedule,
    "get_queue_board": _queue,
    "list_listing_gaps": _gaps,
}


#: Words that ask for a panel, English and Arabic: such a panel is shown first.
_FOCUS_WORDS: dict[str, tuple[str, ...]] = {
    "next_up": ("next", "who is next", "who's next", "التالي", "الجاي", "مين بعده", "اللي بعده"),
    "free_gaps": ("gap", "gaps", "free", "فراغ", "فاضي", "فاضيه", "متاح"),
    "queue": ("queue", "line", "walk in", "walk-in", "wait", "الطابور", "الانتظار", "الدور"),
    "day": ("appointments", "today", "المواعيد", "اليوم"),
}


def _focus(message: str) -> set[str]:
    text = _normalise(message)
    return {title for title, words in _FOCUS_WORDS.items() if _names(text, words)}


def build_panels(reads: dict[str, dict[str, Any]], message: str = "") -> list[Panel]:
    """The panels for this turn's reads, at most `MAX_PANELS`.

    `reads` holds each tool's latest successful result, in the order they were
    read: the last read is the one the answer was most likely given from, so
    it comes first. A panel the question asks for ("who's next?") comes before
    all of them.
    """
    builder = _Builder()
    for name in reversed(list(reads)):
        build = _BUILDERS.get(name)
        if build is not None:
            build(builder, reads[name])
    focus = _focus(message) if message else set()
    ranked = sorted(builder.panels, key=lambda panel: panel.title not in focus)
    return ranked[:MAX_PANELS]
