"""``POST /api/ask`` orchestration.

The order is fixed (``Docs/architecture.md`` §4): validate, PII, intent,
retrieve, generate, enforce, respond. Advice, performance and out-of-scope
questions never touch retrieval or the LLM. Logs never contain the question or
the answer text, only intent, scores, chunk ids, citation host and latency.
"""

from __future__ import annotations

import logging
import time
from typing import Final

from fastapi import APIRouter, HTTPException, Request

from backend.config import get_settings
from backend.guards import intent as intent_guard
from backend.guards import output, pii, refusal
from backend.rag import generator, retriever
from backend.rate_limit import RATE_LIMIT_MESSAGE, limiter
from backend.schemas import AskRequest, AskResponse

logger = logging.getLogger(__name__)

router = APIRouter()

# Chosen to be answerable from the approved pages (the architecture example
# about capital-gains statements is not present on any ingested page).
EXAMPLE_QUESTIONS: Final[tuple[str, ...]] = (
    "What is the expense ratio of the Flexi Cap Fund?",
    "What is the ELSS lock-in period?",
    "What is the minimum SIP for the Nifty 500 Index Fund?",
)


def _citation_host(url: str | None) -> str:
    if not url:
        return "-"
    host = url.split("//", 1)[-1].split("/", 1)[0]
    return host or "-"


def _scheme_id(question: str) -> str:
    scheme = retriever.detect_scheme(question)
    return scheme.scheme_id if scheme is not None else "-"


def _client_key(request: Request) -> str:
    """Rate-limit key, honouring a trusted reverse proxy when configured.

    Vercel's rewrite/function sets ``X-Forwarded-For`` to the visitor address.
    The flag stays off by default so a direct deployment cannot bypass the
    limiter by spoofing the header.
    """
    if get_settings().trust_forwarded_for:
        forwarded = request.headers.get("x-forwarded-for", "")
        first = forwarded.split(",", 1)[0].strip()
        if first:
            return first
        real_ip = request.headers.get("x-real-ip", "").strip()
        if real_ip:
            return real_ip
    return request.client.host if request.client else "unknown"


def answer_question(request: AskRequest) -> AskResponse:
    """Run the full guard/retrieve/generate/enforce pipeline for one question."""
    started = time.perf_counter()
    question = request.question

    pii_result = pii.scan(question)
    if pii_result["found"]:
        logger.info(
            "ask status=pii_rejected types=%s latency_ms=%.1f",
            ",".join(pii_result["types"]),  # type: ignore[arg-type]
            (time.perf_counter() - started) * 1000,
        )
        raise HTTPException(status_code=400, detail=pii.rejection_message())

    label = intent_guard.classify(question)
    if label in ("advice", "performance", "out_of_scope"):
        response = refusal.refusal(label)  # type: ignore[arg-type]
        logger.info(
            "ask status=refused intent=%s latency_ms=%.1f",
            label,
            (time.perf_counter() - started) * 1000,
        )
        return response

    chunks = retriever.search(question)
    if not chunks:
        response = retriever.no_answer()
        logger.info(
            "ask status=no_answer scheme=%s latency_ms=%.1f",
            _scheme_id(question),
            (time.perf_counter() - started) * 1000,
        )
        return response

    try:
        generated = generator.generate(question, chunks)
    except generator.LLMUnavailable:
        logger.error(
            "ask status=llm_unavailable top_chunk=%s latency_ms=%.1f",
            chunks[0].chunk_id,
            (time.perf_counter() - started) * 1000,
        )
        raise HTTPException(
            status_code=503, detail=generator.UNAVAILABLE_MESSAGE
        ) from None

    response = output.enforce(generated.text, chunks)
    cited = next(
        (chunk.chunk_id for chunk in chunks if chunk.source_url == response.citation_url),
        generated.cited_chunk_ids[0] if generated.cited_chunk_ids else "-",
    )
    logger.info(
        "ask status=ok intent=%s scheme=%s top_score=%.3f top_chunk=%s "
        "cited=%s citation_host=%s refused=%s latency_ms=%.1f",
        label,
        chunks[0].scheme_id,
        chunks[0].score,
        chunks[0].chunk_id,
        cited,
        _citation_host(response.citation_url),
        response.refused,
        (time.perf_counter() - started) * 1000,
    )
    return response


@router.post("/api/ask", response_model=AskResponse)
def ask(request: AskRequest, http_request: Request) -> AskResponse:
    """Answer one factual question with exactly one citation or a refusal."""
    client = _client_key(http_request)
    if not limiter.allow(client):
        raise HTTPException(
            status_code=429,
            detail=RATE_LIMIT_MESSAGE,
            headers={"Retry-After": str(limiter.retry_after(client))},
        )
    return answer_question(request)


__all__ = ["EXAMPLE_QUESTIONS", "answer_question", "ask", "router"]
