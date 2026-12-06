# Implementation Plan — Mutual Fund FAQ Assistant (Groww · Motilal Oswal)

**Companion to:** `Docs/PRD.md`, `Docs/architecture.md`
**Status:** Draft
**Execution model:** 10 phases, each independently demoable and gated by explicit exit criteria.

---

## 0. How to Use This Document

- Work phases **in order**; each phase lists its **pre-requisites**, **tasks**, **files touched**, **commands**, and **exit criteria (gate)**.
- Do not start a phase until the previous phase's gate passes. Gates are cheap checks, not full test suites.
- Every phase ends with a commit: `git commit -m "phase-N: <summary>"`.
- Effort estimates assume one engineer and are indicative only.

### Phase Map

| Phase | Name | Depends on | Est. effort | Demo produced |
| --- | --- | --- | --- | --- |
| 0 | Project scaffold & tooling | — | 0.5 day | Repo runs, `/api/health` returns ok |
| 1 | Config, schema & corpus definition | 0 | 0.5 day | 5 approved URLs validated; LLM model confirmed |
| 2 | Loading (fetch, clean, cache) | 1 | 1 day | `Data/raw/*.json` populated for 5 schemes |
| 3 | Chunking (heading-aware) | 2 | 1 day | Chunk stats + sample chunks with metadata |
| 4 | Embedding & Chroma ingestion | 3 | 0.5–1 day | Persistent Chroma collection with all chunks |
| 5 | Retrieval (top-k, filter, boost) | 4 | 1 day | CLI query returns correct chunks + scores |
| 6 | Guards (PII, intent, output) | 1 | 1–1.5 days | Guard unit tests pass |
| 7 | Generation & orchestration API | 5, 6 | 1.5 days | `POST /api/ask` returns grounded, cited answer |
| 8 | Frontend UI | 7 | 1.5–2 days | Claude-style chat demo in browser |
| 9 | Verification, hardening & demo | 8 | 1–1.5 days | Golden set passes; demo script ready |

**Total:** ~9–11 working days.

---

## Phase 0 — Project Scaffold & Tooling

**Goal:** A runnable skeleton with the exact directory layout from architecture §8, so every later phase has a home.

### Tasks

1. Create the repo layout:
   ```
   Docs/            (exists)
   Data/raw/
   Data/chroma/
   backend/app.py
   backend/config.py
   backend/ingest.py
   backend/rag/{__init__,loader,chunker,embedder,retriever,generator}.py
   backend/guards/{__init__,pii,intent,output}.py
   backend/prompts/system.txt
   frontend/
   tests/
   ```
2. Create Python virtual environment and install baseline deps:
   `fastapi uvicorn[standard] httpx beautifulsoup4 lxml pydantic pydantic-settings python-dotenv sentence-transformers chromadb pytest`.
3. Add `requirements.txt` (pinned) and `.gitignore` (`.env`, `Data/chroma`, `Data/raw`, `__pycache__`, `.venv`).
4. Add `.env.example` with every key from architecture §9 (no real secrets).
5. Implement `backend/app.py` with only liveness:
   - `GET /api/health` → `{ "status": "ok", "corpus_size": 0, "chunks": 0 }`
   - CORS enabled for `http://localhost:3000` and `file://`.
6. Add `README.md` with setup + run commands.
7. Add `pytest.ini` and a trivial `tests/test_health.py`.

### Commands

```powershell
cd D:\Milestone_4_Manas_Pinglikar
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn backend.app:app --reload --port 8000
pytest -q
```

### Exit criteria (gate)

- [ ] Server boots and `GET /api/health` returns 200 with `status: ok`.
- [ ] `pytest -q` passes.
- [ ] Directory tree matches architecture §8 exactly.
- [ ] `.env` is git-ignored; `.env.example` is committed.

---

## Phase 1 — Config, Schema & Corpus Definition

**Goal:** A single source of truth for the five approved schemes, thresholds, and model identifiers.

### Tasks

1. **`backend/config.py`** (pydantic-settings):
   - `APPROVED_SCHEMES`: list of `{scheme_id, scheme_name, url}` for all five PRD schemes.
   - `APPROVED_URLS`: derived set used by the citation allow-list.
   - `GROK_API_KEY`, `GROK_BASE_URL`, `LLM_MODEL` (default `qwen/qwen3.8-27b`).
   - `EMBED_MODEL` (`all-MiniLM-L6-v2`), `CHROMA_PATH` (`Data/chroma`), `COLLECTION_NAME` (`mf_faq_chunks`), `TOP_K=6`, `TOP_N=3`, `SIM_FLOOR=0.30`, `MAX_ANSWER_SENTENCES=3`.
   - `EDUCATIONAL_LINK` and `AMC_INDEX_URL`.
   - Startup assertion: fail fast if `GROK_API_KEY` is missing **when a request needs the LLM** (do not block health checks in Phase 0–6).
2. **`backend/schemas.py`**: Pydantic models for
   - `AskRequest { question: str, 1..500 chars }`
   - `AskResponse { answer, citation_url, source_updated_at, refused }`
   - `DocumentRecord` and `ChunkRecord` (metadata contract from architecture §3.1/§3.2).
3. **`backend/corpus.py`** (or extend config): the five schemes exactly as in PRD §4:
   | scheme_id | scheme_name | url |
   | --- | --- | --- |
   | `mosl_nifty500` | Motilal Oswal Nifty 500 Index Fund Direct Growth | https://groww.in/mutual-funds/motilal-oswal-nifty-500-index-fund-direct-growth |
   | `mosl_midsmall_fin` | Motilal Oswal Nifty MidSmall Financial Services Index Fund Direct Growth | https://groww.in/mutual-funds/motilal-oswal-nifty-midsmall-financial-services-index-fund-direct-growth |
   | `mosl_flexi` | Motilal Oswal Flexi Cap Fund Direct Growth | https://groww.in/mutual-funds/motilal-oswal-most-focused-multicap-35-fund-direct-growth |
   | `mosl_elss` | Motilal Oswal ELSS Tax Saver Fund Direct Growth | https://groww.in/mutual-funds/motilal-oswal-most-focused-long-term-fund-direct-growth |
   | `mosl_largemid` | Motilal Oswal Large and Midcap Fund Direct Growth | https://groww.in/mutual-funds/motilal-oswal-large-and-midcap-fund-direct-growth |
4. **Validate the LLM model ID** against the Grok API (`GET /models` or a 1-token completion). `qwen/qwen3.8-27b` in the PRD is unusual — if the ID is rejected, keep the config key but document the verified fallback in `Docs/decisions.md`.
5. **`backend/intents.py`**: canonical intent list + keyword table shared by retrieval boost and the intent guard:
   `expense_ratio`, `exit_load`, `minimum_sip`, `lock_in`, `riskometer`, `benchmark`, `statement_download`, `fund_management`.

### Exit criteria (gate)

- [ ] `python -c "from backend.config import APPROVED_SCHEMES; print(len(APPROVED_SCHEMES))"` prints `5`.
- [ ] All five URLs are the exact strings from PRD §4 (no trailing changes).
- [ ] `AskRequest` rejects empty and >500-char questions (unit test).
- [ ] LLM model ID validated or a documented fallback chosen.

---

## Phase 2 — Loading (Fetch, Clean, Cache)

**Goal:** Reproducible, offline corpus under `Data/raw/`, one JSON per scheme.

### Tasks

1. **`backend/rag/loader.py`**
   - `fetch(url)` → `httpx.get` with browser User-Agent, 15 s timeout, 3 retries with exponential backoff.
   - `clean(html)` → BeautifulSoup + lxml; remove `script`, `style`, `nav`, `footer`, `noscript`, cookie/consent nodes; normalise whitespace.
   - `extract(html, scheme)` → semantic blocks: `{section, text}` where section ∈ headings + known field labels. Capture `source_updated_at` from page metadata/date pattern when present, else `fetched_at`.
   - `load_all()` → loops over `APPROVED_SCHEMES`; for each, compute `doc_hash = sha256(cleaned_text)`; skip write if hash unchanged.
   - **Domain guard:** refuse to parse any URL not in `APPROVED_URLS`.
2. **Schema assertions** (fail loudly, per architecture §11):
   - page contains scheme name;
   - at least N (≥4) of the 8 intent sections are found;
   - cleaned text length within a sane band (e.g. 800–200,000 chars).
   If an assertion fails, abort that scheme with a clear error — never silently degrade.
3. **`backend/ingest.py --step load`**: CLI entry that runs `load_all()` and prints a per-scheme summary table.
4. **Cache format** (`Data/raw/<scheme_id>.json`):
   ```json
   {
     "scheme_id": "mosl_elss",
     "scheme_name": "...",
     "source_url": "...",
     "fetched_at": "2026-12-06T10:00:00Z",
     "source_updated_at": "2026-11-28",
     "doc_hash": "sha256:...",
     "sections": [{ "section": "Exit Load", "text": "..." }]
   }
   ```
5. **Snapshot test:** commit a small redacted fixture of one cleaned page under `tests/fixtures/` so parsing tests do not hit the network.

### Exit criteria (gate)

- [ ] `python -m backend.ingest --step load` produces 5 files in `Data/raw/`.
- [ ] Every file passes the schema assertions.
- [ ] Re-running is idempotent (same hashes → no rewrites).
- [ ] Manually verify: expense ratio, exit load, min SIP, lock-in, riskometer, benchmark, statement instructions each present where applicable.

---

## Phase 3 — Chunking (Heading-Aware Recursive)

**Goal:** Chunks aligned 1:1 with FAQ intents, never splitting a field/value pair.

### Tasks

1. **`backend/rag/chunker.py`**
   - `split_sections(doc)` → already sectioned by loader; enforce heading order.
   - `recursive_split(text, size=500 tokens, overlap=80)` → paragraph → sentence → hard split; approximate tokens as `len(text)/3.6`.
   - `merge_small(chunks, min_tokens=100)` → fold neighbours forward.
   - `atomic_blocks(section)` → detect `Label: Value` pairs and keep them whole.
   - `chunk_document(doc)` → emits `ChunkRecord`s with the exact metadata contract:
     `chunk_id, scheme_id, scheme_name, section, source_url, source_updated_at, text`.
2. **`chunk_id` format:** `<scheme_id>::<section_slug>::<3-digit index>` (stable, deterministic).
3. **`backend/ingest.py --step chunk`**: writes `Data/raw/<scheme_id>.chunks.json`.
4. **Stats report:** chunks per scheme, average/min/max token size, overlap check, orphan-section check (a section with zero chunks is an error).
5. **Unit tests** in `tests/test_chunker.py`:
   - no chunk exceeds max size (except atomic blocks, which are flagged);
   - overlap is present between adjacent chunks of the same section;
   - a synthetic "Exit load: 1%" pair is never split;
   - `chunk_id` is unique across the corpus.

### Exit criteria (gate)

- [ ] Every scheme yields ≥ 8 chunks and every intent section is represented.
- [ ] No chunk > 600 tokens (atomic blocks excepted and logged).
- [ ] Chunk IDs unique; metadata complete on 100% of chunks (asserted in test).
- [ ] Inspect 5 random chunks manually — each is self-contained and citable.

---

## Phase 4 — Embedding & Chroma Ingestion

**Goal:** A persistent, queryable Chroma collection built from Phase 3 chunks.

### Tasks

1. **`backend/rag/embedder.py`**
   - Lazy singleton `SentenceTransformer("all-MiniLM-L6-v2")` (384-dim).
   - `embed_documents(list[str])` in batches of 64; `embed_query(str)` uses the **same instance**.
   - L2-normalise; expose `dimension` for sanity checks.
2. **`backend/rag/store.py`** (or inside ingest):
   - `chromadb.PersistentClient(path=CHROMA_PATH)`.
   - Collection `mf_faq_chunks` with `metadata={"hnsw:space": "cosine"}`.
   - Upsert with `ids=chunk_id`, `documents=text`, `metadatas={scheme_id, scheme_name, section, source_url, source_updated_at}`.
   - **Rebuild strategy:** delete-and-recreate the collection on a `--rebuild` flag; otherwise upsert by id. Never leave stale chunks from removed schemes.
3. **`backend/ingest.py --step embed`** plus a `--all` that runs load → chunk → embed.
4. **`GET /api/health`** now reports real `chunks` count and `corpus_size` from Chroma.
5. **Test** `tests/test_embedding.py`: embedding dimension == 384, normalised (norm ≈ 1.0), and a smoke query returns >0 results.
6. First run will download the model (~90 MB) — document this and cache it under the HF cache.

### Commands

```powershell
python -m backend.ingest --all
python -m backend.ingest --all --rebuild   # after changing chunking
```

### Exit criteria (gate)

- [ ] `Data/chroma/` exists and survives a process restart.
- [ ] Health endpoint returns `chunks > 0` and `corpus_size == 5`.
- [ ] Idempotent re-ingest does not duplicate rows (count stable).
- [ ] `--rebuild` yields a byte-stable chunk count for unchanged pages.

---

## Phase 5 — Retrieval (Top-k, Filter, Boost)

**Goal:** Deterministic retrieval that lands the right section in the top 3.

### Tasks

1. **`backend/rag/retriever.py`**
   - `detect_scheme(question)` → match scheme name/fund keywords (Nifty 500, MidSmall Financial, Flexi Cap, ELSS, Large and Midcap).
   - `detect_intent(question)` → map to `backend/intents.py` keywords; `None` if none.
   - `search(question)`:
     1. embed query;
     2. `collection.query(n_results=TOP_K, where={"scheme_id": ...})` if a scheme was named, else unfiltered;
     3. drop results below `SIM_FLOOR`;
     4. boost by `+0.10` when `metadata.section` maps to the detected intent, then re-sort;
     5. return top `TOP_N` with `{chunk_id, text, metadata, score}`.
   - `no_answer()` → the fixed facts-only message + `AMC_INDEX_URL`.
2. **Debug CLI** `python -m backend.rag.retriever "What is the ELSS lock-in?"` printing ranked chunks with scores and sections.
3. **Tests** `tests/test_retriever.py`:
   - scheme-named query returns only that scheme's chunks;
   - intent query ranks the matching section first (≥ 8 of 10 cases);
   - nonsense query returns empty → no-answer path;
   - identical query twice → identical ranking (determinism).

### Exit criteria (gate)

- [ ] 10 hand-written probe queries return the correct section in the top 3.
- [ ] Scheme filter provably excludes other schemes.
- [ ] No-answer path triggers for a clearly out-of-corpus question ("What is the NAV of HDFC Top 100?").
- [ ] Retrieval latency < 200 ms locally (logged).

---

## Phase 6 — Guards (PII, Intent, Output)

**Goal:** All safety and format rules enforced in code, with tests, before any LLM call is wired in.

### Tasks

1. **`backend/guards/pii.py`**
   - Regexes: PAN `[A-Z]{5}[0-9]{4}[A-Z]`, Aadhaar (12 digits with grouping tolerance), email, Indian phone (`+91`/10-digit), OTP-like 4–8 digit standalone tokens, and long account-number-like digit runs.
   - `scan(text) -> {found: bool, types: [...]}`; **never** return or log the matched value.
   - Rejection message: asks the user to remove personal data; states no PII is stored.
2. **`backend/guards/intent.py`**
   - `classify(question) -> "factual" | "advice" | "performance" | "out_of_scope"`.
   - Rules first (advice verbs: should I, buy, sell, hold, recommend, best fund, invest in; performance: returns, CAGR, XIRR, compare, which gives more).
   - LLM judge fallback **only** when rules are inconclusive; judge returns a single label with `temperature=0`; hard timeout 3 s → default `factual` (retrieval + output guard still protect).
3. **`backend/guards/output.py`**
   - `enforce(answer, chunks)`:
     - extract URLs; require exactly one; if zero/multiple → use the citation of the highest-scoring **used** chunk;
     - verify URL ∈ `APPROVED_URLS`;
     - enforce ≤ 3 sentences (split on `. ! ?` with abbreviation guard); if longer → regenerate once, then truncate at sentence boundary;
     - strip performance numbers/phrases (returns, %, CAGR, XIRR) and replace with factsheet link when detected;
     - append `Last updated from sources: <source_updated_at>` if absent.
4. **`backend/guards/refusal.py`** (or constants): refusal template + educational link per architecture §5.
5. **Tests** `tests/test_guards.py` — at minimum 20 cases:
   - PII: PAN, Aadhaar, email, phone, OTP → all caught; that none appear in any log/exception message (assert by capturing logs).
   - Intent: 5 advice, 5 performance, 5 factual, 3 out-of-scope.
   - Output: 4-sentence answer truncated; two citations reduced to one; disallowed URL replaced; "Last updated" appended once only.

### Exit criteria (gate)

- [ ] All guard tests green.
- [ ] No PII value is ever surfaced in logs or error responses (explicit test).
- [ ] Advice/performance classification accuracy ≥ 90% on the 18-case hand set.
- [ ] Output guard is idempotent (running twice changes nothing).

---

## Phase 7 — Generation & Orchestration API

**Goal:** A working `POST /api/ask` that returns grounded, cited, ≤3-sentence answers or a correct refusal.

### Tasks

1. **`backend/prompts/system.txt`** — encode architecture §5 verbatim in intent:
   facts-only; use only context; ≤3 sentences; exactly one verbatim source URL; no advice; no returns/comparisons; never request personal data; if context is insufficient, say so.
2. **`backend/rag/generator.py`**
   - Grok client via `httpx` (base URL + key from config), `temperature=0`, `max_tokens ≈ 220`, 20 s timeout, one retry.
   - Prompt shape: system + `CONTEXT:\n[chunk_id | scheme | section | source | updated]\n<text>` blocks + `QUESTION:`.
   - Return raw text + the chunk IDs cited by index so orchestration can map to metadata.
   - On API error/timeout → raise a typed `LLMUnavailable` (never fabricate).
3. **`backend/api/ask.py`** orchestration, exact order:
   1. validate request;
   2. PII guard → reject;
   3. intent guard → refusal (0 LLM calls);
   4. retrieve → if empty, no-answer response;
   5. generate;
   6. output guard;
   7. build `AskResponse`.
4. **`backend/app.py`** wires routes: `/api/ask`, `/api/health`, `/api/examples`, `/api/schemes`.
   - `/api/examples` returns the 3 UI questions.
   - `/api/schemes` returns `APPROVED_SCHEMES`.
5. **Structured logging** per architecture §10: intent, top score, chosen chunk id, citation host, latency — **no raw question text**.
6. **Tests** `tests/test_api.py` (mock the LLM client):
   - factual → answer + single allow-listed citation + "Last updated from sources:" + `refused: false`;
   - advice → `refused: true`, zero LLM calls (assert mock not called);
   - PII → 400/422 with safe message;
   - no-answer → facts-only message;
   - LLM failure → 503 with friendly message.

### Exit criteria (gate)

- [ ] `POST /api/ask` works end-to-end against the real Grok API for 10 factual questions.
- [ ] Every answer has exactly one allow-listed citation and ≤3 sentences.
- [ ] Advice questions never trigger retrieval or an LLM call.
- [ ] p95 latency < 6 s locally on 20 sequential requests.

---

## Phase 8 — Frontend UI

**Goal:** Claude-inspired single-page chat that satisfies PRD §5.2 and architecture §7.

### Tasks

1. **Scaffold** `frontend/` (vanilla HTML+JS is sufficient and fastest; Next.js acceptable). Env-configurable `API_BASE`.
2. **Empty state**
   - welcome line (one sentence, calm tone);
   - exactly **3 example question chips**, populated from `/api/examples`;
   - persistent note: **"Facts-only. No investment advice."**.
3. **Chat**
   - message list with user/assistant cards;
   - loading shimmer while awaiting;
   - answer card: answer text, one prominent citation link (opens in new tab, `rel="noopener"`), muted `Last updated from sources: …`;
   - refusal card: neutral styling + educational link, no citation badge;
   - errors: facts-only fallback text; never render stack traces.
4. **Scheme explorer (optional, low effort):** dropdown or chips sourced from `/api/schemes` that prefill the question.
5. **Accessibility & polish:** ARIA live region for answers, keyboard focus on chips, WCAG AA contrast, responsive at 360 px and 1440 px, reduced-motion support for shimmer.
6. **Visual QA:** side-by-side against Claude's current UI for spacing, type scale, and restraint (no gradients/noise).

### Exit criteria (gate)

- [ ] Welcome line + 3 examples + disclaimer visible on first load.
- [ ] Citation link is the only link inside a factual answer card.
- [ ] Advice question renders the refusal card with the educational link.
- [ ] Lighthouse accessibility ≥ 90; keyboard-only flow works.
- [ ] Works in Chrome and Edge at mobile and desktop widths.

---

## Phase 9 — Verification, Hardening & Demo Packaging

**Goal:** Prove PRD §8 acceptance criteria and leave a repeatable demo.

### Tasks

1. **Golden set** `tests/golden/questions.yaml` — ~30 items covering 6 fact types × 5 schemes + advice/performance/PII/out-of-scope. Each item: `question`, `expected_fact_contains`, `expected_scheme`, `expected_section`, `type`.
2. **Automated evaluation** `tests/test_golden.py` (LLM mocked for CI; a separate `--live` run hits Grok):
   - correct fact present;
   - exactly one citation, allow-listed, matching the scheme;
   - ≤3 sentences; "Last updated from sources:" present;
   - refusal items → `refused: true` and no fabricated facts;
   - PII items → rejected, no echo.
3. **Citation audit:** for every golden factual answer, assert citation URL == scheme named in the answer.
4. **Hardening checklist**
   - rate-limit `/api/ask` (e.g. 30 req/min/IP) — in-memory is fine for demo;
   - cap question length server-side (already 500) and reject binary/oversized bodies;
   - confirm `.env` never committed; rotate key before public demo;
   - verify logs contain no raw questions or PII;
   - graceful shutdown/restart keeps Chroma intact.
5. **Demo script** `Docs/demo.md`: exact click path — 3 example questions, one scheme-specific question, one advice refusal, one PII attempt, one no-answer question.
6. **README final pass:** setup, ingest, run backend, run frontend, test, known limitations (corpus is 5 static pages; freshness requires re-ingest; model ID caveat).
7. **Optional stretch (only if time remains):** tiny reranker, answer cache keyed by normalised question, Dockerfile + docker-compose.

### Exit criteria (gate / release)

- [ ] All PRD §8 acceptance boxes ticked in `Docs/demo.md` with screenshots/notes.
- [ ] Golden set: 100% citation compliance, 100% refusal compliance, ≥ 90% fact accuracy.
- [ ] No PII in logs (grep the log file for the test PAN/email used in evaluation).
- [ ] Fresh-clone walkthrough works on a clean machine: `pip install` → `ingest --all` → `uvicorn` → open UI.

---

## Cross-Phase Test Matrix

| Area | Test file | Phase introduced |
| --- | --- | --- |
| Health / boot | `tests/test_health.py` | 0 |
| Config / schema | `tests/test_config.py` | 1 |
| Loading & parsing | `tests/test_loader.py` (+ fixture) | 2 |
| Chunking invariants | `tests/test_chunker.py` | 3 |
| Embedding & store | `tests/test_embedding.py` | 4 |
| Retrieval quality | `tests/test_retriever.py` | 5 |
| Guards | `tests/test_guards.py` | 6 |
| API orchestration | `tests/test_api.py` | 7 |
| Golden set (live) | `tests/test_golden.py --live` | 9 |

---

## Risk Register (implementation-time)

| Risk | Phase | Mitigation | Owner |
| --- | --- | --- | --- |
| Groww page markup differs from assumptions | 2 | Schema assertions + fixture test; adapt selectors to actual DOM | Eng |
| `qwen/qwen3.8-27b` ID invalid on Grok | 1 | Validate early; fallback documented in `Docs/decisions.md` | Eng |
| Chunks too large/small for MiniLM | 3 | 500-token target, 600 hard cap, stats report | Eng |
| Advice queries phrased as facts ("ELSS is best for tax?") | 6 | Two-stage guard + output review + golden negative cases | Eng |
| Citation drift (model cites wrong scheme) | 7, 9 | Citation audit against answer's scheme name | Eng |
| Cold-start latency (model load + Chroma) | 7 | Warm singletons at startup; report p95 excluding first call | Eng |
| PII leaking into logs | 6, 9 | Log-without-question policy + grep test in Phase 9 | Eng |

---

## Suggested Commit Sequence

```
phase-0: scaffold repo, health endpoint, deps
phase-1: config, schemas, corpus, intents
phase-2: loader with caching and schema assertions
phase-3: heading-aware chunker + stats
phase-4: embedding + chroma ingestion
phase-5: retriever with scheme/intent filtering
phase-6: pii, intent, output guards
phase-7: grok generator + /api/ask orchestration
phase-8: claude-style chat ui
phase-9: golden set, hardening, demo docs
```
