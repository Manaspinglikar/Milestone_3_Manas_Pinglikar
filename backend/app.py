"""FastAPI entrypoint for the Mutual Fund FAQ Assistant.

Phase 7 wires ``POST /api/ask`` plus the read-only metadata routes used by the
UI. Health, ingestion and guards keep working without an LLM key.
"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.api.ask import EXAMPLE_QUESTIONS, router as ask_router
from backend.config import APPROVED_SCHEMES
from backend.middleware import BodyLimitMiddleware
from backend.rag.store import health_counts
from backend.schemas import HealthResponse, SchemeInfo

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

app = FastAPI(
    title="Mutual Fund FAQ Assistant",
    description="Facts-only FAQ assistant for Motilal Oswal schemes listed on Groww.",
    version="0.9.0",
)

# Added before CORS so CORS stays the outermost layer and error responses keep
# their cross-origin headers. Only ``POST /api/ask`` is size/media-type checked.
app.add_middleware(BodyLimitMiddleware)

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

app.include_router(ask_router)


@app.get("/api/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Liveness probe with the persisted chunk and scheme counts."""
    counts = health_counts()
    return HealthResponse(
        status="ok",
        corpus_size=counts["corpus_size"],
        chunks=counts["chunks"],
    )


@app.get("/api/examples", response_model=list[str])
def examples() -> list[str]:
    """The three example questions shown in the empty state."""
    return list(EXAMPLE_QUESTIONS)


@app.get("/api/schemes", response_model=list[SchemeInfo])
def schemes() -> list[SchemeInfo]:
    """The five approved schemes with their official pages."""
    return [
        SchemeInfo(scheme_id=scheme.scheme_id, scheme_name=scheme.scheme_name, url=scheme.url)
        for scheme in APPROVED_SCHEMES
    ]


# Mounted last so /api/* and /docs keep priority. ``html=True`` serves
# index.html at "/", which makes ``uvicorn backend.app:app`` a single-server demo.
if FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
