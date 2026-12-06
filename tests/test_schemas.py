"""Phase 1 gate: schema contracts accept valid data and reject invalid data."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from pydantic import ValidationError

from backend.corpus import APPROVED_SCHEMES
from backend.schemas import (
    AskRequest,
    AskResponse,
    ChunkRecord,
    DocumentRecord,
    DocumentSection,
    RetrievedChunk,
    SchemeInfo,
)

SCHEME = APPROVED_SCHEMES[3]  # ELSS
HASH = "sha256:" + "a" * 64


def _document(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "scheme_id": SCHEME.scheme_id,
        "scheme_name": SCHEME.scheme_name,
        "source_url": SCHEME.url,
        "fetched_at": datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc),
        "source_updated_at": date(2026, 11, 28),
        "doc_hash": HASH,
        "sections": [DocumentSection(section="Exit load", text="1% within 1 year.")],
    }
    data.update(overrides)
    return data


def _chunk(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "chunk_id": "mosl_elss::exit_load::001",
        "scheme_id": SCHEME.scheme_id,
        "scheme_name": SCHEME.scheme_name,
        "section": "Exit load",
        "source_url": SCHEME.url,
        "source_updated_at": date(2026, 11, 28),
        "text": "Exit load of 1% applies if units are redeemed within one year.",
    }
    data.update(overrides)
    return data


@pytest.mark.parametrize("question", ["Expense ratio?", "  exit load  ", "x" * 500])
def test_ask_request_accepts_valid_questions(question: str) -> None:
    assert AskRequest(question=question).question


@pytest.mark.parametrize("question", ["", "   ", "\n\t ", "x" * 501])
def test_ask_request_rejects_empty_or_too_long(question: str) -> None:
    with pytest.raises(ValidationError):
        AskRequest(question=question)


def test_ask_request_forbids_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        AskRequest(question="hi", extra="nope")  # type: ignore[call-arg]


def test_ask_request_strips_surrounding_whitespace() -> None:
    assert AskRequest(question="  lock-in?  ").question == "lock-in?"


def test_ask_response_factual_and_refusal_shapes() -> None:
    factual = AskResponse(
        answer="Lock-in is 3 years. Last updated from sources: 2026-11-28",
        citation_url=SCHEME.url,
        source_updated_at=date(2026, 11, 28),
    )
    assert factual.refused is False
    assert factual.source_updated_at == date(2026, 11, 28)

    refusal = AskResponse(answer="Facts-only.", refused=True)
    assert refusal.citation_url is None
    assert refusal.source_updated_at is None


def test_document_record_round_trips() -> None:
    record = DocumentRecord(**_document())
    assert record.source_updated_at == date(2026, 11, 28)
    assert record.doc_hash.startswith("sha256:")


@pytest.mark.parametrize(
    "overrides",
    [
        {"source_url": "https://example.com/not-approved"},
        {"scheme_id": "some_other_fund"},
        {"doc_hash": "md5:abc"},
        {"sections": []},
        {"fetched_at": datetime(2026, 12, 6, 10, 0)},  # naive datetime
    ],
)
def test_document_record_rejects_invalid_data(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        DocumentRecord(**_document(**overrides))


def test_chunk_record_accepts_valid_chunk() -> None:
    chunk = ChunkRecord(**_chunk())
    assert chunk.chunk_id == "mosl_elss::exit_load::001"
    assert chunk.source_updated_at == date(2026, 11, 28)


@pytest.mark.parametrize(
    "overrides",
    [
        {"chunk_id": "no-separators"},
        {"chunk_id": "mosl_elss::exit_load::1"},
        {"source_url": "https://groww.in/mutual-funds/unapproved"},
        {"scheme_id": "unknown"},
        {"section": ""},
        {"text": ""},
    ],
)
def test_chunk_record_rejects_invalid_data(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        ChunkRecord(**_chunk(**overrides))


def test_retrieved_chunk_and_scheme_info() -> None:
    hit = RetrievedChunk(**_chunk(), score=0.82)
    assert hit.score == pytest.approx(0.82)
    assert hit.boosted is False

    info = SchemeInfo(
        scheme_id=SCHEME.scheme_id, scheme_name=SCHEME.scheme_name, url=SCHEME.url
    )
    assert info.url == SCHEME.url
