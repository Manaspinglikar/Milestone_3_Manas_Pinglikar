"""Refusal templates for advice, performance and out-of-scope questions.

Refusals carry no scheme citation; they point at the configured educational or
AMC index link inside the answer. Messages are fixed and value-free.
"""

from __future__ import annotations

from typing import Final, Literal

from backend.config import Settings, get_settings
from backend.schemas import AskResponse

RefusalKind = Literal["advice", "performance", "out_of_scope"]

ADVICE_TEMPLATE: Final[str] = (
    "I can only share factual information from official sources and can't "
    "offer investment advice. For guidance on choosing schemes, see: "
    "{educational_link}. *Facts-only. No investment advice.*"
)

PERFORMANCE_TEMPLATE: Final[str] = (
    "I can only share factual information from the official pages and can't "
    "provide return calculations or performance comparisons. For performance "
    "details, see the official factsheet on the AMC page: {amc_index_url}. "
    "*Facts-only. No investment advice.*"
)

OUT_OF_SCOPE_TEMPLATE: Final[str] = (
    "I can only answer factual questions about the five approved Motilal "
    "Oswal schemes. You can browse them here: {amc_index_url}. "
    "*Facts-only. No investment advice.*"
)


def refusal(kind: RefusalKind, *, settings: Settings | None = None) -> AskResponse:
    """Build the fixed refused response for ``kind`` (no scheme citation)."""
    settings = settings or get_settings()
    templates = {
        "advice": (ADVICE_TEMPLATE, {"educational_link": settings.educational_link}),
        "performance": (PERFORMANCE_TEMPLATE, {"amc_index_url": settings.amc_index_url}),
        "out_of_scope": (OUT_OF_SCOPE_TEMPLATE, {"amc_index_url": settings.amc_index_url}),
    }
    template, values = templates[kind]
    return AskResponse(
        answer=template.format(**values),
        citation_url=None,
        source_updated_at=None,
        refused=True,
    )
