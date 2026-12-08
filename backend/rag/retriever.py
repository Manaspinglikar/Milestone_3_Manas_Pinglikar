"""Retrieval stage: top-k search, scheme filter and intent boost.

The retriever is deliberately deterministic: one query embedding, one Chroma
lookup, a cosine-similarity floor, then a cheap section boost when the question
maps to a known intent. ``score`` is cosine similarity on a 0-1 scale
(``1 - distance``) and is clamped after the +0.10 boost.
"""

from __future__ import annotations

import logging
import sys
import time
from datetime import date

from backend.config import get_settings
from backend.corpus import Scheme, find_scheme
from backend.intents import Intent, detect_intent, intent_for_section
from backend.rag import store
from backend.rag.embedder import embed_query
from backend.schemas import AskResponse, RetrievedChunk

logger = logging.getLogger(__name__)

INTENT_BOOST = 0.10
FACTS_ONLY_NOTE = "Facts-only. No investment advice."


def detect_scheme(question: str) -> Scheme | None:
    """Return the approved scheme named in ``question``, else ``None``."""
    return find_scheme(question)


def detect_question_intent(question: str) -> Intent | None:
    """Return the FAQ intent the question maps to, else ``None``."""
    return detect_intent(question)


def _available_intents(collection) -> set[Intent]:
    """Intents that have at least one section in the persisted collection."""
    payload = collection.get(include=["metadatas"])
    intents: set[Intent] = set()
    for metadata in payload.get("metadatas") or []:
        if not isinstance(metadata, dict):
            continue
        intent = intent_for_section(str(metadata.get("section", "")))
        if intent is not None:
            intents.add(intent)
    return intents


def _to_chunk(
    chunk_id: str,
    metadata: dict,
    text: str,
    score: float,
    boosted: bool,
) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=chunk_id,
        text=text,
        scheme_id=str(metadata["scheme_id"]),
        scheme_name=str(metadata["scheme_name"]),
        section=str(metadata["section"]),
        source_url=str(metadata["source_url"]),
        source_updated_at=date.fromisoformat(str(metadata["source_updated_at"])),
        score=score,
        boosted=boosted,
    )


def search(
    question: str,
    *,
    collection=None,
    top_k: int | None = None,
    top_n: int | None = None,
    sim_floor: float | None = None,
) -> list[RetrievedChunk]:
    """Return the top-N chunks for ``question`` in deterministic rank order.

    Steps: detect scheme/intent, embed once, optionally filter by scheme,
    drop hits below the similarity floor, boost the detected intent's section,
    then sort by ``(boosted score, raw score, chunk_id)``.
    """
    settings = get_settings()
    k = settings.top_k if top_k is None else top_k
    n = settings.top_n if top_n is None else top_n
    floor = settings.sim_floor if sim_floor is None else sim_floor

    scheme = detect_scheme(question)
    intent = detect_question_intent(question)

    if collection is None:
        collection = store.get_collection()
    if collection.count() == 0:
        return []

    # A detected intent with no matching section anywhere (statement downloads
    # today) must not be answered from unrelated sections.
    if intent is not None and intent not in _available_intents(collection):
        logger.info("retrieval intent=%s has no chunk in corpus", intent)
        return []

    where = {"scheme_id": scheme.scheme_id} if scheme is not None else None
    # When an intent is known, look deeper than the default k so the matching
    # section can still win after the boost (long sections can rank low on raw
    # similarity). Chroma returns fewer rows when the filter is narrower.
    candidate_count = min(
        collection.count(),
        k * 2 if intent is not None else k,
    )
    started = time.perf_counter()
    result = collection.query(
        query_embeddings=[embed_query(question)],
        n_results=candidate_count,
        where=where,
        include=["metadatas", "documents", "distances"],
    )
    latency_ms = (time.perf_counter() - started) * 1000

    ids = result.get("ids", [[]])[0]
    metadatas = result.get("metadatas", [[]])[0]
    documents = result.get("documents", [[]])[0]
    distances = result.get("distances", [[]])[0]

    ranked: list[tuple[float, float, str, RetrievedChunk]] = []
    for chunk_id, metadata, text, distance in zip(
        ids, metadatas, documents, distances
    ):
        similarity = 1.0 - float(distance)
        if similarity < floor:
            continue
        boosted = (
            intent is not None
            and intent_for_section(metadata["section"]) == intent
        )
        score = min(1.0, similarity + INTENT_BOOST) if boosted else similarity
        ranked.append(
            (
                score,
                similarity,
                chunk_id,
                _to_chunk(chunk_id, metadata, text, score, boosted),
            )
        )

    ranked.sort(key=lambda row: (-row[0], -row[1], row[2]))
    top = [row[3] for row in ranked[:n]]

    logger.info(
        "retrieval scheme=%s intent=%s returned=%d/%d top=%s latency_ms=%.1f",
        scheme.scheme_id if scheme is not None else "-",
        intent or "-",
        len(top),
        len(ranked),
        f"{top[0].chunk_id}:{top[0].score:.3f}" if top else "none",
        latency_ms,
    )
    return top


def no_answer() -> AskResponse:
    """Fixed facts-only response when retrieval finds nothing usable."""
    settings = get_settings()
    answer = (
        "I couldn't find that in the official pages for the five approved "
        f"Motilal Oswal schemes. You can browse the schemes here: "
        f"{settings.amc_index_url}. {FACTS_ONLY_NOTE}"
    )
    return AskResponse(answer=answer, citation_url=settings.amc_index_url, refused=False)


def _print_ranking(question: str) -> int:
    scheme = detect_scheme(question)
    intent = detect_question_intent(question)
    print(f"question: {question}")
    print(f"scheme:   {scheme.scheme_id if scheme else '-'}")
    print(f"intent:   {intent or '-'}")

    started = time.perf_counter()
    chunks = search(question)
    total_ms = (time.perf_counter() - started) * 1000

    if not chunks:
        print("\nno chunks above the similarity floor -> no-answer path")
        print(no_answer().answer)
        print(f"\nlatency: {total_ms:.1f} ms")
        return 0

    header = f"{'#':>2} {'score':>6} {'raw':>6} {'boost':>5} {'scheme':<18} {'section':<18} {'chunk_id'}"
    print()
    print(header)
    print("-" * len(header))
    for index, chunk in enumerate(chunks, start=1):
        raw = chunk.score - INTENT_BOOST if chunk.boosted else chunk.score
        print(
            f"{index:>2} {chunk.score:>6.3f} {raw:>6.3f} "
            f"{'yes' if chunk.boosted else '-':>5} {chunk.scheme_id:<18} "
            f"{chunk.section:<18} {chunk.chunk_id}"
        )
    print(f"\nlatency: {total_ms:.1f} ms")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print('usage: python -m backend.rag.retriever "question"', file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(_print_ranking(" ".join(sys.argv[1:])))
