"""Phase 1 gate: intent vocabulary and mapping helpers."""

from __future__ import annotations

import pytest

from backend.intents import (
    INTENT_KEYWORDS,
    INTENTS,
    SECTION_TO_INTENT,
    detect_intent,
    intent_for_section,
    normalize,
)


def test_every_intent_has_keywords_and_a_section_mapping() -> None:
    assert len(INTENTS) == 8
    assert set(INTENT_KEYWORDS) == set(INTENTS)
    assert set(SECTION_TO_INTENT.values()) == set(INTENTS)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("What is the expense ratio?", "expense_ratio"),
        ("Exit load for this fund?", "exit_load"),
        ("Minimum SIP amount?", "minimum_sip"),
        ("ELSS lock-in period?", "lock_in"),
        ("What does the riskometer say?", "riskometer"),
        ("What is the benchmark index?", "benchmark"),
        ("How to download a capital gains statement?", "statement_download"),
        ("Who is the fund manager?", "fund_management"),
        ("What is the NAV today?", None),
    ],
)
def test_detect_intent(text: str, expected: str | None) -> None:
    assert detect_intent(text) == expected


def test_longest_keyword_wins() -> None:
    # "minimum sip" must beat the shorter "sip" keyword.
    assert detect_intent("minimum sip for this scheme") == "minimum_sip"
    assert detect_intent("capital gains statement download") == "statement_download"


@pytest.mark.parametrize(
    ("section", "expected"),
    [
        ("Expense ratio", "expense_ratio"),
        ("Exit Load", "exit_load"),
        ("Minimum SIP", "minimum_sip"),
        ("Lock-in", "lock_in"),
        ("Riskometer", "riskometer"),
        ("Benchmark", "benchmark"),
        ("Statement download", "statement_download"),
        ("Fund management", "fund_management"),
        ("About the fund", None),
    ],
)
def test_intent_for_section(section: str, expected: str | None) -> None:
    assert intent_for_section(section) == expected


def test_normalize_collapses_punctuation() -> None:
    assert normalize("  Lock-in / Lock In!  ") == "lock in lock in"
