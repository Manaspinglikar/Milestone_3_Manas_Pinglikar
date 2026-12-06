"""Phase 4 gate: embeddings, Chroma persistence, idempotent ingest."""

from __future__ import annotations

import math
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.config import get_settings
from backend.corpus import APPROVED_SCHEMES
from backend.rag import embedder, store
from backend.schemas import ChunkRecord

FIXED_NOW = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)
ELSS = next(scheme for scheme in APPROVED_SCHEMES if scheme.scheme_id == "mosl_elss")
NIFTY = next(scheme for scheme in APPROVED_SCHEMES if scheme.scheme_id == "mosl_nifty500")


@pytest.fixture(scope="module")
def model():
    """Load the real model once for the whole module."""
    return embedder.get_model()


def _norm(vector: list[float]) -> float:
    return math.sqrt(sum(value * value for value in vector))


def _chunk(
    scheme,
    section: str,
    text: str,
    index: int,
    *,
    slug: str | None = None,
) -> ChunkRecord:
    slug = slug or section.lower().replace(" ", "-")
    return ChunkRecord(
        chunk_id=f"{scheme.scheme_id}::{slug}::{index:03d}",
        scheme_id=scheme.scheme_id,
        scheme_name=scheme.scheme_name,
        section=section,
        source_url=scheme.url,
        source_updated_at=date(2026, 12, 4),
        text=f"{scheme.scheme_name} — {section}\n{text}",
    )


@pytest.fixture()
def temp_chroma(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Point the settings singleton (and therefore /api/health) at a temp store."""
    monkeypatch.setenv("CHROMA_PATH", str(tmp_path / "chroma"))
    get_settings.cache_clear()
    yield tmp_path / "chroma"
    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# Embedder
# ---------------------------------------------------------------------------


def test_model_dimension_is_384(model) -> None:
    getter = getattr(model, "get_embedding_dimension", None)
    if getter is None:
        getter = model.get_sentence_embedding_dimension
    assert getter() == 384
    assert embedder.DEFAULT_DIMENSION == 384


def test_document_vectors_are_384_dim_and_normalised() -> None:
    vectors = embedder.embed_documents(
        ["Exit load is nil for this scheme.", "Expense ratio: 0.90%"]
    )
    assert len(vectors) == 2
    for vector in vectors:
        assert len(vector) == 384
        assert all(isinstance(value, float) for value in vector)
        assert _norm(vector) == pytest.approx(1.0, abs=1e-5)


def test_embedding_is_deterministic() -> None:
    text = "Minimum SIP amount is ₹500 per month."
    first = embedder.embed_documents([text])[0]
    second = embedder.embed_documents([text])[0]
    assert first == second


def test_empty_batch_returns_empty_list() -> None:
    assert embedder.embed_documents([]) == []


def test_query_and_document_share_one_space() -> None:
    document = embedder.embed_documents(
        ["Exit load: Nil. The scheme charges no exit load."]
    )[0]
    query = embedder.embed_query("What is the exit load?")
    assert len(query) == 384
    assert _norm(query) == pytest.approx(1.0, abs=1e-5)
    similarity = sum(a * b for a, b in zip(document, query))
    assert similarity > 0.5


# ---------------------------------------------------------------------------
# Store: upsert, query, persistence, rebuild, stale cleanup
# ---------------------------------------------------------------------------


def _two_chunks() -> list[ChunkRecord]:
    return [
        _chunk(ELSS, "Exit load", "Exit load: Nil.", 1, slug="exit-load"),
        _chunk(NIFTY, "Expense ratio", "Expense ratio: 0.55%.", 1),
    ]


def test_upsert_query_and_counts(temp_chroma: Path) -> None:
    chunks = _two_chunks()
    vectors = embedder.embed_documents([chunk.text for chunk in chunks])
    collection = store.get_collection()

    assert store.upsert_chunks(chunks, vectors, collection=collection) == 2
    assert store.collection_counts(collection) == {"chunks": 2, "corpus_size": 2}

    result = collection.query(
        query_embeddings=[embedder.embed_query("What is the exit load?")],
        n_results=2,
        include=["metadatas", "distances"],
    )
    assert result["ids"][0][0] == "mosl_elss::exit-load::001"
    assert result["metadatas"][0][0]["source_url"] == ELSS.url
    assert result["metadatas"][0][0]["source_updated_at"] == "2026-12-04"


def test_upsert_is_idempotent(temp_chroma: Path) -> None:
    chunks = _two_chunks()
    vectors = embedder.embed_documents([chunk.text for chunk in chunks])
    collection = store.get_collection()

    store.upsert_chunks(chunks, vectors, collection=collection)
    store.upsert_chunks(chunks, vectors, collection=collection)
    assert collection.count() == 2


def test_store_survives_a_new_client(temp_chroma: Path) -> None:
    chunks = _two_chunks()
    vectors = embedder.embed_documents([chunk.text for chunk in chunks])
    store.upsert_chunks(chunks, vectors, client=store.get_client(temp_chroma))

    reopened = store.get_collection(client=store.get_client(temp_chroma))
    assert reopened.count() == 2
    assert set(reopened.get(include=[])["ids"]) == {
        chunk.chunk_id for chunk in chunks
    }


def test_rebuild_removes_stale_chunks(temp_chroma: Path) -> None:
    chunks = _two_chunks()
    vectors = embedder.embed_documents([chunk.text for chunk in chunks])
    collection = store.get_collection()
    store.upsert_chunks(chunks, vectors, collection=collection)
    assert collection.count() == 2

    replacement = chunks[:1]
    rebuilt = store.get_collection(rebuild=True)
    store.upsert_chunks(
        replacement,
        embedder.embed_documents([replacement[0].text]),
        collection=rebuilt,
    )
    assert store.collection_counts(rebuilt) == {"chunks": 1, "corpus_size": 1}


def test_rebuild_without_a_store_does_not_raise(temp_chroma: Path) -> None:
    collection = store.get_collection(rebuild=True)
    assert collection.count() == 0


def test_mismatched_chunks_and_vectors_fail() -> None:
    with pytest.raises(ValueError):
        store.upsert_chunks(_two_chunks(), [])


# ---------------------------------------------------------------------------
# Health endpoint reads the real store
# ---------------------------------------------------------------------------


def test_health_reports_the_seeded_corpus(temp_chroma: Path) -> None:
    chunks = _two_chunks()
    vectors = embedder.embed_documents([chunk.text for chunk in chunks])
    store.upsert_chunks(chunks, vectors, client=store.get_client(temp_chroma))

    response = TestClient(app).get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "corpus_size": 2, "chunks": 2}


def test_health_returns_zeros_when_store_is_empty(temp_chroma: Path) -> None:
    response = TestClient(app).get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "corpus_size": 0, "chunks": 0}
