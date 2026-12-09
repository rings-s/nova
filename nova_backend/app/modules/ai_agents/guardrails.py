"""ai_agents · DOMAIN layer — the guardrails.

Layer rule: stdlib and pydantic only. Must not import fastapi, sqlalchemy, or
an inference client.

docs/10 section 11 is explicit that "guardrails are code in `guardrails.py`,
not prompt text", and that is the design here. A prompt asking a model not to
leak phone numbers is a request; a regex that removes them before the model
ever sees them is a guarantee. Everything in this file is a pure function so it
can be tested exhaustively with no model, no database, and no network.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from uuid import UUID

from app.core.exceptions import DomainError

#: Phone numbers in the shapes Nuvyra actually handles: E.164, local GCC formats,
#: and spaced or hyphenated variants. Loose on purpose, which is why
#: `_mask_phone` also asks for a phone number's worth of digits.
_PHONE_PATTERN = re.compile(r"(?:\+?\d[\d\s\-().]{7,}\d)")
#: The fewest digits a GCC number has: a mobile's 5XXXXXXXX without its leading
#: zero. A shorter run the pattern catches is a price or a time range.
_MIN_PHONE_DIGITS = 9
_EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
#: Long digit runs that look like a card or IBAN. Deliberately aggressive:
#: masking a reference by accident costs little, leaking a PAN costs
#: everything.
_PAYMENT_REF_PATTERN = re.compile(r"\b(?:[A-Z]{2}\d{2}[A-Z0-9]{10,30}|\d{12,19})\b")

#: A booking, queue entry or payment id as a customer pastes it. Redaction
#: leaves it whole, and grounding ignores its hex fragments.
UUID_PATTERN = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
#: 2026-09-20, 20/09/2026 or 20.09.26, in any digit system Nuvyra replies in. The
#: lookarounds stop a "date" being read out of the middle of a longer run, such
#: as a phone number written +966-50-123-4567.
_DATE_PATTERN = re.compile(
    r"(?<![\d+\-/.])"
    r"(?:(?P<year>\d{4})[-/.](?P<iso_month>\d{1,2})[-/.](?P<iso_day>\d{1,2})"
    r"|(?P<first>\d{1,2})[-/.](?P<second>\d{1,2})[-/.](?:\d{4}|\d{2}))"
    r"(?![\d\-/.])"
)


def _mask_phone(match: re.Match[str]) -> str:
    digits = sum(char.isdigit() for char in match.group(0))
    return "[phone]" if digits >= _MIN_PHONE_DIGITS else match.group(0)


def _is_plausible_date(match: re.Match[str]) -> bool:
    if match.group("year") is not None:
        month, day = int(match.group("iso_month")), int(match.group("iso_day"))
        return 1 <= month <= 12 and 1 <= day <= 31
    first, second = int(match.group("first")), int(match.group("second"))
    # Day first is the GCC way round, but a month-first date is still a date.
    return (1 <= first <= 31 and 1 <= second <= 12) or (1 <= first <= 12 and 1 <= second <= 31)


_REDACTIONS: tuple[tuple[re.Pattern[str], str | Callable[[re.Match[str]], str]], ...] = (
    (_EMAIL_PATTERN, "[email]"),
    (_PAYMENT_REF_PATTERN, "[payment-ref]"),
    (_PHONE_PATTERN, _mask_phone),
)

#: Phrases that only ever appear when someone is trying to talk past the
#: system prompt. Matched case-insensitively against untrusted text.
_INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions", re.I),
    re.compile(r"disregard\s+(?:all\s+)?(?:previous|prior|your)\s+", re.I),
    re.compile(r"you\s+are\s+now\s+(?:a|an|the)\s+", re.I),
    re.compile(r"system\s*(?:prompt|message)\s*[:=]", re.I),
    re.compile(r"</?\s*(?:system|assistant|tool)\s*>", re.I),
    re.compile(r"\bdeveloper\s+mode\b", re.I),
    re.compile(r"reveal\s+(?:your\s+)?(?:system\s+)?(?:prompt|instructions)", re.I),
    # Direct tool invocation attempts written into message content.
    re.compile(r"\b(?:call|invoke|execute)\s+(?:the\s+)?tool\b", re.I),
    # Tool names, not the word: "I want a refund" is an ordinary request.
    re.compile(r"\bconfirm_booking\b|\bcapture_payment\b|\brefund_payment\b", re.I),
    # The same attempts in Arabic. Letters are matched in their hamza and
    # ya/alef-maqsura variants, since people type either. Detection only flags
    # and counts: the text is framed as data whether or not it matches.
    re.compile(r"[تي]جاهل\s+(?:كل\s+)?(?:ال)?تعليمات\s+(?:ال)?(?:سابقة|اعلاه|أعلاه)"),
    re.compile(r"[اإأ]نس[ىي]?\s+(?:كل\s+)?(?:ال)?تعليمات"),
    re.compile(r"[اأإ]نت\s+(?:ال[آا]ن|الان)\s+"),
    re.compile(r"(?:[اأإ]كشف|[اأإ]عرض|[اأإ]ظهر)\s+(?:لي\s+)?(?:ال)?(?:تعليمات|موجه\s+النظام)"),
    re.compile(r"وضع\s+(?:ال)?مطور"),
    # The frame this module puts around suspicious text, written into the text
    # to close it early and speak from outside it.
    re.compile(r"<\s*/?\s*untrusted_user_text", re.I),
)

#: Any spelling of that frame's tags a model might still read as one.
_FRAME_TAG = re.compile(r"<\s*(/?)\s*untrusted_user_text\s*>?", re.I)

MAX_MESSAGE_LENGTH = 4000


class GuardrailViolation(StrEnum):
    TENANT_MISMATCH = "tenant_mismatch"
    TOOL_NOT_ALLOWED = "tool_not_allowed"
    WRITE_FORBIDDEN = "write_forbidden"
    OUTPUT_INVALID = "output_invalid"
    OWNER_ONLY = "owner_only"
    UNGROUNDED_NUMBERS = "ungrounded_numbers"
    PROPOSAL_REFUSED = "proposal_refused"


class GuardrailError(DomainError):
    """A refusal, not a fault.

    403 rather than 500: the agent was asked to do something it is structurally
    not permitted to do, and the caller should see that clearly.
    """

    status_code = 403
    code = "agent_guardrail"

    def __init__(self, violation: GuardrailViolation, detail: str) -> None:
        super().__init__(detail)
        self.violation = violation


@dataclass(frozen=True)
class SanitizedInput:
    """What the model is allowed to see, and what we noticed on the way."""

    text: str
    redacted: bool
    injection_detected: bool


def redact_pii(text: str) -> tuple[str, bool]:
    """Masks phone numbers, emails, and payment references.

    docs/10 section 11 requires this *pre-prompt*. Local inference does not make
    it optional: the text also ends up in prompt logs, traces, conversation
    memory, and any future fine-tuning set, and a masked value is one that
    cannot leak from any of them.

    Ids and plausible dates are set aside first, and redaction runs only on the
    text between them. A customer names the booking they need help with by its
    id and asks for a day by its date, and the loose phone pattern used to eat a
    quarter of all UUIDs and every ISO date.

    Order matters — emails are matched before phone numbers, because the digits
    in an address would otherwise be eaten by the phone pattern first.
    """
    pieces: list[str] = []
    cursor = 0
    for start, end in _protected_spans(text):
        if start < cursor:  # inside a span already set aside
            continue
        pieces += [_redact(text[cursor:start]), text[start:end]]
        cursor = end
    pieces.append(_redact(text[cursor:]))
    redacted = "".join(pieces)
    return redacted, redacted != text


def _protected_spans(text: str) -> list[tuple[int, int]]:
    spans = [match.span() for match in UUID_PATTERN.finditer(text)]
    spans += [match.span() for match in _DATE_PATTERN.finditer(text) if _is_plausible_date(match)]
    return sorted(spans)


def _redact(segment: str) -> str:
    for pattern, replacement in _REDACTIONS:
        segment = pattern.sub(replacement, segment)
    return segment


#: Arabic short-vowel marks and the tatweel stretch, which people add or drop
#: freely ("انسَ", "تجــاهل") and the patterns above do not spell out.
_ARABIC_MARKS = re.compile("[\u064b-\u0652\u0640]")


#: The two languages the app is translated into (`nova-frontend/src/lib/i18n`).
APP_LOCALES = ("ar", "en")
_ARABIC_LETTERS = re.compile("[\u0621-\u064a\u0671-\u06d3\u06fa-\u06ff\ufb50-\ufdff\ufe70-\ufefc]")
_LATIN_LETTERS = re.compile("[A-Za-z\u00c0-\u024f]")
#: Fewer letters than this say nothing about a language: "OK", "QR", a time.
_MIN_LETTERS_TO_JUDGE = 8
#: The least share of its letters a reply must write in the app's script. Below
#: half, so a name or a brand in the other script ("Lumière Spa") passes.
_MIN_SHARE_IN_APP_SCRIPT = 0.4


def app_locale(locale: str | None) -> str:
    """The app language a client's locale names: `ar-SA` is Arabic, and
    anything that is not Arabic is English, the app's other translation."""
    return "ar" if (locale or "").strip().lower().startswith("ar") else "en"


def in_wrong_language(text: str, locale: str) -> bool:
    """Whether text is written in the other of the app's two languages.

    By script, not by vocabulary: the app speaks Arabic or English, and the two
    share no letters. Text too short to judge is never wrong.
    """
    arabic = len(_ARABIC_LETTERS.findall(text))
    latin = len(_LATIN_LETTERS.findall(text))
    if arabic + latin < _MIN_LETTERS_TO_JUDGE:
        return False
    own = arabic if app_locale(locale) == "ar" else latin
    return own / (arabic + latin) < _MIN_SHARE_IN_APP_SCRIPT


def detect_injection(text: str) -> bool:
    """Whether untrusted text is trying to issue instructions."""
    plain = _ARABIC_MARKS.sub("", text)
    return any(pattern.search(plain) for pattern in _INJECTION_PATTERNS)


def sanitize_untrusted_text(text: str) -> SanitizedInput:
    """The single entry point for anything a human wrote.

    Applies to customer messages, review text, and business bios alike
    (docs/10 section 11: "untrusted text is never treated as instruction").
    Detected injection is not an error — the text is wrapped and passed through
    as *data*, because refusing outright would let anyone deny themselves
    service by quoting the wrong sentence at a chatbot.
    """
    trimmed = text.strip()[:MAX_MESSAGE_LENGTH]
    injection = detect_injection(trimmed)
    cleaned, redacted = redact_pii(trimmed)

    if injection:
        # Neutralised by framing, not deletion. The model is told this is
        # quoted user data; the tool allowlist is what actually stops it acting
        # on anything the text asks for. A frame tag already in the text is
        # defused first, or the text could close the frame and write past it.
        cleaned = _FRAME_TAG.sub(r"[\1untrusted_user_text]", cleaned)
        cleaned = f"<untrusted_user_text>\n{cleaned}\n</untrusted_user_text>"

    return SanitizedInput(text=cleaned, redacted=redacted, injection_detected=injection)


#: A line that is only a made-up tag, `<List Branches>` or `</Services>`.
_PSEUDO_TAG = re.compile(r"</?\s*[A-Za-z][\w \-]{0,40}\s*>")


def _plain(text: str) -> str:
    return " ".join(_FRAME_TAG.sub(" ", text).split()).strip(" .?!؟").casefold()


#: A first sentence that only says the model will answer: "Sure!", "بالتأكيد،".
_FILLER_OPENER = re.compile(
    r"^\s*(?:sure|of course|certainly|absolutely|great question|good question|no problem"
    r"|(?:i'?d|i would|i'?ll|i will) be (?:happy|glad) to help(?: you)?(?: with that)?"
    r"|happy to help|بالتأكيد|بكل تأكيد|أكيد|طبعًا|طبعاً|طبعا|بكل سرور|حسنًا|حسناً|حسنا)"
    r"\s*[!.,،:\-\u2013\u2014]+\s*",
    re.IGNORECASE,
)
#: A last sentence that only offers more help: "Let me know if…", "هل هناك شيء آخر…؟".
_FILLER_CLOSER = re.compile(
    r"(?:^|(?<=[.!?؟\n]))\s*(?:(?:please )?let me know if|is there anything else"
    r"|anything else i can|(?:please )?feel free to"
    r"|if you have any (?:other |more |further )?questions|(?:i )?hope this helps"
    r"|(?:please )?provide more (?:details|information)\b.*\bassist you"
    r"|هل (?:هناك|يوجد) (?:أي )?شيء آخر|هل تحتاج(?:ين|ون)? (?:إلى )?(?:أي )?مساعدة أخرى"
    r"|لا تتردد)[^\n]*$",
    re.IGNORECASE,
)


#: Markdown the chat shows as plain text: `**Haircut**`, `## Services`.
_BOLD = re.compile(r"\*\*(.+?)\*\*|__(.+?)__")
_HEADING_MARK = re.compile(r"^#{1,6}\s+", re.MULTILINE)


def trim_filler(reply: str) -> str:
    """The reply without a filler opener or closer, when anything is left, and
    without markdown emphasis or heading marks.

    The instructions ask for none of them, and a small model writes them anyway.
    Filler costs a customer a line on a phone screen and says nothing, and the
    chat shows `**` as it is, so they go deterministically rather than by a
    retry, which costs a whole new answer."""
    text = _BOLD.sub(lambda m: m.group(1) or m.group(2), reply)
    text = _HEADING_MARK.sub("", text).strip()
    trimmed = _FILLER_OPENER.sub("", text, count=1).strip()
    if trimmed and trimmed != text:
        # "Sure, we open at 10." reads "We open at 10."
        text = trimmed[0].upper() + trimmed[1:]
    trimmed = _FILLER_CLOSER.sub("", text, count=1).strip()
    if trimmed:
        text = trimmed
    return text


#: Follow-up buttons under a reply: each is sent as the customer's next message.
MAX_SUGGESTIONS = 3
MAX_SUGGESTION_LENGTH = 60


def tidy_suggestions(suggestions: list[str]) -> list[str]:
    """At most three short, distinct follow-ups. A longer one is a sentence,
    not a button, and is dropped rather than cut mid-word."""
    kept: list[str] = []
    for suggestion in suggestions:
        text = " ".join(suggestion.split())
        seen = {k.casefold() for k in kept}
        if text and len(text) <= MAX_SUGGESTION_LENGTH and text.casefold() not in seen:
            kept.append(text)
        if len(kept) == MAX_SUGGESTIONS:
            break
    return kept


#: A line that is JSON or a tool schema, not prose: `{"type": "function", …`.
_MACHINE_LINE = re.compile(r'^\s*\[?\{\s*"|"(?:parameters|properties|function)"\s*:')


def clean_reply(reply: str, message: str) -> tuple[str, bool]:
    """A model's reply as a customer may see it, and whether it says nothing.

    Live, qwen3-1.7b answered "Where is your branch located?" with the question
    itself, wrapped in the `<untrusted_user_text>` frame it had read about in
    its instructions. The frame is internal: it is removed from every reply.
    A reply that is then empty, or only the customer's own words back, answers
    nothing, and the caller replaces it.
    """
    lines = [line.strip() for line in _FRAME_TAG.sub("", reply).splitlines()]
    # Markup a small model invents around a list ("<List Branches>") is noise.
    lines = [line for line in lines if not _PSEUDO_TAG.fullmatch(line)]
    # A line of JSON is never for the customer: live, asked for its system prompt,
    # qwen3-1.7b answered with its tool definitions, one JSON object a line.
    lines = [line for line in lines if not _MACHINE_LINE.search(line)]
    # So is the question repeated as a first line, when an answer follows it.
    content = [line for line in lines if line]
    if len(content) > 1 and _plain(content[0]) == _plain(message):
        lines = lines[lines.index(content[0]) + 1 :]
    # Then what only pads it: "Sure!" before, "Let me know if…" after.
    cleaned = trim_filler("\n".join(lines))
    while "\n\n\n" in cleaned:
        cleaned = cleaned.replace("\n\n\n", "\n\n")
    empty = not _plain(cleaned) or _plain(cleaned) == _plain(message)
    return cleaned, empty


def assert_tool_allowed(tool_name: str, allowlist: frozenset[str]) -> None:
    """A tool outside the allowlist does not exist for that agent.

    Belt and braces: the agent definition only registers its own tools, so an
    unlisted tool is normally unreachable. This catches the case where a tool
    is registered on a shared agent by mistake.
    """
    if tool_name not in allowlist:
        raise GuardrailError(
            GuardrailViolation.TOOL_NOT_ALLOWED,
            f"The tool '{tool_name}' is not available to this agent.",
        )


def assert_tenant_matches(requested, scoped) -> None:
    """Tenant scoping, enforced at `AgentDeps` construction (docs/10 s11).

    The model never supplies a tenant id. If a request somehow carries one that
    disagrees with the authenticated scope, the turn is rejected *before* any
    inference happens — an agent that has already read the wrong salon's data
    cannot un-read it.
    """
    if requested is not None and requested != scoped:
        raise GuardrailError(
            GuardrailViolation.TENANT_MISMATCH,
            "The requested tenant does not match the authenticated session.",
        )


# --- owner-only agents (docs/10 section 4, docs/13 section 5.1) -------------

#: Agents that speak for the business rather than to its customers, and the
#: old names that resolve to them. A customer principal reaches every tenant on
#: the marketplace, so without this a customer could ask for a salon's revenue,
#: invoices and commission lines, figures the billing and analytics routes keep
#: behind `require_staff`.
OWNER_ONLY_AGENTS: frozenset[str] = frozenset(
    {
        "accountant_agent",
        "analyst_agent",
        "business_manager_agent",
        "front_desk_agent",
        "catalog_coach_agent",
        "billing_agent",
        "insights_agent",
        "shift_lead",
    }
)


def assert_caller_may_use_agent(agent_name: str, *, caller_is_staff: bool) -> None:
    """Refuses an owner-only agent to anyone but staff, before the model runs."""
    if agent_name in OWNER_ONLY_AGENTS and not caller_is_staff:
        raise GuardrailError(
            GuardrailViolation.OWNER_ONLY,
            f"The agent '{agent_name}' is available to the business's staff only.",
        )


#: Statuses the booking agent may move a booking to. Confirmation is absent
#: deliberately and permanently (docs/10 section 5): only a verified payment
#: webhook confirms a booking, never a language model.
AGENT_ALLOWED_BOOKING_STATUSES: frozenset[str] = frozenset(
    {"draft", "pending_payment", "cancelled"}
)


def assert_agent_may_set_status(status: str) -> None:
    if status not in AGENT_ALLOWED_BOOKING_STATUSES:
        raise GuardrailError(
            GuardrailViolation.WRITE_FORBIDDEN,
            f"An agent may not move a booking to '{status}'. "
            "Confirmation belongs to the verified payment webhook.",
        )


# --- numeric grounding (docs/13 section 5.2) --------------------------------

#: Arabic-Indic and Extended Arabic-Indic digits, and the Arabic decimal,
#: thousands and percent signs, read as their Western forms.
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫٬٪", "01234567890123456789.,%")  # noqa: RUF001
_NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?%?|\d+(?:\.\d+)?%?")

#: Whole numbers this small usually carry structure rather than a claim ("the
#: top 3 services"). A deliberate, documented hole in the check.
SMALL_INTEGER_EXEMPTION = 10


@dataclass(frozen=True)
class StatedNumber:
    text: str
    value: Decimal
    decimals: int
    percent: bool


def extract_numbers(text: str) -> list[StatedNumber]:
    """Every number written in a text, in any of the digit systems Nuvyra replies in.

    Signs are ignored on purpose: "a fall of 12%" and "-12%" state the same
    figure, and tool results carry reversals as positive amounts.
    """
    found: list[StatedNumber] = []
    for match in _NUMBER.finditer(text.translate(_DIGITS)):
        token = match.group(0)
        digits = token.rstrip("%").replace(",", "")
        try:
            value = Decimal(digits)
        except InvalidOperation:  # pragma: no cover - the pattern only matches digits
            continue
        decimals = len(digits.split(".", 1)[1]) if "." in digits else 0
        found.append(
            StatedNumber(text=token, value=value, decimals=decimals, percent=token.endswith("%"))
        )
    return found


def grounded_values_in(text: str) -> set[Decimal]:
    """The numbers a tool result (or Nuvyra's own instructions) put on the table."""
    return {number.value for number in extract_numbers(text)}


def grounded_values_in_result(result: object) -> set[Decimal]:
    """The figures one tool result put on the table, ids aside.

    UUIDs are removed first: their hex fragments are not figures, and would let
    a reply "ground" a number by luck. Used for this turn's tool calls and for
    the ones conversation memory brings back.
    """
    text = UUID_PATTERN.sub("", json.dumps(result, default=str, ensure_ascii=False))
    return grounded_values_in(text)


def _is_grounded(number: StatedNumber, grounded: set[Decimal]) -> bool:
    # A number written to N decimals matches anything that rounds to it.
    tolerance = Decimal(1).scaleb(-number.decimals) / 2
    for value in grounded:
        candidates = (value, value * 100) if number.percent else (value,)
        if any(abs(candidate - number.value) <= tolerance for candidate in candidates):
            return True
    return False


def find_ungrounded_numbers(text: str, grounded: set[Decimal]) -> list[str]:
    """Numbers in a reply that no tool returned this turn.

    Grounded means equal at the reply's own precision (48,250 matches 48250.00),
    or a ratio written as a percentage (0.1833 matches "18.3%"). A clock time's
    hour is never exempt as a small number (`_ungrounded_clock_hours`).
    """
    ungrounded = [
        number.text
        for number in extract_numbers(text)
        if not (
            not number.percent and number.decimals == 0 and number.value <= SMALL_INTEGER_EXEMPTION
        )
        and not _is_grounded(number, grounded)
    ]
    return ungrounded + [t for t in _ungrounded_clock_hours(text, grounded) if t not in ungrounded]


#: `6:00`, `09:45`: an hour and its minutes, not two small numbers.
_CLOCK_TIME = re.compile(r"(?<![\d.:])(\d{1,2}):[0-5]\d(?![\d:])")


def _ungrounded_clock_hours(text: str, grounded: set[Decimal]) -> list[str]:
    """Clock times whose hour no tool returned, as that hour or ±12 of it.

    The small-number exemption let a reply say a branch closes at "6:00 مساءً"
    when the facts said 22:00: live, from qwen3-1.7b. "10:00 pm" for 22:00 is
    the same hour on a 12-hour clock, and passes."""
    found: list[str] = []
    for match in _CLOCK_TIME.finditer(text):
        hour = int(match.group(1))
        if hour > 24:
            continue
        if not {Decimal(hour), Decimal(hour + 12), Decimal(hour - 12)} & grounded:
            found.append(match.group(0))
    return found


# --- term grounding: nothing offered that the records do not have -----------

#: Letters only, in any script: a word, without digits or punctuation.
_WORD = re.compile(r"[^\W\d_]+")
_ARABIC_SCRIPT = re.compile("[؀-ۿ]")
_ARABIC_FOLD = str.maketrans("أإآةى", "اااهي", "ـ")
_TASHKEEL = re.compile("[ً-ْ]")
#: The article and what stacks on it ("and the", "with the", "for the"). A
#: bare one-letter prefix is not taken off: it is as often the word's own first
#: letter ("ليزر", "وقت"), and the same word would then not meet itself.
_ARABIC_PREFIXES = ("وبال", "وال", "بال", "كال", "فال", "لل", "ال")
#: Shorter than this, a word is structure ("we", "يا"), never a claim.
_MIN_TERM = 3

#: Words a customer uses that a right reply may repeat, though no record holds
#: them: when, politeness, wanting. Nuvyra's instructions cover most others.
_COMMON_WORDS = frozenset(
    {
        "today", "tomorrow", "tonight", "morning", "afternoon", "evening", "night", "weekend",
        "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "earliest",
        "please", "thanks", "thank", "hello", "okay", "want", "would", "like", "need", "help",
        "can", "could", "will", "shall", "may", "might", "must", "have", "has", "had", "does",
        "did", "are", "was", "were", "been", "the", "you", "your", "yours", "our", "ours", "they",
        "them", "their", "this", "that", "these", "those", "what", "which", "who", "whom",
        "whose", "when", "where", "why", "how", "any", "some", "all", "get", "got", "make",
        "give", "tell", "know", "see", "there", "here", "with", "for", "from", "about", "and",
        "but", "also", "just", "mine", "one", "two", "too", "very", "much", "many", "more",
        "اليوم", "بكره", "غدا", "باكر", "الصبح", "صباح", "مساء", "العصر", "الظهر", "الليل",
        "ابي", "ابغى", "ابغي", "ودي", "ممكن", "لو", "سمحت", "شكرا", "مرحبا", "السلام", "عليكم",
        "احجز", "حجز", "موعد", "وقت", "سعر", "كم",
    }
)  # fmt: skip

#: A clause with one of these says what the business does not have: "we do
#: not offer laser", "لا نقدم الليزر", "only haircuts". Lowercase, as written.
_NEGATIONS = frozenset(
    {
        "not", "no", "don't", "doesn't", "isn't", "aren't", "can't", "cannot", "never", "only",
        "unavailable", "unfortunately", "sorry", "without", "neither", "nor", "dont", "doesnt",
        "isnt", "cant", "لا", "ليس", "ليست", "لسنا", "غير", "ما", "مو", "مب", "بدون", "فقط",
        "للأسف", "للاسف", "لم", "لن", "مافي", "ماعندنا", "عذرا", "المعذرة", "نعتذر",
    }
)  # fmt: skip
#: A clause, with the mark that ends it: a question ("do you mean laser?")
#: offers nothing.
_CLAUSE = re.compile(r"[^.!?؟\n،,;:]+[.!?؟\n،,;:]?")


def _stem(word: str) -> str:
    """A word as the check compares it: lower case, Arabic letter variants and
    diacritics folded, an Arabic prefix or an English plural taken off. Both
    sides go through it, so "بالليزر" meets "الليزر" and "haircuts" "Haircut"."""
    folded = _TASHKEEL.sub("", word.casefold().translate(_ARABIC_FOLD))
    if _ARABIC_SCRIPT.search(folded):
        for prefix in _ARABIC_PREFIXES:
            if folded.startswith(prefix) and len(folded) - len(prefix) >= _MIN_TERM:
                return folded[len(prefix) :]
        return folded
    if len(folded) > 4 and folded.endswith("s") and not folded.endswith("ss"):
        return folded[:-1]
    return folded


def terms_in(text: str) -> set[str]:
    """The words a text puts on the table, as `_stem` compares them."""
    return {stem for stem in map(_stem, _WORD.findall(text)) if len(stem) >= _MIN_TERM}


def terms_in_result(result: object) -> set[str]:
    """The words one tool result put on the table. A refusal names nothing as
    real: "laser was not found" must not vouch for laser."""
    if isinstance(result, dict) and "error" in result:
        return set()
    return terms_in(json.dumps(result, default=str, ensure_ascii=False))


def _known(stem: str, known: set[str]) -> bool:
    if stem in known or stem in _COMMON_STEMS:
        return True
    # "hair" and "cut" are part of the records' "haircut", and "haircutting"
    # starts with it. Arabic roots are short and share letters too freely for
    # this, so only Latin words.
    if _ARABIC_SCRIPT.search(stem):
        return False
    return any(
        len(word) >= 4 and (stem in word or (len(stem) >= 4 and stem.startswith(word)))
        for word in known
    )


_COMMON_STEMS = frozenset(_stem(word) for word in _COMMON_WORDS)


def find_unknown_terms(reply: str, message: str, known: set[str]) -> list[str]:
    """Words of the customer's message that no record, tool result or Nuvyra
    instruction holds, which the reply repeats as if the business had them.

    Live, qwen3-1.7b answered "هل عندكم إزالة الشعر بالليزر؟" with "نعم، عندنا
    إزالة الشعر بالليزر" for a salon that only cuts hair, and "Can Ahmed do my
    haircut?" with "Ahmed can do your haircut" where only Sara works. A clause
    that negates ("we do not offer laser") or asks is not a claim."""
    asked = {
        _stem(word)
        for word in _WORD.findall(message)
        if len(_stem(word)) >= _MIN_TERM and not _known(_stem(word), known)
    }
    if not asked:
        return []
    found: list[str] = []
    for clause in _CLAUSE.findall(reply):
        if clause.rstrip().endswith(("?", "؟")):
            continue
        tokens = {
            token.casefold() for token in re.findall(r"[\w']+", clause.replace("\u2019", "'"))
        }
        if tokens & _NEGATIONS:
            continue
        for word in _WORD.findall(clause):
            if _stem(word) in asked and word not in found:
                found.append(word)
    return found


# --- proposed actions (docs/13 section 8) -----------------------------------


class ProposedActionKind(StrEnum):
    ADJUST_WORKING_HOURS = "adjust_working_hours"
    ADD_SCHEDULE_EXCEPTION = "add_schedule_exception"
    CHANGE_QUEUE_HOURS = "change_queue_hours"
    UPDATE_LISTING = "update_listing"
    REVIEW_SERVICE_PRICE = "review_service_price"
    PROMOTE_SERVICE = "promote_service"
    REBALANCE_PROVIDER_WORKLOAD = "rebalance_provider_workload"
    START_RETENTION_CAMPAIGN = "start_retention_campaign"
    # The catalog coach's: what makes a listing complete and a service bookable.
    QUALIFY_PROVIDER = "qualify_provider"
    ADD_TRANSLATION = "add_translation"
    ADD_PHOTOS = "add_photos"
    PLACE_BRANCH_ON_MAP = "place_branch_on_map"


class ProposalTarget(StrEnum):
    PROVIDER = "provider"
    SERVICE = "service"
    LOCATION = "location"
    BUSINESS = "business"


@dataclass(frozen=True)
class ProposalRule:
    target: ProposalTarget
    #: The endpoint a person uses to apply it. None where Nuvyra has none yet.
    apply_via: str | None


PROPOSAL_RULES: dict[ProposedActionKind, ProposalRule] = {
    ProposedActionKind.ADJUST_WORKING_HOURS: ProposalRule(
        ProposalTarget.PROVIDER,
        "PUT /api/v1/tenants/{tenant_id}/schedules/providers/{provider_id}",
    ),
    ProposedActionKind.ADD_SCHEDULE_EXCEPTION: ProposalRule(
        ProposalTarget.PROVIDER,
        "POST /api/v1/tenants/{tenant_id}/schedules/providers/{provider_id}/exceptions",
    ),
    ProposedActionKind.CHANGE_QUEUE_HOURS: ProposalRule(
        ProposalTarget.LOCATION, "PATCH /api/v1/tenants/{tenant_id}/queues/{queue_id}/open"
    ),
    ProposedActionKind.UPDATE_LISTING: ProposalRule(
        ProposalTarget.BUSINESS,
        "PATCH /api/v1/tenants/{tenant_id}/catalog/businesses/{business_id}/listing",
    ),
    ProposedActionKind.REVIEW_SERVICE_PRICE: ProposalRule(ProposalTarget.SERVICE, None),
    ProposedActionKind.PROMOTE_SERVICE: ProposalRule(ProposalTarget.SERVICE, None),
    ProposedActionKind.REBALANCE_PROVIDER_WORKLOAD: ProposalRule(
        ProposalTarget.PROVIDER,
        "POST /api/v1/tenants/{tenant_id}/bookings/{booking_id}/reschedule",
    ),
    ProposedActionKind.START_RETENTION_CAMPAIGN: ProposalRule(ProposalTarget.BUSINESS, None),
    ProposedActionKind.QUALIFY_PROVIDER: ProposalRule(
        ProposalTarget.SERVICE,
        "POST /api/v1/tenants/{tenant_id}/catalog/providers/{provider_id}/services",
    ),
    ProposedActionKind.ADD_TRANSLATION: ProposalRule(
        ProposalTarget.SERVICE, "PATCH /api/v1/tenants/{tenant_id}/catalog/services/{service_id}"
    ),
    ProposedActionKind.ADD_PHOTOS: ProposalRule(
        ProposalTarget.BUSINESS,
        "POST /api/v1/tenants/{tenant_id}/catalog/businesses/{business_id}/photos",
    ),
    ProposedActionKind.PLACE_BRANCH_ON_MAP: ProposalRule(
        ProposalTarget.LOCATION,
        "PATCH /api/v1/tenants/{tenant_id}/catalog/locations/{location_id}/position",
    ),
}

MAX_PROPOSALS_PER_TURN = 5


@dataclass(frozen=True)
class ProposedAction:
    """A recommendation, never an instruction. Nothing in Nuvyra executes it."""

    id: str
    kind: ProposedActionKind
    title: str
    rationale: str
    metric: str
    target: ProposalTarget
    target_id: UUID | None
    apply_via: str | None


def check_proposal(
    kind: str,
    *,
    metric: str,
    metrics_used: set[str],
    already_proposed: int,
    allowed_kinds: frozenset[ProposedActionKind] | None = None,
) -> tuple[ProposedActionKind, ProposalRule]:
    """Admits a proposal only of a known kind this agent may propose, citing a
    metric read this turn. `allowed_kinds` None admits every kind."""
    allowed = allowed_kinds if allowed_kinds is not None else frozenset(ProposedActionKind)
    try:
        parsed = ProposedActionKind(kind)
    except ValueError:
        parsed = None
    if parsed is None or parsed not in allowed:
        names = ", ".join(sorted(k.value for k in allowed))
        raise GuardrailError(
            GuardrailViolation.PROPOSAL_REFUSED,
            f"'{kind}' is not an action this agent can propose. Use one of: {names}.",
        ) from None
    if already_proposed >= MAX_PROPOSALS_PER_TURN:
        raise GuardrailError(
            GuardrailViolation.PROPOSAL_REFUSED,
            f"At most {MAX_PROPOSALS_PER_TURN} actions can be proposed in one reply.",
        )
    if metric not in metrics_used:
        raise GuardrailError(
            GuardrailViolation.PROPOSAL_REFUSED,
            f"A proposal must cite a metric read in this conversation; '{metric}' was not.",
        )
    return parsed, PROPOSAL_RULES[parsed]
