"""FastAPI entrypoint for the Mutual Fund FAQ Assistant.

Phase 4: liveness plus real Chroma corpus counts. Retrieval, guards and
generation are wired in later phases (see ``Docs/implementation.md``).
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.rag.store import health_counts
from backend.schemas import HealthResponse

app = FastAPI(
    title="Mutual Fund FAQ Assistant",
    description="Facts-only FAQ assistant for Motilal Oswal schemes listed on Groww.",
    version="0.4.0",
)

# Browsers load pages served from disk with ``Origin: null``, hence the "null"
# entry alongside the local dev origins.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "null",
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.get("/api/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Liveness probe with the persisted chunk and scheme counts."""
    counts = health_counts()
    return HealthResponse(
        status="ok",
        corpus_size=counts["corpus_size"],
        chunks=counts["chunks"],
    )
