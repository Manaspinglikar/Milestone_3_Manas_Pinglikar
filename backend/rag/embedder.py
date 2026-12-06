"""Embedding stage: encode chunks and queries with all-MiniLM-L6-v2.

The model is a process-wide singleton so ingestion and retrieval share one
instance. Vectors are L2-normalised for cosine similarity in Chroma.
"""

from __future__ import annotations

from typing import Sequence

DEFAULT_EMBED_MODEL = "all-MiniLM-L6-v2"
DEFAULT_DIMENSION = 384
DEFAULT_BATCH_SIZE = 64

_model = None
_model_name: str | None = None


def get_model(model_name: str = DEFAULT_EMBED_MODEL):
    """Load (and cache) the sentence-transformer model."""
    global _model, _model_name
    if _model is None or _model_name != model_name:
        from sentence_transformers import SentenceTransformer

        _model = SentenceTransformer(model_name)
        _model_name = model_name
    return _model


def dimension(model_name: str = DEFAULT_EMBED_MODEL) -> int:
    """Embedding width reported by the loaded model."""
    model = get_model(model_name)
    getter = getattr(model, "get_embedding_dimension", None)
    if getter is None:
        getter = model.get_sentence_embedding_dimension
    return int(getter())


def embed_documents(
    texts: Sequence[str],
    *,
    model_name: str = DEFAULT_EMBED_MODEL,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> list[list[float]]:
    """Embed corpus texts. Returns L2-normalised vectors in the same order."""
    if not texts:
        return []
    model = get_model(model_name)
    vectors = model.encode(
        list(texts),
        batch_size=batch_size,
        normalize_embeddings=True,
        show_progress_bar=False,
    )
    # Chroma requires plain Python floats; numpy float32 is rejected.
    return [[float(value) for value in vector] for vector in vectors]


def embed_query(
    text: str, *, model_name: str = DEFAULT_EMBED_MODEL
) -> list[float]:
    """Embed a single query with the same model/normalisation as documents."""
    return embed_documents([text], model_name=model_name)[0]


def reset_model() -> None:
    """Test hook: drop the cached model so a different one can be loaded."""
    global _model, _model_name
    _model = None
    _model_name = None
