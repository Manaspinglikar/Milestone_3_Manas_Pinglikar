"""Persistent Chroma store for chunk vectors and metadata."""

from __future__ import annotations

from pathlib import Path

from backend.config import get_settings
from backend.schemas import ChunkRecord

DEFAULT_COLLECTION = "mf_faq_chunks"


def _metadata(chunk: ChunkRecord) -> dict[str, str]:
    return {
        "scheme_id": chunk.scheme_id,
        "scheme_name": chunk.scheme_name,
        "section": chunk.section,
        "source_url": chunk.source_url,
        "source_updated_at": chunk.source_updated_at.isoformat(),
    }


def get_client(persist_dir: Path | str | None = None):
    import chromadb

    settings = get_settings()
    path = Path(persist_dir) if persist_dir is not None else settings.chroma_dir
    path.mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(path=str(path))


def get_collection(
    *,
    client=None,
    name: str | None = None,
    rebuild: bool = False,
):
    settings = get_settings()
    collection_name = name or settings.collection_name
    if client is None:
        client = get_client()
    if rebuild:
        try:
            client.delete_collection(collection_name)
        except Exception:
            # Missing collection is fine on a fresh rebuild.
            pass
    return client.get_or_create_collection(
        name=collection_name,
        metadata={"hnsw:space": "cosine"},
    )


def upsert_chunks(
    chunks: list[ChunkRecord],
    embeddings: list[list[float]],
    *,
    collection=None,
    client=None,
    rebuild: bool = False,
) -> int:
    """Upsert chunk text + metadata + embeddings. Returns row count upserted."""
    if len(chunks) != len(embeddings):
        raise ValueError("chunks and embeddings must be the same length")
    if collection is None:
        collection = get_collection(client=client, rebuild=rebuild)

    if chunks:
        collection.upsert(
            ids=[chunk.chunk_id for chunk in chunks],
            documents=[chunk.text for chunk in chunks],
            metadatas=[_metadata(chunk) for chunk in chunks],
            embeddings=embeddings,
        )
    return len(chunks)


def collection_counts(collection) -> dict[str, int]:
    """Counts used by /api/health."""
    data = collection.get(include=["metadatas"])
    metadatas = data.get("metadatas") or []
    scheme_ids = {
        meta.get("scheme_id")
        for meta in metadatas
        if isinstance(meta, dict) and meta.get("scheme_id")
    }
    return {"chunks": len(metadatas), "corpus_size": len(scheme_ids)}


def health_counts(*, persist_dir: Path | str | None = None, name: str | None = None) -> dict[str, int]:
    """Safe counts for health checks; returns zeros when the store is absent."""
    try:
        collection = get_collection(client=get_client(persist_dir), name=name)
        return collection_counts(collection)
    except Exception:
        return {"chunks": 0, "corpus_size": 0}
