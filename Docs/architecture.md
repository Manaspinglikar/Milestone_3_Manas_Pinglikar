# Architecture — Mutual Fund FAQ Assistant (Groww · Motilal Oswal)

**Companion to:** `Docs/PRD.md`
**Status:** Draft

---

## 1. Architecture at a Glance

A single-page chat application backed by a small **FastAPI** service that runs a **RAG** pipeline over a fixed, offline-ingested corpus of five Groww scheme pages.

```
┌──────────────────────────────────────────────────────────────────────┐
│  Browser (Next.js-style SPA or single index.html + JS)                │
│  Claude-inspired UI · welcome line · 3 example questions              │
│  Persistent note: "Facts-only. No investment advice."                 │
└───────────────┬──────────────────────────────────────────────────────┘
                │ POST /api/ask  { question }
                ▼
┌──────────────────────────────────────────────────────────────────────┐
│  FastAPI Backend                                                      │
│                                                                       │
│  1. Input Guard    PII detection/redaction + topic/advice classifier │
│         │                                                             │
│         ├── advice / out-of-scope ──► Refusal Response (facts-only)   │
│         │                                                             │
│  2. Retrieval      embed query (all-MiniLM-L6-v2) → ChromaDB top-k    │
│         │                                                             │
│  3. Grounded LLM   qwen/qwen3.8-27b via Grok API, strict prompt       │
│         │          (answer ≤3 sentences, cite 1 source, no advice)    │
│  4. Output Guard   verify citation ∈ approved URLs, sentence count,   │
│         │          strip performance claims, append source date       │
│         ▼                                                             │
│  Response  { answer, citation_url, source_updated_at, refused }       │
└───────────────┬──────────────────────────────────────────────────────┘
                │
                ▼
        ChromaDB (persistent, local)
        collection: mf_faq_chunks
        populated by the offline ingestion job
```

The five documents are fetched **once, offline**, not at query time. This keeps answers deterministic, avoids scraping live pages on every request, and guarantees the corpus contains only the approved URLs.

---

## 2. Components

| # | Component | Responsibility | Tech |
| --- | --- | --- | --- |
| 1 | **Web UI** | Chat surface, example questions, disclaimer, citation rendering | React/Next.js or vanilla HTML+JS |
| 2 | **API layer** | Validate requests, orchestrate pipeline, enforce response contract | FastAPI (Python 3.11+) |
| 3 | **Ingestion job** (offline) | Load → clean → chunk → embed → upsert into Chroma | Python script `ingest.py` |
| 4 | **Embedder** | Encode chunks and queries into 384-dim vectors | `sentence-transformers/all-MiniLM-L6-v2` |
| 5 | **Vector store** | Persist chunk embeddings + metadata; similarity search | ChromaDB (persistent client) |
| 6 | **Retriever** | Query embedding + top-k search + lightweight re-rank/filter | Chroma + app code |
| 7 | **LLM client** | Grounded answer generation with strict system prompt | Grok API · `qwen/qwen3.8-27b` |
| 8 | **Guards** | PII redaction, advice/out-of-scope detection, output validation | Regex + small classifier / LLM judge |
| 9 | **Config** | Approved URL allow-list, thresholds, model names | `config.py` + `.env` |

---

## 3. RAG Stages (explicit)

### 3.1 Loading

- **Input:** exactly the five approved URLs from PRD §4. No other domains.
- **Fetch:** `httpx` with a browser-like User-Agent, retry with backoff, 15s timeout.
- **Parse:** `BeautifulSoup` + `lxml`; strip `<script>`, `<style>`, nav, footers, cookie banners.
- **Extract:** keep semantic content — scheme name, expense ratio, exit load, minimum SIP, lock-in, riskometer, benchmark, fund management, statement-download instructions, and the "last updated" date if present.
- **Metadata captured per page:**
  ```json
  {
    "scheme_id": "mosl_elss",
    "scheme_name": "Motilal Oswal ELSS Tax Saver Fund Direct Growth",
    "source_url": "https://groww.in/mutual-funds/...",
    "fetched_at": "2026-12-06T10:00:00Z",
    "source_updated_at": "2026-11-28",
    "doc_hash": "sha256:..."
  }
  ```
- **Cache:** raw HTML + cleaned text stored under `Data/raw/<scheme_id>.json` so re-runs are reproducible; `doc_hash` skips re-embedding unchanged pages.
- **Failure policy:** if a page fails to load, abort ingestion for that scheme and fail loudly — never ship a partial corpus silently.

### 3.2 Chunking

- **Strategy:** **heading-aware recursive splitting** (documented choice, per PRD §7).
  1. Split the cleaned document by its section headings (H1–H3).
  2. Within each section, recursively split on paragraph → sentence boundaries to a target size.
- **Parameters:**
  - Target chunk size: **~500 tokens** (fallback **~1,800 characters**).
  - Overlap: **~80 tokens** (~15%) to preserve context across boundaries.
  - Minimum chunk: 100 tokens; merge smaller neighbours into the preceding chunk.
- **Atomic fields:** never split a single field/value pair (e.g. "Exit load: 1% if redeemed within 1 year") across chunks. Short factual blocks are kept whole even if below the minimum.
- **Chunk metadata (all required):**
  ```json
  {
    "chunk_id": "mosl_elss::exit_load::001",
    "scheme_id": "mosl_elss",
    "scheme_name": "...",
    "section": "Exit Load",
    "source_url": "https://groww.in/...",
    "source_updated_at": "2026-11-28",
    "text": "..."
  }
  ```
- **Rationale:** heading-aware chunks align 1:1 with the FAQ intents (expense ratio, exit load, minimum SIP, lock-in, riskometer/benchmark), which improves both retrieval precision and citation accuracy.

### 3.3 Embedding

- **Model:** `all-MiniLM-L6-v2` (384-dim), run locally via `sentence-transformers`. No external embedding API.
- **Normalisation:** L2-normalise vectors; use cosine similarity.
- **Batching:** embed in batches of 64 during ingestion.
- **Same model for queries** — the exact same instance/config is used at query time to avoid embedding drift.
- **Precompute:** embeddings are generated once at ingest and stored in Chroma; the API only embeds the incoming query.

### 3.4 Retrieval

- **Query embedding → Chroma `collection.query(n_results=k, where=...)`.**
- **Top-k:** `k = 6` candidates; return top **3** to the LLM after filtering.
- **Filtering / re-rank (cheap, deterministic):**
  - Drop chunks below a cosine similarity floor (default `0.30`).
  - If the query names a scheme, filter by `scheme_id` metadata first; otherwise search across all five schemes.
  - If the query maps to a known intent (expense ratio, exit load, SIP, lock-in, riskometer, benchmark, statement), boost chunks whose `section` matches that intent.
- **No-answer path:** if no chunk clears the similarity floor, return a facts-only "I couldn't find that in the official pages" message plus the AMC index link — never hallucinate.
- **Citation selection:** the single citation is the `source_url` of the highest-scoring chunk actually used in the answer (not merely the top hit).

---

## 4. Request Flow (end to end)

1. **Receive** `POST /api/ask` with `{ "question": "What is the exit load for the ELSS fund?" }`.
2. **PII guard:** scan for PAN, Aadhaar, account numbers, OTPs, emails, phone numbers. If found → reject with a message and **do not log the payload**.
3. **Intent guard:** classify as `factual` | `advice` | `performance` | `out_of_scope`.
   - `advice` / `performance` / `out_of_scope` → refusal template + educational link. No retrieval.
4. **Retrieve** top chunks (§3.4).
5. **Generate** with the strict system prompt (§5).
6. **Output guard:**
   - citation URL must be in the allow-list;
   - answer ≤ 3 sentences;
   - no return/performance numbers or comparisons;
   - append `Last updated from sources: <date>`.
7. **Respond:**
   ```json
   {
     "answer": "The fund charges an exit load of 1% if units are redeemed within 1 year. ...",
     "citation_url": "https://groww.in/mutual-funds/...",
     "source_updated_at": "2026-11-28",
     "refused": false
   }
   ```

---

## 5. Prompt & Guardrail Design

**System prompt (essentials):**

- You are a facts-only FAQ assistant for Motilal Oswal mutual fund schemes.
- Use **only** the provided context chunks. If the answer isn't there, say so.
- Answer in **at most 3 sentences**.
- Include **exactly one** source link, copied verbatim from the context metadata.
- Never give advice, recommendations, or opinions.
- Never compute or compare returns; refer to the official factsheet instead.
- Never request or repeat personal data.

**Guard layers**

| Layer | Check | Action on failure |
| --- | --- | --- |
| Input | PII regexes (PAN `[A-Z]{5}[0-9]{4}[A-Z]`, Aadhaar 12-digit, email, phone) | Reject; no logging of PII |
| Input | Advice/performance classifier (keyword rules + LLM judge fallback) | Refusal + educational link |
| Retrieval | Similarity floor | "Not found in official pages" response |
| Output | Citation allow-list check | Replace with top retrieved chunk's URL |
| Output | Sentence count > 3 | Truncate/regenerate |
| Output | Performance language/numbers | Strip and redirect to factsheet |

**Refusal template:**

> I can only share factual information from official sources and can't offer investment advice. For guidance on choosing schemes, see: `<educational_link>`. *Facts-only. No investment advice.*

---

## 6. API Contract

`POST /api/ask`

| Field | Type | Notes |
| --- | --- | --- |
| `question` | string (1–500 chars) | Required |

`200 OK`

| Field | Type | Notes |
| --- | --- | --- |
| `answer` | string | ≤ 3 sentences, includes "Last updated from sources: " |
| `citation_url` | string | One approved URL |
| `source_updated_at` | string (ISO date) | From chunk metadata |
| `refused` | boolean | True for advice/out-of-scope |

`GET /api/health` → `{ "status": "ok", "corpus_size": 5, "chunks": N }`

`GET /api/examples` → the 3 example questions shown in the UI.

`GET /api/schemes` → the five schemes with names + URLs (used by the UI).

---

## 7. UI Architecture

- **Layout:** centred chat column, generous whitespace, soft neutral palette, serif/sans pairing — inspired by Claude's current interface.
- **Empty state:** welcome line + **3 example question chips** (one per common intent, e.g. "What's the expense ratio of the Flexi Cap Fund?", "What's the ELSS lock-in period?", "How do I download a capital-gains statement?").
- **Persistent footer/badge:** "Facts-only. No investment advice."
- **Answer card:** 1–3 sentence answer, a single prominent **source link**, and a muted "Last updated from sources: …" line.
- **Refusal card:** neutral tone, educational link, no citation presented as an answer source.
- **State:** loading shimmer while awaiting response; errors shown as a facts-only fallback, never a stack trace.
- **Accessibility:** keyboard-navigable chips, ARIA live region for answers, WCAG AA contrast.

---

## 8. Proposed Repository Layout

```
D:\Milestone_4_Manas_Pinglikar
├─ Docs/
│  ├─ Problem Statement.docx
│  ├─ PRD.md
│  └─ architecture.md
├─ Data/
│  ├─ raw/                  # cached cleaned pages (per scheme)
│  └─ chroma/               # persistent ChromaDB store
├─ backend/
│  ├─ app.py                # FastAPI entrypoint
│  ├─ config.py             # URLs, thresholds, model IDs
│  ├─ ingest.py             # Loading → Chunking → Embedding → upsert
│  ├─ rag/
│  │  ├─ loader.py          # §3.1
│  │  ├─ chunker.py         # §3.2
│  │  ├─ embedder.py        # §3.3
│  │  ├─ retriever.py       # §3.4
│  │  └─ generator.py       # Grok LLM client + prompt
│  ├─ guards/
│  │  ├─ pii.py
│  │  ├─ intent.py
│  │  └─ output.py
│  └─ prompts/system.txt
├─ Public/
│  └─ ...                   # chat UI (served by FastAPI / Vercel)
├─ api/
│  └─ proxy.js              # Vercel -> Render API proxy
├─ tests/
├─ vercel.json              # static output + /api rewrites
├─ render.yaml              # Render backend blueprint
└─ README.md
```

---

## 9. Configuration

| Key | Default | Purpose |
| --- | --- | --- |
| `GROK_API_KEY` | — | Grok API auth (never committed) |
| `LLM_MODEL` | `qwen/qwen3.8-27b` | Answer model |
| `EMBED_MODEL` | `all-MiniLM-L6-v2` | Embeddings |
| `CHROMA_PATH` | `Data/chroma` | Persistent store |
| `TOP_K` | `6` | Candidates retrieved |
| `SIM_FLOOR` | `0.30` | Minimum cosine similarity |
| `MAX_ANSWER_SENTENCES` | `3` | Output constraint |
| `APPROVED_URLS` | the 5 PRD URLs | Citation allow-list |

Secrets live in `.env` (git-ignored). The server refuses to start if `GROK_API_KEY` is missing.

---

## 10. Non-Functional Requirements

- **Latency:** p95 end-to-end < 6 s (retrieval < 200 ms; LLM dominates).
- **Determinism:** `temperature = 0`; fixed top-k; versioned corpus via `doc_hash`.
- **Privacy:** no PII persisted; request logs redact question text when PII is detected; no third-party analytics.
- **Freshness:** ingestion is manual/scheduled; `source_updated_at` is surfaced in every answer.
- **Observability:** structured logs per request (intent, top score, chosen chunk id, citation URL, latency) — **without** storing raw questions.
- **Cost:** single LLM call per factual request; refusals require zero LLM calls.

---

## 11. Failure Modes & Mitigations

| Failure | Mitigation |
| --- | --- |
| Scraped page layout changes | Loader schema assertions; ingestion fails loudly |
| Ambiguous query ("exit load?") | Scheme filter if named; otherwise answer for best-matching scheme and state which scheme the citation covers |
| LLM hallucinates a fact | Grounded prompt + answer must be traceable to a returned chunk; similarity floor |
| Wrong/extra citation | Output guard enforces exactly one allow-listed URL |
| Advice request slips through | Two-stage intent guard (rules + judge) + output review |
| PII typed by user | Input guard rejects and avoids logging |
| LLM/API outage | Friendly facts-only "service unavailable" message; no fabricated answer |

---

## 12. Verification Plan

1. **Golden set** — ~30 questions covering all six fact types × five schemes plus advice/performance/PII cases.
2. **Assertions per answer:** correct fact, exactly one citation from the allow-list, ≤ 3 sentences, "Last updated from sources:" present, no advice/performance content.
3. **Refusal tests:** "Should I buy the ELSS fund?", "Which fund gives the best returns?", "What's your PAN?" → all refused correctly.
4. **Retrieval tests:** top-3 chunks contain the ground-truth section for each golden question.
5. **Citation audit:** citation URL must match the scheme named in the answer.
