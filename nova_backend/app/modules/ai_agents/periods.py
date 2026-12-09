"""ai_agents · named periods, resolved to dates before the model runs.

"Last month" and "this week" are where a small model's answer goes wrong
without any figure being made up: it computes the dates itself, gets them
wrong, and quotes the right metric for the wrong days. So the dates are worked
out here, in the business's own timezone with the GCC week (Sunday first),
and the model copies them into a tool call.

Pure: no I/O. The service adds `periods_note` to a staff agent's instructions
after the grounding scan, so these dates ground nothing by themselves. A figure
for a period is grounded by the tool result that read it.
"""

import re
from datetime import date, timedelta

#: `date.weekday()` of the GCC week's first day.
_SUNDAY = 6


def _month_start(day: date) -> date:
    return day.replace(day=1)


def named_periods(today: date) -> list[tuple[str, date, date]]:
    """Each period a person names, as inclusive local dates, ending no later than today."""
    week_start = today - timedelta(days=(today.weekday() - _SUNDAY) % 7)
    month_start = _month_start(today)
    last_month_end = month_start - timedelta(days=1)
    return [
        ("today", today, today),
        ("yesterday", today - timedelta(days=1), today - timedelta(days=1)),
        ("this week (from Sunday)", week_start, today),
        ("last week", week_start - timedelta(days=7), week_start - timedelta(days=1)),
        ("this month", month_start, today),
        ("last month", _month_start(last_month_end), last_month_end),
        ("the last 30 days", today - timedelta(days=29), today),
        ("the last 90 days", today - timedelta(days=89), today),
        ("this year", today.replace(month=1, day=1), today),
        (
            "last year",
            today.replace(year=today.year - 1, month=1, day=1),
            today.replace(year=today.year - 1, month=12, day=31),
        ),
    ]


#: How people name each period, in English and Arabic (Saudi words too), keyed
#: by its `named_periods` name. Matched as whole words after `_normalise`.
_PERIOD_WORDS: dict[str, tuple[str, ...]] = {
    "last month": (
        "last month",
        "previous month",
        "past month",
        "الشهر الماضي",
        "الشهر السابق",
        "الشهر الفايت",
        "الشهر الفائت",
        "الشهر اللي فات",
    ),
    "this month": ("this month", "current month", "هذا الشهر", "الشهر الحالي", "هالشهر"),
    "last week": (
        "last week",
        "previous week",
        "past week",
        "الاسبوع الماضي",
        "الاسبوع السابق",
        "الاسبوع اللي فات",
        "الاسبوع الفايت",
    ),
    "this week (from sunday)": ("this week", "current week", "هذا الاسبوع", "هالاسبوع"),
    "yesterday": ("yesterday", "امس", "البارحه"),
    "today": ("today", "اليوم"),
    "the last 30 days": (
        "last 30 days",
        "past 30 days",
        "30 days",
        "اخر 30 يوم",
        "اخر 30 يوما",
        "30 يوم",
    ),
    "the last 90 days": (
        "last 90 days",
        "past 90 days",
        "90 days",
        "last 3 months",
        "past 3 months",
        "last three months",
        "اخر 90 يوم",
        "اخر 3 اشهر",
        "اخر ثلاثه اشهر",
        "90 يوم",
    ),
    "this year": ("this year", "هذه السنه", "هذا العام", "هالسنه", "السنه الحاليه"),
    "last year": ("last year", "previous year", "السنه الماضيه", "العام الماضي", "السنه اللي فاتت"),
}
#: The one day ahead a schedule is asked about.
_TOMORROW_WORDS = ("tomorrow", "غدا", "بكره", "باكر")

#: Hamza and taa marbuta variants as their plain letters, Arabic-Indic digits as
#: Western ones, tatweel removed.
_ARABIC_FOLD = str.maketrans("أإآةى٠١٢٣٤٥٦٧٨٩", "اااهي0123456789", "ـ")  # noqa: RUF001
_TASHKEEL = re.compile("[ً-ْ]")


def _normalise(text: str) -> str:
    """Lower case, Arabic letter variants and digits folded, no diacritics or tatweel,
    punctuation as spaces: "الشهرِ الماضي؟" and "الشهر الماضي" read alike."""
    folded = _TASHKEEL.sub("", text.casefold().translate(_ARABIC_FOLD))
    return " " + " ".join(re.sub(r"[^\w\s]", " ", folded).split()) + " "


def _names(text: str, words: tuple[str, ...]) -> bool:
    """Whether the normalised text says one of these words, as whole words. An
    Arabic one may carry a one-letter prefix ("بالشهر الماضي", "وامس"), but not
    any letter: "امس" is in "خامس" (fifth)."""
    return any(
        re.search(rf"\s[وبلفك]?{re.escape(_normalise(word).strip())}\s", text) for word in words
    )


def asked_period(message: str, today: date) -> tuple[str, date, date] | None:
    """The one period a question names, as `named_periods` gives it, or None.

    None when it names none, or more than one ("this month against last
    month"): the model then chooses its own reads. Read so the server can
    fetch that period before the model runs. Live, qwen3-1.7b answered "last
    month" with the preloaded last 30 days instead of calling the tool."""
    text = _normalise(message)
    found = [name for name, words in _PERIOD_WORDS.items() if _names(text, words)]
    if len(found) != 1:
        return None
    by_name = {name.casefold(): (name, start, end) for name, start, end in named_periods(today)}
    return by_name[found[0]]


def asked_day(message: str, today: date) -> date | None:
    """The one day a schedule question names (today, tomorrow or yesterday), or None."""
    text = _normalise(message)
    days = {
        today + timedelta(days=1): _names(text, _TOMORROW_WORDS),
        today: _names(text, _PERIOD_WORDS["today"]),
        today - timedelta(days=1): _names(text, _PERIOD_WORDS["yesterday"]),
    }
    named = [day for day, said in days.items() if said]
    return named[0] if len(named) == 1 else None


def periods_note(today: date) -> str:
    """The periods as the instructions give them: pass these dates, never your own."""
    lines = [
        f"Periods, in this business's local dates (today is {today.isoformat()}). When the "
        "question names one, pass exactly these dates as date_from and date_to, and say the "
        "period in your reply. With no period named, use the last 30 days:"
    ]
    lines += [
        f"- {name}: {start.isoformat()} to {end.isoformat()}"
        for name, start, end in named_periods(today)
    ]
    # Ahead, not a report: the one day a schedule is asked about besides today.
    lines.append(f"- tomorrow (a day's schedule only): {(today + timedelta(days=1)).isoformat()}")
    return "\n".join(lines)
