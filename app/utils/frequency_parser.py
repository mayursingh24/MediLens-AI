"""Shared, framework-independent medication frequency parsing and formatting helpers.

Safety rules enforced across OCR/LLM extraction (`json_parser.py`), display
(`Medicine.display_frequency`), and reminder scheduling (`schedule_service.py`):
- Never invent a default slot (returns ``None`` when absent, ambiguous, or contradictory).
- Reject PRN/SOS/"as needed", non-daily intervals (weekly/monthly/every N hours),
  alternate-day regimens, and calendar dates (e.g. ``2026-10-01``).
- Match Latin/English abbreviations on token boundaries only so words like
  ``"after food"`` (contains ``"od"``) or ``"months"`` (contains ``"hs"``) never
  trigger false schedules.
- Match both 3-part (M-A-N) and 4-part (M-A-E-N) hyphenated notations with exact
  numeric boundaries so ``"1-1-1-1"`` is never truncated to ``"1-1-1"`` and
  ``"1-0-0-1"`` is never truncated to ``"0-0-1"``.
"""

import re
from typing import Optional, Tuple

SlotTuple = Tuple[float, float, float, float]

# Reject non-daily, conditional, or interval-based dosing qualifiers that cannot
# be safely converted into fixed daily circadian reminders without human review.
_NON_DAILY_OR_PRN_RE = re.compile(
    r"(?<![a-z.])(?:"
    r"p\.?r\.?n\.?|"
    r"s\.?o\.?s\.?|"
    r"stat|"
    r"e\.?o\.?d\.?|"
    r"every\s+other\s+day|"
    r"once\s+in\s+\d+\s*(?:d|days?|wk|wks|week|weeks|mo|month|months)|"
    r"as\s+needed|"
    r"if\s+needed|"
    r"only\s+if|"
    r"if\s+(?:fever|pain|headache|cough|nausea|vomiting|required|symptoms?)|"
    r"when\s+needed|"
    r"when\s+required|"
    r"as\s+required|"
    r"as\s+directed|"
    r"alternat(?:e|ing)\s+days?|"
    r"weekly|"
    r"per\s+week|"
    r"a\s+week|"
    r"monthly|"
    r"per\s+month|"
    r"a\s+month|"
    r"hourly|"
    r"every\s+\d+\s*(?:h|hr|hrs|hour|hours|wk|wks|week|weeks|mo|month|months|d|days?)|"
    r"q\d+h"
    r")(?![a-z])",
    re.IGNORECASE,
)

# Guard against ISO/regional calendar dates accidentally placed in frequency text.
_DATE_RE = re.compile(
    r"(?<!\d)(?:\d{4}\s*-\s*\d{1,2}\s*-\s*\d{1,2}|\d{1,2}\s*-\s*\d{1,2}\s*-\s*\d{4})(?!\d)"
)

# Exact 3-part (M-A-N) or 4-part (M-A-E-N) numeric pattern bounded away from digits, slashes, and hyphens.
# Excluding '/' prevents '1/2-0-1/2' from partially matching '2-0-1'.
_HYPHENATED_RE = re.compile(
    r"(?<![\d./-])(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)"
    r"(?:\s*-\s*(\d+(?:\.\d+)?))?(?![\d./-])"
)

# Ordered token-bounded circadian/Latin frequency patterns.
_KEYWORD_PATTERNS: Tuple[Tuple[re.Pattern, SlotTuple], ...] = (
    (
        re.compile(
            r"(?<![a-z.])(?:q\.?i\.?d\.?|4\s*times(?:\s+(?:daily|a\s+day))?|four\s+times(?:\s+(?:daily|a\s+day))?)(?![a-z])",
            re.IGNORECASE,
        ),
        (1.0, 1.0, 1.0, 1.0),
    ),
    (
        re.compile(
            r"(?<![a-z.])(?:t\.?d\.?s\.?|t\.?i\.?d\.?|thrice(?:\s+(?:daily|a\s+day))?|3\s*times(?:\s+(?:daily|a\s+day))?|three\s+times(?:\s+(?:daily|a\s+day))?)(?![a-z])",
            re.IGNORECASE,
        ),
        (1.0, 1.0, 0.0, 1.0),
    ),
    (
        re.compile(
            r"(?<![a-z.])(?:b\.?d\.?|b\.?i\.?d\.?|twice(?:\s+(?:daily|a\s+day))?|2\s*times(?:\s+(?:daily|a\s+day))?|two\s+times(?:\s+(?:daily|a\s+day))?)(?![a-z])",
            re.IGNORECASE,
        ),
        (1.0, 0.0, 0.0, 1.0),
    ),
    (
        re.compile(
            r"(?<![a-z.])(?:h\.?s\.?|at\s+bedtime|bedtime|night\s+only|every\s+night|at\s+night|nightly)(?![a-z])",
            re.IGNORECASE,
        ),
        (0.0, 0.0, 0.0, 1.0),
    ),
    (
        re.compile(
            r"(?<![a-z.])(?:o\.?d\.?|once\s+daily|once\s+a\s+day|1\s*time(?:\s+(?:daily|a\s+day))?|morning\s+only|every\s+morning|in\s+the\s+morning)(?![a-z])",
            re.IGNORECASE,
        ),
        (1.0, 0.0, 0.0, 0.0),
    ),
    (
        re.compile(
            r"(?<![a-z.])(?:noon|afternoon\s+only|every\s+afternoon|in\s+the\s+afternoon)(?![a-z])",
            re.IGNORECASE,
        ),
        (0.0, 1.0, 0.0, 0.0),
    ),
    (
        re.compile(
            r"(?<![a-z.])(?:evening\s+only|every\s+evening|in\s+the\s+evening)(?![a-z])",
            re.IGNORECASE,
        ),
        (0.0, 0.0, 1.0, 0.0),
    ),
)

_EXACT_SLOT_KEYWORDS = {
    "morning": (1.0, 0.0, 0.0, 0.0),
    "afternoon": (0.0, 1.0, 0.0, 0.0),
    "evening": (0.0, 0.0, 1.0, 0.0),
    "night": (0.0, 0.0, 0.0, 1.0),
}


def format_dose_number(val: Optional[float]) -> str:
    """Format a slot dose concisely without truncating fractional values (e.g. 1.0 -> '1', 0.5 -> '0.5')."""
    if val is None:
        return "0"
    num = float(val)
    if num.is_integer():
        return str(int(num))
    return f"{num:g}"


def format_slot_frequency(
    morning: Optional[float],
    afternoon: Optional[float],
    evening: Optional[float],
    night: Optional[float],
) -> Optional[str]:
    """Build canonical hyphenated frequency text preserving evening and fractional doses.

    Returns 4-part ``M-A-E-N`` when evening > 0, else 3-part ``M-A-N``, or ``None``
    when no positive slot dose is recorded.
    """
    slots = (morning, afternoon, evening, night)
    if not any(s is not None and s > 0 for s in slots):
        return None
    m_str = format_dose_number(morning or 0.0)
    a_str = format_dose_number(afternoon or 0.0)
    e_val = evening or 0.0
    n_str = format_dose_number(night or 0.0)
    if e_val > 0:
        return f"{m_str}-{a_str}-{format_dose_number(e_val)}-{n_str}"
    return f"{m_str}-{a_str}-{n_str}"


def parse_frequency_pattern(freq_str: Optional[str]) -> Optional[Tuple[SlotTuple, bool]]:
    """Parse an explicit, unambiguous daily frequency string.

    Returns ``((morning, afternoon, evening, night), is_explicit_numeric)`` or ``None``
    when the text is missing, ambiguous, contradictory, date-like, PRN/SOS, or non-daily.
    """
    if not freq_str or not isinstance(freq_str, str):
        return None
    f_clean = re.sub(r"\s+", " ", freq_str.lower()).strip()
    if not f_clean:
        return None

    if _NON_DAILY_OR_PRN_RE.search(f_clean):
        return None

    if f_clean in _EXACT_SLOT_KEYWORDS:
        return _EXACT_SLOT_KEYWORDS[f_clean], False

    if _DATE_RE.search(f_clean):
        return None

    numeric_slots = set()
    for match in _HYPHENATED_RE.finditer(f_clean):
        m = float(match.group(1))
        a = float(match.group(2))
        if match.group(4) is not None:
            e = float(match.group(3))
            n = float(match.group(4))
        else:
            e = 0.0
            n = float(match.group(3))
        if any(v > 0 for v in (m, a, e, n)):
            numeric_slots.add((m, a, e, n))
        else:
            return None

    if len(numeric_slots) > 1:
        return None

    keyword_slots = set()
    for pattern, slots in _KEYWORD_PATTERNS:
        if pattern.search(f_clean):
            keyword_slots.add(slots)

    if len(keyword_slots) > 1:
        return None

    if numeric_slots:
        chosen_numeric = next(iter(numeric_slots))
        # Reject contradictory text such as "1-0-1 (TDS)" where numeric and Latin notation disagree.
        if keyword_slots and next(iter(keyword_slots)) != chosen_numeric:
            # Allow unit-scaled numeric forms only when active slot positions match, e.g. "2-0-2 (BD)".
            kw_pattern = tuple(v > 0 for v in next(iter(keyword_slots)))
            num_pattern = tuple(v > 0 for v in chosen_numeric)
            if kw_pattern != num_pattern:
                return None
        return chosen_numeric, True

    if keyword_slots:
        return next(iter(keyword_slots)), False

    return None


def parse_explicit_slots_from_frequency(freq_str: Optional[str]) -> Optional[SlotTuple]:
    """Return ``(morning, afternoon, evening, night)`` tuple for unambiguous daily notation, else ``None``."""
    parsed = parse_frequency_pattern(freq_str)
    return parsed[0] if parsed else None
