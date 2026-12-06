"""Canonical FAQ intents and the keyword tables that map text onto them.

Shared by the retrieval boost (Phase 5) and the intent guard (Phase 6) so a
single vocabulary drives both.
"""

from __future__ import annotations

import re
from typing import Final, Literal

Intent = Literal[
    "expense_ratio",
    "exit_load",
    "minimum_sip",
    "lock_in",
    "riskometer",
    "benchmark",
    "statement_download",
    "fund_management",
]

INTENTS: Final[tuple[Intent, ...]] = (
    "expense_ratio",
    "exit_load",
    "minimum_sip",
    "lock_in",
    "riskometer",
    "benchmark",
    "statement_download",
    "fund_management",
)

# Literal phrases a user (or a page heading) may use for each intent.
INTENT_KEYWORDS: Final[dict[Intent, tuple[str, ...]]] = {
    "expense_ratio": (
        "expense ratio",
        "total expense ratio",
        "expense",
        "ter",
    ),
    "exit_load": (
        "exit load",
        "redemption fee",
        "exit",
    ),
    "minimum_sip": (
        "minimum sip",
        "min sip",
        "minimum sip amount",
        "minimum investment",
        "minimum lumpsum",
        "sip",
    ),
    "lock_in": (
        "lock in period",
        "lock-in period",
        "lock in",
        "lock-in",
        "lockin",
        "elss lock-in",
    ),
    "riskometer": (
        "riskometer",
        "risk level",
        "risk rating",
        "risk",
    ),
    "benchmark": (
        "benchmark index",
        "benchmark",
        "tracking error",
    ),
    "statement_download": (
        "capital gains statement",
        "capital gain statement",
        "download statement",
        "account statement",
        "statement download",
        "statement",
    ),
    "fund_management": (
        "fund manager",
        "fund management",
        "managed by",
        "management",
    ),
}

# Page headings (normalised to lowercase, punctuation removed) -> intent.
# Used to boost chunks whose section matches the detected question intent.
SECTION_TO_INTENT: Final[dict[str, Intent]] = {
    "expense ratio": "expense_ratio",
    "expense": "expense_ratio",
    "total expense ratio": "expense_ratio",
    "ter": "expense_ratio",
    "exit load": "exit_load",
    "exit": "exit_load",
    "minimum sip": "minimum_sip",
    "min sip": "minimum_sip",
    "minimum investment": "minimum_sip",
    "minimum lumpsum": "minimum_sip",
    "sip": "minimum_sip",
    "lock in": "lock_in",
    "lock-in": "lock_in",
    "lock in period": "lock_in",
    "lock-in period": "lock_in",
    "lockin": "lock_in",
    "riskometer": "riskometer",
    "risk": "riskometer",
    "risk level": "riskometer",
    "benchmark": "benchmark",
    "benchmark index": "benchmark",
    "statement": "statement_download",
    "statement download": "statement_download",
    "capital gains statement": "statement_download",
    "fund management": "fund_management",
    "fund manager": "fund_management",
    "management": "fund_management",
}


def normalize(text: str) -> str:
    """Lowercase and collapse everything that is not alphanumeric to spaces."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())


def intent_for_section(section: str) -> Intent | None:
    """Map a page section heading onto an intent, longest alias first."""
    heading = normalize(section)
    if not heading:
        return None
    if heading in SECTION_TO_INTENT:
        return SECTION_TO_INTENT[heading]

    best: tuple[int, Intent] | None = None
    for alias, intent in SECTION_TO_INTENT.items():
        if alias in heading or heading in alias:
            if best is None or len(alias) > best[0]:
                best = (len(alias), intent)
    return best[1] if best else None


def detect_intent(text: str) -> Intent | None:
    """Return the intent whose keyword is the longest match in ``text``."""
    haystack = " ".join(text.lower().split())
    best: tuple[int, Intent] | None = None

    for intent, keywords in INTENT_KEYWORDS.items():
        for keyword in keywords:
            pattern = r"\b" + re.escape(keyword) + r"\b"
            if re.search(pattern, haystack):
                if best is None or len(keyword) > best[0]:
                    best = (len(keyword), intent)

    return best[1] if best else None
