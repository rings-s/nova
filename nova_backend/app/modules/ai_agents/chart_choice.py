"""ai_agents · the chart a question asks for, chosen before the model is trusted to.

A small model offers a chart ("would you like a chart?") instead of drawing
one: live, qwen3-1.7b answered "how are bookings going this quarter?" with text
and never called `render_chart`. An agent with `AgentSpec.auto_chart` therefore
gets one drawn by the service when its answer came without any: the chart the
question's words name, else the agent's default.

Pure: no I/O. Matching reuses `periods`' normalisation, so Arabic letter
variants, diacritics and a one-letter prefix ("بالخدمات") read alike.
"""

from app.modules.ai_agents.periods import _names, _normalise
from app.modules.analytics.domain import ChartId

#: Words that name each chart, English and Arabic (Saudi words too), most
#: specific first: the first chart whose words the question says is drawn.
_CHART_WORDS: tuple[tuple[ChartId, tuple[str, ...]], ...] = (
    (
        ChartId.BOOKINGS_FORECAST,
        ("forecast", "predict", "next month", "توقع", "توقعات", "الشهر الجاي", "الشهر القادم"),
    ),
    (
        ChartId.PEAK_HOURS,
        (
            "busiest",
            "busy hours",
            "peak",
            "quiet hours",
            "ساعات الذروه",
            "الذروه",
            "اوقات الزحمه",
            "الزحمه",
            "ازحم",
        ),
    ),
    (
        ChartId.PROVIDER_UTILIZATION,
        ("utilization", "utilisation", "how busy are", "اشغال", "انشغال"),
    ),
    (
        ChartId.REVENUE_BY_PROVIDER,
        (
            "provider",
            "providers",
            "staff",
            "stylist",
            "stylists",
            "مختص",
            "المختصين",
            "الموظفين",
            "الموظفات",
        ),
    ),
    (ChartId.REVENUE_BY_LOCATION, ("branch", "branches", "location", "فرع", "الفروع")),
    (
        ChartId.REVENUE_BY_SERVICE,
        ("service", "services", "treatment", "خدمه", "الخدمات"),
    ),
    (
        ChartId.NEW_VS_RETURNING,
        ("new customers", "returning", "repeat", "عملاء جدد", "العملاء الجدد", "العائدين"),
    ),
    (ChartId.RETENTION_COHORTS, ("retention", "cohort", "الاحتفاظ", "يرجعون")),
    (
        ChartId.SOURCE_MIX,
        ("source", "sources", "marketplace", "where do", "مصدر", "مصادر", "منين"),
    ),
    (
        ChartId.BOOKING_OUTCOMES,
        ("no show", "no-show", "cancellation", "cancellations", "الغاء", "الالغاءات", "تغيب"),
    ),
    (ChartId.QUEUE_WAIT_TIMES, ("queue", "wait", "walk in", "الطابور", "الانتظار")),
    (
        ChartId.REVENUE_TREND,
        ("revenue", "income", "earn", "earned", "sales", "الدخل", "الايرادات", "المبيعات", "دخل"),
    ),
    (
        ChartId.BOOKINGS_TREND,
        ("booking", "bookings", "trend", "حجز", "الحجوزات", "حجوزات"),
    ),
)


def asked_chart(message: str, allowed: frozenset[ChartId]) -> ChartId | None:
    """The first chart among `allowed` whose words the question says, or None."""
    text = _normalise(message)
    for chart_id, words in _CHART_WORDS:
        if chart_id in allowed and _names(text, words):
            return chart_id
    return None
