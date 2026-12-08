"""Phase 5 gate: scheme filter, intent boost, floor and determinism."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from backend.config import get_settings
from backend.corpus import APPROVED_SCHEMES
from backend.rag import embedder, retriever, store
from backend.schemas import ChunkRecord

ELSS = next(s for s in APPROVED_SCHEMES if s.scheme_id == "mosl_elss")
NIFTY = next(s for s in APPROVED_SCHEMES if s.scheme_id == "mosl_nifty500")
SOURCE_DATE = date(2026, 12, 4)

SECTIONS: dict[str, str] = {
    "Overview": "This scheme is an open ended equity scheme for long term wealth creation.",
    "Expense ratio": "Expense ratio: 0.90% for the direct plan.",
    "Minimum SIP": "Minimum SIP: ₹500 per month. Minimum lumpsum investment: ₹500.",
    "Exit load": "Exit load: 1% if redeemed within 365 days, Nil after that.",
    "Lock-in": "Lock-in: 3Y Lock-in from the date of investment.",
    "Riskometer": "Riskometer: Very High Risk. The risk level is measured monthly.",
    "Benchmark": "Benchmark: NIFTY 500 Total Return Index.",
    "Fund management": "Fund manager: Ajay Khandelwal is the fund manager since Dec 2023.",
    "About the scheme": "About the scheme: it invests in equity and equity related instruments.",
    "Fund house": "Fund house: Motilal Oswal Mutual Fund, incorporated 29 Dec 2009.",
}


def _chunk(scheme, section: str, text: str) -> ChunkRecord:
    slug = section.lower().replace(" ", "-")
    return ChunkRecord(
        chunk_id=f"{scheme.scheme_id}::{slug}::001",
        scheme_id=scheme.scheme_id,
        scheme_name=scheme.scheme_name,
        section=section,
        source_url=scheme.url,
        source_updated_at=SOURCE_DATE,
        text=f"{scheme.scheme_name} — {section}\n{text}",
    )


def _corpus_chunks() -> list[ChunkRecord]:
    """A compact two-scheme corpus with the real section vocabulary."""
    chunks: list[ChunkRecord] = []
    for scheme in (ELSS, NIFTY):
        for section, text in SECTIONS.items():
            if section == "Lock-in" and scheme is NIFTY:
                continue  # lock-in only exists on the ELSS page
            chunks.append(_chunk(scheme, section, text))
    return chunks


@pytest.fixture(scope="module")
def collection(tmp_path_factory: pytest.TempPathFactory):
    """Embed the two-scheme corpus once into a throwaway Chroma collection."""
    path = tmp_path_factory.mktemp("retrieval-chroma")
    chunks = _corpus_chunks()
    client = store.get_client(path)
    col = store.get_collection(client=client, name="retrieval_test")
    vectors = embedder.embed_documents([chunk.text for chunk in chunks])
    store.upsert_chunks(chunks, vectors, collection=col)
    return col


@pytest.fixture()
def settings():
    return get_settings()


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "scheme_id"),
    [
        ("What is the exit load for the ELSS fund?", "mosl_elss"),
        ("What is the expense ratio of the Nifty 500 index fund?", "mosl_nifty500"),
        ("ELSS lock-in", "mosl_elss"),
        ("What is the weather in Mumbai?", None),
    ],
)
def test_detect_scheme(question: str, scheme_id: str | None) -> None:
    scheme = retriever.detect_scheme(question)
    assert (scheme.scheme_id if scheme else None) == scheme_id


@pytest.mark.parametrize(
    ("question", "intent"),
    [
        ("What is the expense ratio?", "expense_ratio"),
        ("What is the exit load?", "exit_load"),
        ("What is the minimum SIP amount?", "minimum_sip"),
        ("What is the ELSS lock-in period?", "lock_in"),
        ("What is the riskometer?", "riskometer"),
        ("What is the benchmark index?", "benchmark"),
        ("How do I download a capital gains statement?", "statement_download"),
        ("Who is the fund manager?", "fund_management"),
        ("What is the weather in Mumbai?", None),
    ],
)
def test_detect_intent(question: str, intent: str | None) -> None:
    assert retriever.detect_question_intent(question) == intent


# ---------------------------------------------------------------------------
# Scheme filter
# ---------------------------------------------------------------------------


def test_named_scheme_filters_out_other_schemes(collection) -> None:
    chunks = retriever.search("What is the exit load for the ELSS fund?", collection=collection)
    assert chunks
    assert {chunk.scheme_id for chunk in chunks} == {"mosl_elss"}


def test_unfiltered_question_spans_schemes(collection) -> None:
    chunks = retriever.search("What is the exit load?", collection=collection)
    scheme_ids = {chunk.scheme_id for chunk in chunks}
    assert len(scheme_ids) > 1


# ---------------------------------------------------------------------------
# Intent boost
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "scheme_id", "section"),
    [
        ("What is the exit load for the ELSS fund?", "mosl_elss", "Exit load"),
        ("expense ratio of the ELSS fund", "mosl_elss", "Expense ratio"),
        ("minimum SIP for the ELSS fund", "mosl_elss", "Minimum SIP"),
        ("ELSS lock-in period", "mosl_elss", "Lock-in"),
        ("riskometer of the ELSS fund", "mosl_elss", "Riskometer"),
        ("benchmark of the ELSS fund", "mosl_elss", "Benchmark"),
        ("fund manager of the ELSS fund", "mosl_elss", "Fund management"),
        ("exit load of the Nifty 500 fund", "mosl_nifty500", "Exit load"),
        ("expense ratio of the Nifty 500 fund", "mosl_nifty500", "Expense ratio"),
        ("riskometer of the Nifty 500 fund", "mosl_nifty500", "Riskometer"),
    ],
)
def test_intent_section_ranks_first(
    collection, question: str, scheme_id: str, section: str
) -> None:
    chunks = retriever.search(question, collection=collection)
    assert chunks[0].section == section
    assert chunks[0].scheme_id == scheme_id
    assert chunks[0].boosted is True


def test_boost_can_move_a_chunk_ahead_of_raw_order(collection) -> None:
    chunks = retriever.search("fund manager of the ELSS fund", collection=collection)
    by_section = {chunk.section: chunk for chunk in chunks}
    assert "Fund management" in by_section
    assert by_section["Fund management"].boosted is True


def test_chunks_keep_full_metadata(collection) -> None:
    chunk = retriever.search("exit load of the ELSS fund", collection=collection)[0]
    assert chunk.chunk_id == "mosl_elss::exit-load::001"
    assert chunk.scheme_name == ELSS.scheme_name
    assert chunk.source_url == ELSS.url
    assert chunk.source_updated_at == SOURCE_DATE
    assert chunk.text.startswith(f"{ELSS.scheme_name} — Exit load\n")
    assert 0.0 <= chunk.score <= 1.0


# ---------------------------------------------------------------------------
# Floor, no-answer and top-n
# ---------------------------------------------------------------------------


def test_out_of_corpus_question_returns_nothing(collection) -> None:
    assert retriever.search("What is the NAV of HDFC Top 100?", collection=collection) == []


def test_nonsense_question_returns_nothing(collection) -> None:
    assert retriever.search("what is the weather in mumbai", collection=collection) == []


def test_unavailable_intent_returns_nothing(collection) -> None:
    # No approved page has statement-download instructions; never answer from
    # an unrelated section.
    assert (
        retriever.search(
            "How do I download a capital gains statement?", collection=collection
        )
        == []
    )


def test_similarity_floor_is_respected(collection) -> None:
    assert (
        retriever.search(
            "What is the exit load?", collection=collection, sim_floor=1.01
        )
        == []
    )


def test_top_n_limits_returned_chunks(collection) -> None:
    chunks = retriever.search("exit load", collection=collection, top_n=1)
    assert len(chunks) == 1


def test_empty_collection_returns_nothing(tmp_path: Path) -> None:
    empty = store.get_collection(client=store.get_client(tmp_path), name="empty")
    assert retriever.search("What is the exit load?", collection=empty) == []


def test_no_answer_is_facts_only_and_links_the_amc_index(settings) -> None:
    response = retriever.no_answer()
    assert response.refused is False
    assert response.citation_url == settings.amc_index_url
    assert "couldn't find that in the official pages" in response.answer
    assert "Facts-only. No investment advice." in response.answer


# ---------------------------------------------------------------------------
# Determinism and latency
# ---------------------------------------------------------------------------


def test_identical_questions_rank_identically(collection) -> None:
    question = "What is the exit load for the ELSS fund?"
    first = retriever.search(question, collection=collection)
    second = retriever.search(question, collection=collection)
    assert [chunk.model_dump() for chunk in first] == [
        chunk.model_dump() for chunk in second
    ]


def test_warm_retrieval_is_fast(collection) -> None:
    import time

    retriever.search("warm up", collection=collection)
    started = time.perf_counter()
    for _ in range(5):
        retriever.search("What is the exit load for the ELSS fund?", collection=collection)
    average_ms = (time.perf_counter() - started) / 5 * 1000
    assert average_ms < 200
