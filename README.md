# Mutual Fund FAQ Assistant (Groww · Motilal Oswal)

Facts-only FAQ assistant that answers questions about five Motilal Oswal mutual
fund schemes using only the approved Groww pages. Every answer cites one source
link; no advice, no performance claims, no PII.

- Product requirements: `Docs/PRD.md`
- Architecture: `Docs/architecture.md`
- Phased implementation plan: `Docs/implementation.md`
- Decisions log: `Docs/decisions.md`

## Requirements

- Python **3.12** (use the `py` launcher on Windows; the system `python` may
  point to an MSYS build without pip)
- Node.js only if you swap the placeholder frontend for a framework build

## Setup

```powershell
cd D:\Milestone_4_Manas_Pinglikar
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env   # then fill in GROK_API_KEY (needed from Phase 7)
```

## Run the API

```powershell
uvicorn backend.app:app --reload --port 8000
# GET http://127.0.0.1:8000/api/health
```

Expected response once the corpus is embedded:

```json
{"status": "ok", "corpus_size": 5, "chunks": 46}
```

## Build the corpus

```powershell
python -m backend.ingest --step load    # fetch + parse five pages -> Data/raw
python -m backend.ingest --step chunk   # heading-aware chunks -> Data/raw/*.chunks.json
python -m backend.ingest --step embed   # embed + upsert -> Data/chroma
python -m backend.ingest --all          # load -> chunk -> embed
```

Every stage is idempotent; add `--rebuild` to force a rewrite (for embedding
this deletes and recreates the Chroma collection). The first `--step embed`
downloads the ~90 MB `all-MiniLM-L6-v2` model into the Hugging Face cache;
later runs load it from disk.

## Test retrieval

```powershell
python -m backend.rag.retriever "What is the ELSS lock-in?"
```

Prints the detected scheme and intent, the top-3 sections with their cosine
scores, whether the intent boost applied, and the latency. A question with no
match above the similarity floor prints the facts-only no-answer response with
the AMC index link instead.

## Tests

```powershell
pytest -q
```

## Configuration

All settings live in `backend/config.py` (pydantic-settings) and are documented
in `.env.example`. The LLM is Groq's OpenAI-compatible API with
`qwen/qwen3.8-27b` (see `Docs/decisions.md` ADR-002).

The five approved scheme URLs are defined once in `backend/corpus.py`. Adding a
scheme requires a PRD update plus an edit there.

## Layout

```
Docs/        PRD, architecture, implementation plan, decisions
Data/raw/    cached cleaned pages + chunk caches (git-ignored)
Data/chroma/ persistent vector store       (git-ignored)
backend/     FastAPI app, RAG stages, guards
frontend/    chat UI                       (Phase 8)
tests/       pytest suite
```

## Phase status

- [x] Phase 0 — scaffold, health endpoint, deps, tests
- [x] Phase 1 — config, schemas, corpus, intents
- [x] Phase 2 — loading: fetch, clean, extract, cache five pages
- [x] Phase 3 — chunking: 46 intent-aligned chunks with metadata + overlap
- [x] Phase 4 — embedding + Chroma: 46 vectors, persisted and idempotent
- [x] Phase 5 — retrieval: scheme filter, intent boost, floor, no-answer
- [x] Phase 6 — guards: PII, advice/performance classification, output enforcement
- [ ] Phase 7 — generation + `/api/ask`
- [ ] Phase 8 — frontend
- [ ] Phase 9 — verification and demo
