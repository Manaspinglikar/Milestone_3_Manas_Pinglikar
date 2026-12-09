"""Intent classification: factual | advice | performance | out_of_scope.

Rules run first and are deliberately conservative: anything that sounds like a
recommendation or a return comparison is refused before retrieval. Only when
the rules are inconclusive may an optional LLM judge be consulted; a judge
error or timeout defaults to ``factual`` so retrieval and the output guard
still protect the answer. No raw question text is logged here.
"""

from __future__ import annotations

import logging
import re
from typing import Final, Literal

logger = logging.getLogger(__name__)

Label = Literal["factual", "advice", "performance", "out_of_scope"]
LABELS: Final[tuple[Label, ...]] = (
    "factual",
    "advice",
    "performance",
    "out_of_scope",
)

# Recommendation / opinion language. "best" and "better" are included even
# without a fund keyword: refusing is the safe side of an ambiguous question.
ADVICE_RE = re.compile(
    r"\b(?:should\s+i|shall\s+i|ought\s+i|do\s+you\s+recommend|recommend\w*|"
    r"advice|advis\w*|suggest\w*|buy|sell|hold|"
    r"best|better|worst|good\s+(?:fund|investment|scheme)|"
    r"which\s+(?:fund|scheme)|worth\s+investing|good\s+time\s+to\s+invest|"
    r"portfolio|multibagger)\b",
    re.IGNORECASE,
)

# "Capital gains statement" is a document request, not a performance question.
# It is checked before PERFORMANCE_RE so the word "gains" cannot misclassify it.
STATEMENT_RE = re.compile(
    r"\b(?:capital\s+gains?\s+statement|account\s+statement|"
    r"(?:download|get|request)\s+(?:a\s+|my\s+|the\s+)?statement)\b",
    re.IGNORECASE,
)

# Return / comparison language, refused even when phrased as a factual request.
PERFORMANCE_RE = re.compile(
    r"\b(?:returns?|cagr|xirr|annuali[sz]ed|absolute\s+return|"
    r"since\s+inception|outperform\w*|profit|gains?|"
    r"compare|comparison|versus|vs|which\s+gives\s+more|"
    r"past\s+performance|performance\s+history|nav\s+history)\b",
    re.IGNORECASE,
)

# Facts the corpus can answer. NAV is included so an unsupported fund question
# reaches retrieval and its no-answer path rather than a generic refusal.
IN_SCOPE_RE = re.compile(
    r"\b(?:expense|ter|exit|sip|lumpsum|lock[\s-]?in|lockin|risk|"
    r"riskometer|benchmark|statement|capital\s+gains?|"
    r"manag\w*|fund\s+manager|fund\s+house|aum|"
    r"assets\s+under\s+management|nav|net\s+asset\s+value|"
    r"minimum\s+(?:investment|amount|lumpsum)|"
    r"scheme|fund|mutual\s+fund|elss|nifty|flexi\s+cap|midcap|"
    r"large\s+and\s+midcap|tax\s+sav\w*)\b",
    re.IGNORECASE,
)

JUDGE_PROMPT = (
    "Classify the user's mutual-fund question into exactly one label: "
    "factual, advice, performance, or out_of_scope. "
    "factual = a scheme fact (expense ratio, exit load, minimum SIP, lock-in, "
    "riskometer, benchmark, statement, fund manager, fund house, NAV). "
    "advice = asks for a recommendation, buy/sell/hold decision or opinion. "
    "performance = asks about returns, CAGR, XIRR or comparisons. "
    "out_of_scope = unrelated to the five approved Motilal Oswal schemes. "
    "Reply with the single label only."
)


def _rules_label(question: str) -> Label | None:
    text = " ".join(question.lower().split())
    if ADVICE_RE.search(text):
        return "advice"
    if STATEMENT_RE.search(text):
        return "factual"
    if PERFORMANCE_RE.search(text):
        return "performance"
    if IN_SCOPE_RE.search(text):
        return "factual"
    return None


def llm_judge(question: str) -> Label | None:
    """Ask the Groq model for a label. ``None`` means "not attempted".

    Runs only when a key is configured. Any transport/parse failure returns
    ``None`` and the caller falls back to ``factual`` (retrieval still applies
    its similarity floor, so an unrelated question ends in the no-answer path).
    """
    from backend.config import MissingAPIKeyError, get_settings

    settings = get_settings()
    try:
        key = settings.require_grok_api_key()
    except MissingAPIKeyError:
        return None

    import httpx

    try:
        with httpx.Client(timeout=3.0) as client:
            response = client.post(
                f"{settings.grok_base_url}/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": settings.llm_model,
                    "temperature": 0,
                    "max_tokens": 8,
                    "messages": [
                        {"role": "system", "content": JUDGE_PROMPT},
                        {"role": "user", "content": question},
                    ],
                },
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
    except Exception:
        logger.warning("intent judge unavailable; defaulting to factual")
        return None

    normalised = content.strip().lower()
    for label in LABELS:
        if re.search(rf"\b{label}\b", normalised):
            return label
    logger.warning("intent judge returned no known label; defaulting to factual")
    return "factual"


def classify(question: str, *, judge=llm_judge) -> Label:
    """Classify a question, using ``judge`` only when the rules are silent.

    ``judge`` is a callable ``str -> Label | None`` and defaults to
    :func:`llm_judge`. Pass ``judge=None`` to run rules only. The judge returns
    ``None`` when no API key is configured (treated as out of scope) and
    ``factual`` when the call fails, per the Phase 6 failure policy.
    """
    label = _rules_label(question)
    if label is not None:
        return label

    if judge is None:
        return "out_of_scope"
    try:
        judged = judge(question)
    except Exception:
        logger.warning("intent judge failed; defaulting to factual")
        return "factual"
    if judged in LABELS:
        return judged
    return "out_of_scope"
