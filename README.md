# Mutual Fund FAQ Assistant (Groww · Motilal Oswal)

Facts-only FAQ assistant that answers questions about five Motilal Oswal mutual
fund schemes using only the approved Groww pages. Every answer cites one source
link; no advice, no performance claims, no PII.

- Product requirements: `Docs/PRD.md`
- Architecture: `Docs/architecture.md`
- Phased implementation plan: `Docs/implementation.md`
- Decisions log: `Docs/decisions.md`
- Demo script and release checklist: `Docs/demo.md`
- Vercel + Render deployment guide: `Docs/deploy-vercel.md`

## Requirements

- Python **3.12** (use the `py` launcher on Windows; the system `python` may
  point to an MSYS build without pip)
- No frontend build step: the UI is plain HTML, CSS and JavaScript. The Vercel
  deployment adds one dependency-free Node proxy (`api/proxy.js`); local
  development only needs Python.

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

Metadata routes for the UI: `GET /api/examples` (three question chips) and
`GET /api/schemes` (the five approved schemes and URLs).

## Ask a question

```powershell
$body = @{ question = "What is the ELSS lock-in period?" } | ConvertTo-Json
Invoke-RestMethod http://127.0.0.1:8000/api/ask -Method Post `
  -ContentType "application/json" -Body $body | ConvertTo-Json
```

```json
{
  "answer": "The ELSS fund has a lock-in of 3 years from the date of investment.\n\nSource: https://groww.in/mutual-funds/...\n\nLast updated from sources: 2026-12-04",
  "citation_url": "https://groww.in/mutual-funds/...",
  "source_updated_at": "2026-12-04",
  "refused": false
}
```

Factual answers carry exactly one approved citation and at most three sentences.
Advice, performance and out-of-scope questions return `refused: true` with an
educational link and never call the LLM. PII is rejected with HTTP 400 before
retrieval. If `GROK_API_KEY` is missing or Groq fails, `/api/ask` returns HTTP
503 with a fixed facts-only message instead of inventing an answer.

`POST /api/ask` accepts a JSON object of at most 500 characters per question;
bodies over 16 KiB get HTTP 413 and non-JSON media types get HTTP 415. The
in-process limiter allows 30 requests per minute per IP (HTTP 429 with
`Retry-After`); set `RATE_LIMIT_PER_MINUTE=0` to disable it for local work.

## Use the UI

Start the backend and open <http://127.0.0.1:8000/>:

```powershell
uvicorn backend.app:app --reload --port 8000
```

FastAPI serves `Public/` as static files (`index.html` at `/`), so there is no
separate frontend build. The first load shows the welcome line, three question
chips from `GET /api/examples`, the scheme selector from `GET /api/schemes`, and
the persistent "Facts-only. No investment advice." note.

Factual answers render as one card with the answer body, a single citation link
that opens in a new tab, and a muted `Last updated from sources:` line. Advice
and performance questions render a neutral refusal card with an educational
link and no citation badge. PII attempts, no-answer results and provider errors
render plain facts-only notices; stack traces never reach the browser.

To serve the folder from a different port instead, edit `Public/config.js`
(`apiBase: "http://127.0.0.1:8000"`) or append `?api=http://127.0.0.1:8000` to
the page URL. The backend already allows `localhost:3000` and `Origin: null` in
CORS.

## Deploy (Vercel + Render)

Vercel cannot host this Python backend as-is: `torch`/`sentence-transformers`
exceed the standard function bundle limit, and ChromaDB needs a writable
filesystem. The repository therefore ships a split deployment:

- **Render** runs FastAPI, ChromaDB, MiniLM and the Groq client. `render.yaml`
  provisions the service, installs CPU-only torch (the CUDA wheel is multi-GB),
  runs ingestion at build time, and health-checks `/api/health`.
- **Vercel** serves `Public/` and `api/proxy.js`, a small allowlisted Node
  function that forwards `/api/ask`, `/api/examples`, `/api/schemes` and
  `/api/health` to `BACKEND_URL`.

The browser only calls the Vercel origin, so no CORS change is required and the
Groq key never reaches the frontend. See `Docs/deploy-vercel.md` for the full
click path, environment variables and troubleshooting.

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
pytest -q                              # 269 tests, no network or API key
pytest tests/test_golden.py            # golden set, deterministic stub model
pytest tests/test_golden.py --live     # real Groq + persisted corpus
```

The default golden run embeds the committed snapshot in
`tests/golden/corpus.json` and replaces the LLM with a deterministic stand-in,
so it is hermetic but still exercises real retrieval, the guards and citation
auditing. The `--live` run skips itself when `GROK_API_KEY` is missing or the
Chroma store is empty. See `Docs/demo.md` for the full release checklist.

## Known limitations

- The corpus is five static pages; refresh it with
  `python -m backend.ingest --all --rebuild` after a source change.
- `qwen/qwen3.8-27b` is a GroqCloud Preview model. If it is retired, use a
  documented fallback from ADR-002.
- The rate limiter is per-process, so a multi-worker deployment needs a shared
  store.
- Groq's free tier limits `qwen/qwen3.8-27b` to about 7,000 input tokens per
  minute. A normal demo is fine, but rapid bursts can return 429. The generator
  waits for Groq's `Retry-After` before its single retry; the full `--live`
  golden run makes ~30 completions back-to-back, so it needs pacing or a paid
  tier.

## Configuration

All settings live in `backend/config.py` (pydantic-settings) and are documented
in `.env.example`. The LLM is Groq's OpenAI-compatible API with
`qwen/qwen3.8-27b` (see `Docs/decisions.md` ADR-002).

The five approved scheme URLs are defined once in `backend/corpus.py`. Adding a
scheme requires a PRD update plus an edit there.

On the Vercel split deployment the backend sets `TRUST_FORWARDED_FOR=true` so
the rate limiter keys on the visitor address forwarded by `api/proxy.js`;
leave it `false` when the backend is reachable directly. The full deployment
guide is `Docs/deploy-vercel.md`.

## Layout

```
Docs/        PRD, architecture, implementation plan, decisions, demo/deploy docs
Data/raw/    cached cleaned pages + chunk caches (git-ignored)
Data/chroma/ persistent vector store       (git-ignored)
backend/     FastAPI app, RAG stages, guards, rate limit, body limits
Public/      chat UI served by FastAPI locally and Vercel in production
api/         Vercel Node proxy to the Render backend
tests/       pytest suite + golden questions, corpus snapshot, deploy checks
vercel.json  static UI output + /api rewrites for Vercel
render.yaml  Render blueprint for the Python backend
```

## Phase status

- [x] Phase 0 — scaffold, health endpoint, deps, tests
- [x] Phase 1 — config, schemas, corpus, intents
- [x] Phase 2 — loading: fetch, clean, extract, cache five pages
- [x] Phase 3 — chunking: 46 intent-aligned chunks with metadata + overlap
- [x] Phase 4 — embedding + Chroma: 46 vectors, persisted and idempotent
- [x] Phase 5 — retrieval: scheme filter, intent boost, floor, no-answer
- [x] Phase 6 — guards: PII, advice/performance classification, output enforcement
- [x] Phase 7 — generation + `/api/ask` (live Groq generation verified)
- [x] Phase 8 — frontend: chat UI, examples, citations, refusals, a11y
- [x] Phase 9 — golden set, hardening, demo docs (live spot check verified)
