"""FastAPI entrypoint for the Mutual Fund FAQ Assistant.

Phase 0 scope: liveness only. Ingestion and the RAG pipeline are wired in
later phases (see ``Docs/implementation.md``).
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(
    title="Mutual Fund FAQ Assistant",
    description="Facts-only FAQ assistant for Motilal Oswal schemes listed on Groww.",
    version="0.1.0",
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


@app.get("/api/health")
def health() -> dict[str, object]:
    """Liveness probe. Real corpus and chunk counts arrive in Phase 4."""
    return {"status": "ok", "corpus_size": 0, "chunks": 0}
