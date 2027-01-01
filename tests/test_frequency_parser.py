"""Unit tests for the shared medication frequency parser and formatter."""

import importlib.util
from pathlib import Path

import pytest

try:
    from app.utils.frequency_parser import (
        format_dose_number,
        format_slot_frequency,
        parse_explicit_slots_from_frequency,
        parse_frequency_pattern,
    )
except ModuleNotFoundError as exc:
    if exc.name != "flask":
        raise
    _MODULE_PATH = (
        Path(__file__).resolve().parent.parent / "app" / "utils" / "frequency_parser.py"
    )
    _SPEC = importlib.util.spec_from_file_location("frequency_parser", _MODULE_PATH)
    _MOD = importlib.util.module_from_spec(_SPEC)
    _SPEC.loader.exec_module(_MOD)
    format_dose_number = _MOD.format_dose_number
    format_slot_frequency = _MOD.format_slot_frequency
    parse_explicit_slots_from_frequency = _MOD.parse_explicit_slots_from_frequency
    parse_frequency_pattern = _MOD.parse_frequency_pattern


@pytest.mark.parametrize(
    ("freq", "expected_slots", "expected_numeric"),
    [
        # 3-part hyphenated patterns
        ("1-0-0", (1.0, 0.0, 0.0, 0.0), True),
        ("0-1-0", (0.0, 1.0, 0.0, 0.0), True),
        ("0-0-1", (0.0, 0.0, 0.0, 1.0), True),
        ("1-0-1", (1.0, 0.0, 0.0, 1.0), True),
        ("1-1-0", (1.0, 1.0, 0.0, 0.0), True),
        ("0-1-1", (0.0, 1.0, 0.0, 1.0), True),
        ("1-1-1", (1.0, 1.0, 0.0, 1.0), True),
        # 4-part hyphenated patterns (regression: 1-1-1-1 previously matched 1-1-1; 1-0-0-1 matched 0-0-1)
        ("1-1-1-1", (1.0, 1.0, 1.0, 1.0), True),
        ("1-0-0-1", (1.0, 0.0, 0.0, 1.0), True),
        ("1-0-1-0", (1.0, 0.0, 1.0, 0.0), True),
        ("0-0-1-0", (0.0, 0.0, 1.0, 0.0), True),
        # Fractional & multi-unit numeric patterns with spacing/trailing context
        ("0.5-0-0.5", (0.5, 0.0, 0.0, 0.5), True),
        ("2 - 0 - 2 after food", (2.0, 0.0, 0.0, 2.0), True),
        ("1-0-1 (BD)", (1.0, 0.0, 0.0, 1.0), True),
        ("2-0-2 BD", (2.0, 0.0, 0.0, 2.0), True),
        ("1-0-1 x 5 days", (1.0, 0.0, 0.0, 1.0), True),
        # Latin abbreviations (plain and dotted)
        ("OD", (1.0, 0.0, 0.0, 0.0), False),
        ("o.d.", (1.0, 0.0, 0.0, 0.0), False),
        ("BD", (1.0, 0.0, 0.0, 1.0), False),
        ("b.i.d.", (1.0, 0.0, 0.0, 1.0), False),
        ("TDS", (1.0, 1.0, 0.0, 1.0), False),
        ("t.i.d.", (1.0, 1.0, 0.0, 1.0), False),
        ("QID", (1.0, 1.0, 1.0, 1.0), False),
        ("q.i.d.", (1.0, 1.0, 1.0, 1.0), False),
        ("HS", (0.0, 0.0, 0.0, 1.0), False),
        ("h.s.", (0.0, 0.0, 0.0, 1.0), False),
        # English phrasing
        ("Once daily", (1.0, 0.0, 0.0, 0.0), False),
        ("Twice a day", (1.0, 0.0, 0.0, 1.0), False),
        ("Thrice daily", (1.0, 1.0, 0.0, 1.0), False),
        ("4 times daily", (1.0, 1.0, 1.0, 1.0), False),
        ("At bedtime", (0.0, 0.0, 0.0, 1.0), False),
        ("morning", (1.0, 0.0, 0.0, 0.0), False),
        ("afternoon", (0.0, 1.0, 0.0, 0.0), False),
        ("evening", (0.0, 0.0, 1.0, 0.0), False),
        ("night", (0.0, 0.0, 0.0, 1.0), False),
    ],
)
def test_parse_explicit_valid_frequencies(freq, expected_slots, expected_numeric):
    parsed = parse_frequency_pattern(freq)
    assert parsed == (expected_slots, expected_numeric)
    assert parse_explicit_slots_from_frequency(freq) == expected_slots


@pytest.mark.parametrize(
    "unsafe_or_ambiguous",
    [
        None,
        "",
        "   ",
        # Substring false positives from ordinary English words (previously mis-scheduled!)
        "after food",
        "before food",
        "for 3 months",
        "good with milk",
        "abdomen pain",
        "forbid alcohol",
        # Conditional / PRN / SOS regimens must never auto-schedule fixed daily reminders
        "PRN",
        "p.r.n.",
        "SOS",
        "s.o.s.",
        "1-0-1 SOS",
        "BD PRN",
        "as needed for fever",
        "if needed",
        "STAT",
        # Non-daily / interval regimens must never be coerced into daily schedules
        "once weekly",
        "twice weekly",
        "every 8 hours",
        "q6h",
        "alternate days",
        "every 3 days",
        "monthly",
        # Calendar dates and malformed numeric patterns
        "2026-10-01",
        "01-10-2026",
        "1-0-1-0-1",
        "0-0-0",
        "0-0-0-0",
        # Ambiguous / contradictory combinations
        "OD or BD",
        "1-0-1 or 1-1-1",
        "1-0-1 (TDS)",
        "1-0-1 (OD)",
        "morning and night",
        # Slash-fraction safety regression (must NOT partially match 2-0-1)
        "1/2-0-1/2",
        # Alternate-day and conditional symptom-triggered dosing
        "EOD",
        "every other day",
        "once in 2 days",
        "1-0-1 if fever",
        "1-0-1 only if pain",
    ],
)
def test_parse_rejects_ambiguous_unsafe_or_substring_matches(unsafe_or_ambiguous):
    assert parse_frequency_pattern(unsafe_or_ambiguous) is None
    assert parse_explicit_slots_from_frequency(unsafe_or_ambiguous) is None


def test_format_dose_number():
    assert format_dose_number(None) == "0"
    assert format_dose_number(0.0) == "0"
    assert format_dose_number(1.0) == "1"
    assert format_dose_number(2.0) == "2"
    assert format_dose_number(0.5) == "0.5"
    assert format_dose_number(1.25) == "1.25"


@pytest.mark.parametrize(
    ("slots", "expected"),
    [
        ((1.0, 0.0, 0.0, 0.0), "1-0-0"),
        ((1.0, 0.0, 0.0, 1.0), "1-0-1"),
        ((1.0, 1.0, 0.0, 1.0), "1-1-1"),
        ((0.5, 0.0, 0.0, 0.5), "0.5-0-0.5"),
        # Evening-bearing regimens preserve 4-part notation instead of dropping evening
        ((0.0, 0.0, 1.0, 0.0), "0-0-1-0"),
        ((1.0, 0.0, 1.0, 0.0), "1-0-1-0"),
        ((1.0, 1.0, 1.0, 1.0), "1-1-1-1"),
        ((0.0, 0.0, 0.0, 0.0), None),
        ((None, None, None, None), None),
    ],
)
def test_format_slot_frequency(slots, expected):
    assert format_slot_frequency(*slots) == expected
