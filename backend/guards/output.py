"""Output enforcement: single allow-listed citation, sentence cap, freshness.

``enforce`` is deterministic and idempotent: running it twice on its own output
changes nothing. Performance claims are dropped before the sentence cap because
the corpus is facts-only; expense ratios, exit loads and other allowed
percentages are protected by requiring a performance term *and* the absence of
a fact term in the same sentence.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Sequence

from backend.config import APPROVED_URLS, get_settings
from backend.guards.refusal import refusal
from backend.schemas import AskResponse, RetrievedChunk

URL_RE = re.compile(r"https?://[^\s<>\"')\]]+")
DATE_LINE_RE = re.compile(r"Last updated from sources:\s*([^\s]*)?", re.IGNORECASE)
SOURCE_LINE_RE = re.compile(r"^\s*Source:\s*\S+\s*$", re.MULTILINE)
INLINE_SOURCE_RE = re.compile(r"Source:\s*https?://\S+", re.IGNORECASE)
INLINE_DATE_RE = re.compile(r"Last updated from sources:\s*\S*", re.IGNORECASE)
ORPHAN_SOURCE_RE = re.compile(r"(?:^|\n)\s*Source:\s*(?=\n|$)", re.IGNORECASE)

PERFORMANCE_RE = re.compile(
    r"\b(?:return(?:s|ed|ing)?|cagr|xirr|annuali[sz]ed|absolute\s+return|"
    r"since\s+inception|outperform\w*|profit|gains?)\b",
    re.IGNORECASE,
)
FACT_RE = re.compile(
    r"\b(?:expense\s+ratio|exit\s+load|minimum\s+sip|lock[\s-]?in|riskometer|"
    r"benchmark|fund\s+manager|aum|fund\s+house)\b",
    re.IGNORECASE,
)

ABBREVIATIONS = {
    "mr",
    "mrs",
    "ms",
    "dr",
    "prof",
    "sr",
    "jr",
    "vs",
    "etc",
    "ltd",
    "pvt",
    "inc",
    "co",
    "no",
    "rs",
    "approx",
    "dept",
    "govt",
    "st",
}

_DECIMAL = "\x01"
_ABBREV = "\x02"


def _protect(text: str) -> tuple[str, dict[str, str]]:
    """Hide URLs, decimals and abbreviations so splitting only sees sentences."""
    urls: dict[str, str] = {}

    def keep_url(match: re.Match[str]) -> str:
        key = f"\x00{len(urls)}\x00"
        urls[key] = match.group(0)
        return key

    text = URL_RE.sub(keep_url, text)
    text = re.sub(r"(?<=\d)\.(?=\d)", _DECIMAL, text)
    text = text.replace("e.g.", f"e{_ABBREV}g{_ABBREV}").replace(
        "i.e.", f"i{_ABBREV}e{_ABBREV}"
    )

    def keep_abbreviation(match: re.Match[str]) -> str:
        word = match.group(1)
        if word.lower() in ABBREVIATIONS or (len(word) == 1 and word.isupper()):
            return word + _ABBREV
        return match.group(0)

    text = re.sub(r"\b([A-Za-z]{1,4})\.", keep_abbreviation, text)
    return text, urls


def _restore(text: str, urls: dict[str, str]) -> str:
    text = text.replace(_ABBREV, ".").replace(_DECIMAL, ".")
    for key, value in urls.items():
        text = text.replace(key, value)
    return text


def sentence_pieces(text: str) -> list[str]:
    """Split into sentences while protecting URLs, decimals and abbreviations."""
    protected, urls = _protect(text)
    parts = re.split(r"(?<=[.!?])\s+", protected)
    return [
        _restore(part, urls).strip()
        for part in parts
        if _restore(part, urls).strip()
    ]


def count_sentences(text: str) -> int:
    """Count body sentences; citation and freshness text is not counted."""
    text = INLINE_SOURCE_RE.sub("", text)
    text = INLINE_DATE_RE.sub("", text)
    text = SOURCE_LINE_RE.sub("", text)
    return len(sentence_pieces(text))


def _best_chunk(chunks: Sequence[RetrievedChunk]) -> RetrievedChunk | None:
    if not chunks:
        return None
    return max(chunks, key=lambda chunk: chunk.score)


def _clean_url(url: str) -> str:
    return url.rstrip(".,;:!?)]}'\"'")


def _normalise_citation(
    body: str, fallback: str | None
) -> tuple[str, str | None]:
    """Leave at most one URL in the body, preferring a single approved one."""
    matches = list(URL_RE.finditer(body))
    distinct: list[str] = []
    for match in matches:
        cleaned = _clean_url(match.group(0))
        if cleaned not in distinct:
            distinct.append(cleaned)

    if len(distinct) == 1 and distinct[0] in APPROVED_URLS:
        chosen = distinct[0]
        keep_first = True
    else:
        chosen = fallback if fallback in APPROVED_URLS else None
        keep_first = False

    if not matches:
        cleaned = ORPHAN_SOURCE_RE.sub("", body).strip()
        return re.sub(r"[ \t]{2,}", " ", cleaned), chosen

    pieces: list[str] = []
    cursor = 0
    kept = False
    for match in matches:
        pieces.append(body[cursor : match.start()])
        raw = match.group(0)
        if keep_first and not kept and _clean_url(raw) == chosen:
            pieces.append(raw)
            kept = True
        cursor = match.end()
    pieces.append(body[cursor:])
    cleaned_body = "".join(pieces)
    cleaned_body = re.sub(r"[ \t]{2,}", " ", cleaned_body)
    cleaned_body = re.sub(r"\n{3,}", "\n\n", cleaned_body).strip()
    # A removed URL can leave "Source:" / "See: ." fragments; tidy them.
    cleaned_body = ORPHAN_SOURCE_RE.sub("", cleaned_body).strip()
    cleaned_body = re.sub(r"[ \t]+([.,;:!?])", r"\1", cleaned_body)
    return cleaned_body, chosen


def _drop_performance(sentences: list[str]) -> list[str]:
    kept: list[str] = []
    for sentence in sentences:
        if PERFORMANCE_RE.search(sentence) and not FACT_RE.search(sentence):
            continue
        kept.append(sentence)
    return kept


def enforce(
    answer: str,
    chunks: Sequence[RetrievedChunk],
    *,
    max_sentences: int | None = None,
) -> AskResponse:
    """Apply citation, sentence and freshness rules to a raw generated answer."""
    settings = get_settings()
    limit = settings.max_answer_sentences if max_sentences is None else max_sentences

    best = _best_chunk(chunks)
    fallback_url = best.source_url if best is not None else None

    text = answer.strip()
    existing_dates = [value.strip() for value in DATE_LINE_RE.findall(text)]
    text = DATE_LINE_RE.sub("", text)
    without_source = SOURCE_LINE_RE.sub("", text).strip()
    if without_source:
        text = without_source
    text = text.strip()

    sentences = _drop_performance(sentence_pieces(text))
    if not sentences:
        return refusal("performance")
    body = " ".join(sentences[: max(0, limit)])

    body, chosen = _normalise_citation(body, fallback_url)

    source_date: date | None = None
    if chosen is not None and chunks:
        matched = next(
            (chunk for chunk in chunks if chunk.source_url == chosen), None
        ) or best
        if matched is not None:
            source_date = matched.source_updated_at

    existing_date: date | None = None
    for value in existing_dates:
        try:
            existing_date = date.fromisoformat(value.split()[0])
            break
        except ValueError:
            continue
    if existing_date is not None:
        source_date = existing_date

    body_urls = [_clean_url(match.group(0)) for match in URL_RE.finditer(body)]
    if chosen is not None and chosen not in body_urls:
        body = f"{body}\n\nSource: {chosen}"
    if source_date is not None:
        body = f"{body}\n\nLast updated from sources: {source_date.isoformat()}"

    return AskResponse(
        answer=body,
        citation_url=chosen,
        source_updated_at=source_date,
        refused=False,
    )
