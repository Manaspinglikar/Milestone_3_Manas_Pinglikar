# Decisions Log

Short architecture decision records (ADRs). Each entry states the decision,
the reason, and how to reverse it.

---

## ADR-001 — Use Python 3.12 for the virtual environment

**Status:** Accepted (Phase 0)

**Context:** The machine's default `python` resolves to an MSYS2/MinGW build
(3.13.x) with no `pip`, and `sentence-transformers`/`torch` wheels are most
reliable on CPython 3.12 here.

**Decision:** Create the venv with the Windows launcher: `py -3.12 -m venv .venv`.

**Consequence:** All commands use `.\.venv\Scripts\python.exe`. A plain
`python` invocation outside the venv will not see the dependencies.

---

## ADR-002 — LLM provider is Groq (OpenAI-compatible), not x.ai

**Status:** Accepted (Phase 1)

**Context:** PRD §7 records `LLM model: https://grok.com/dashboard/api-keys,
qwen/qwen3.8-27b`. `grok.com` is the **Groq** console, and GroqCloud hosts
Qwen models. x.ai's Grok API (`api.x.ai`) serves only `grok-*` models.

**Decision:** Default `GROK_BASE_URL` to `https://api.groq.com/openai/v1`
(OpenAI-compatible) and keep the PRD model id `qwen/qwen3.8-27b`.

**Evidence:** Groq's public model catalogue lists
`qwen/qwen3.8-27b` under **Preview Models**
(https://console.groq.com/docs/models, checked 2026-12-06). The models endpoint
`https://api.groq.com/openai/v1/models` responds 401 without a key, confirming
the base URL.

**Consequence:** `GROK_API_KEY` must be a Groq key. No live completion has been
made yet (no key in this environment); Phase 7 must perform a 1-token smoke
call before claiming the model works end to end.

**Fallback if the preview model is retired:** any Groq-hosted chat model, e.g.
`openai/gpt-oss-20b` or `llama-3.3-70b-versatile`. The id is a single env var
(`LLM_MODEL`), so no code change is required.

---

## ADR-003 — API key is validated lazily, not at import

**Status:** Accepted (Phase 1)

**Context:** Health checks, tests and offline ingestion must run without a
secret.

**Decision:** `Settings` accepts a missing key; `Settings.require_grok_api_key()`
raises `MissingAPIKeyError` and is called immediately before an LLM request
(Phase 7).

**Consequence:** A misconfigured deployment fails at the first `/api/ask`
request with a clear message, not at startup. Phase 9 should add a startup
warning when the key is absent.

---

## ADR-004 — CORS allows the `null` origin

**Status:** Accepted (Phase 0)

**Context:** The UI may be opened directly from disk during the demo; Chromium
sends `Origin: null` for `file://` pages.

**Decision:** Allow `http://localhost:3000`, `http://127.0.0.1:3000` and
`"null"`. No credentials, GET/POST only.

**Reversal:** Remove `"null"` once the frontend is served from a known origin.

---

## ADR-005 — Corpus and settings are separate modules

**Status:** Accepted (Phase 1)

**Context:** The five approved URLs must be immutable and auditable; runtime
knobs (thresholds, models) change per environment.

**Decision:** `backend/corpus.py` owns the scheme list (frozen dataclasses,
derived `APPROVED_URLS`); `backend/config.py` imports it and re-exports it for
convenience. Schemas validate `source_url` against `APPROVED_URLS`, so an
unapproved URL cannot enter a document or chunk record.

**Consequence:** Adding a scheme requires editing corpus.py (and the PRD), not
just an env var.

---

## ADR-006 — Locate page content by walking up from the scheme `<h1>`

**Status:** Accepted (Phase 2)

**Context:** Groww's HTML is a React app whose CSS class names are hashed and
change between deploys; hard-coded selectors would break silently. The visible
page also includes global navigation, app promos and a footer.

**Decision:** `backend/rag/loader.py` finds the `<h1>` that names the scheme,
walks up to the smallest ancestor containing at least four known section
anchors (Minimum investments, Exit load, Fund management, ...), and extracts
text only from that subtree. Extraction then maps those anchors to
intent-aligned sections (expense ratio, exit load, minimum SIP, lock-in,
riskometer, benchmark, fund management, about, fund house). Schema assertions
fail loudly if the scheme name, minimum text band or four distinct intent
sections are missing.

**Consequence:** The loader is resilient to markup churn as long as the visible
heading/label text survives. The raw page text is never committed; only parsed
JSON is cached under the git-ignored `Data/raw/`. UI-only labels ("View
details", "All"), repeated stamp-duty fragments and fund-house contact fields
(phone, e-mail, address) are dropped so the corpus stays facts-only and
PII-free.

---

## ADR-007 — One chunk per loader section, recursive split only when oversized

**Status:** Accepted (Phase 3)

**Context:** The loader already emits small, intent-aligned sections (exit load,
minimum SIP, riskometer, ...). Splitting those blindly into ~500-token windows
would separate a field from its value and weaken citation accuracy. The chunk
gate still needs safe behaviour for a genuinely long page section.

**Decision:** `backend/rag/chunker.py` emits one chunk per section when the
section fits within the ~500-token target. Longer sections are split
paragraph -> sentence -> hard word split, label/value pairs (`Exit load: 1%`,
or a label line followed by its value) are kept whole, adjacent pieces get an
~80-token overlap, and a <100-token piece is folded into its predecessor when
it fits. Every chunk text is prefixed with `<scheme name> — <section>` so it is
self-contained after retrieval. IDs are
`<scheme_id>::<section-slug>::<3-digit index>` and metadata is the full
`ChunkRecord` contract. Cache files are `Data/raw/<scheme_id>.chunks.json`
(git-ignored) and are rewritten only when the chunk payload changes.

**Consequence:** The current corpus is 46 chunks (9-10 per scheme), max 436
tokens, well under the 600-token cap. Sections are 1:1 with intents, so a chunk
never mixes two fact types. `statement_download` has no chunk because none of
the five approved Groww pages contains statement instructions; the no-answer
path must handle that intent rather than invent a source.

---

## ADR-008 — One embedding singleton, cosine space, delete stale ids on re-ingest

**Status:** Accepted (Phase 4)

**Context:** Retrieval must embed queries with exactly the same model and
normalisation used for the corpus, and re-ingestion must not leave orphan rows
when a scheme or section disappears. The local machine also rejects the
sentence-transformers default of Hugging Face symlinks on Windows.

**Decision:** `backend/rag/embedder.py` holds one lazy
`SentenceTransformer("all-MiniLM-L6-v2")` instance per process, encodes
documents in batches of 64 with `normalize_embeddings=True`, converts numpy
`float32` values to plain Python floats (Chroma rejects the numpy scalars), and
exposes `dimension()` for the 384-width sanity check. `backend/rag/store.py`
opens a `PersistentClient` on `Data/chroma`, creates/reuses collection
`mf_faq_chunks` with `hnsw:space=cosine`, and upserts by `chunk_id`. A normal
ingest deletes ids in the collection that no longer exist in the current chunk
files; `--rebuild` drops and recreates the collection before upserting. The
first embedding run downloads the ~90 MB model into the Hugging Face cache
(`%USERPROFILE%\.cache\huggingface`); later runs load from disk.

**Consequence:** `/api/health` now reports `chunks=46` and `corpus_size=5`
from the persisted store, and the counts survive a process restart.
Re-ingesting without changes keeps 46 rows; `--rebuild` also yields 46, proving
the pipeline is idempotent. A cross-process query check returned relevant
chunks for exit load, expense ratio and minimum SIP. Fund-management questions
rank lower by raw embedding because that section is a long bio block, so the
Phase 5 intent section boost is required for the top-3 gate.

---

## ADR-009 — Deterministic retrieval with intent-aware candidate expansion

**Status:** Accepted (Phase 5)

**Context:** The naive pipeline (embed -> top-6 by cosine -> +0.10 section
boost -> top-3) fails for fund-management questions. The Fund management chunk
is a long multi-manager bio, so its raw similarity for "Who is the fund manager
of ...?" ranks *last* among that scheme's nine sections. It therefore never
enters the top-6 candidate set, and boosting cannot rescue a chunk that was not
retrieved. The corpus is tiny, so a wider candidate pool costs little.

**Decision:** `backend/rag/retriever.py`:

1. detects the scheme with `corpus.find_scheme` and the intent with
   `intents.detect_intent`;
2. embeds the query once with the shared embedder;
3. applies the scheme `where` filter when a scheme is named;
4. requests `top_k` candidates normally, but `2 * top_k` when an intent was
   detected (Chroma returns fewer rows when the filter is narrower);
5. converts cosine distance to similarity (`1 - distance`), drops candidates
   below `SIM_FLOOR` (0.30), adds `+0.10` to chunks whose section maps to the
   detected intent (clamped at 1.0), and sorts by
   `(boosted score, raw score, chunk_id)` for stable ties;
6. returns the top `TOP_N` as `RetrievedChunk` objects.

If the detected intent has no section anywhere in the collection (today only
`statement_download`), retrieval returns no chunks so the caller must use the
no-answer path instead of answering from an unrelated section. The no-answer
response is a fixed facts-only message citing the configured AMC index URL.
Retrieval logs scheme, intent, counts, top chunk id and latency, never the raw
question.

**Consequence:** All 10 hand-written probes return the ground-truth section in
the top 3 (9 rank first; the fund-management probe ranks 2nd behind Fund
house). Out-of-corpus questions ("NAV of HDFC Top 100?") and statement-download
questions return empty. Warm retrieval is ~55-75 ms locally, under the 200 ms
budget, including the metadata scan; the first call in a fresh process also
pays the one-time model load.

---

## ADR-010 — Guards run before and after the LLM, never log values

**Status:** Accepted (Phase 6)

**Context:** Advice, performance claims and PII must be stopped deterministically,
without relying on the model to police itself. The output guard must also
produce a stable response contract even when the model over-answers, cites the
wrong link or pads the answer.

**Decision:**

- **PII (`guards/pii.py`).** Regexes cover PAN, grouped or ungrouped Aadhaar,
  e-mail, Indian phone numbers (`+91`/10-digit), OTP-like standalone 4-8 digit
  tokens and 11-18 digit account numbers. `scan()` returns only
  `{"found", "types"}` and the rejection message is static; no matched value is
  returned, logged or embedded in an exception. Four-digit years, numbers
  adjacent to `₹`/`Rs`/`$` or `%`, SIP/amount wording and round amounts
  (`₹500`, `1000`, `50000`) are excluded from the OTP rule so ordinary scheme
  facts (`0.90%` expense ratio, `2026-12-04`) are not treated as secrets.
- **Intent (`guards/intent.py`).** Rules run in a fixed order: advice →
  performance → in-scope fact vocabulary → otherwise ambiguous. Advice includes
  recommendation/opinion wording; performance includes returns/CAGR/XIRR and
  comparison wording. `NAV` is deliberately in-scope so an unsupported fund
  question reaches retrieval's no-answer path instead of a generic refusal. An
  LLM judge is consulted only when the rules are silent, with a 3 s timeout; a
  judge error defaults to `factual` (retrieval and the output guard still
  protect), while no configured key falls back to `out_of_scope`.
- **Refusals (`guards/refusal.py`).** Fixed templates for advice (educational
  link), performance (factsheet/AMC index) and out-of-scope (AMC index). They
  set `refused=True`, carry no scheme citation and never mention a specific
  scheme fact.
- **Output (`guards/output.py`).** `enforce()` keeps at most one URL (a single
  approved model URL is preserved; otherwise the highest-scoring chunk's URL is
  used and other URLs are removed), caps the body at `MAX_ANSWER_SENTENCES` with
  an abbreviation/decimal/URL-aware splitter, drops sentences that make
  performance claims unless the same sentence also contains a protected fact
  term (so expense ratio and exit load percentages survive), and appends
  `Last updated from sources: <date>` exactly once. The date comes from the
  cited chunk when possible. The function is idempotent, so the Phase 7
  "regenerate once, then enforce again" path changes nothing on a second pass.

**Consequence:** 66 guard tests cover every PII type, 21 hand-written intent
cases (100% on the rules-only path), refusal templates, truncation, citation
reduction/replacement, performance stripping and idempotence. The guards are
independent of the LLM, so Phase 7 can wire them around generation without any
network calls in tests.

---

## ADR-011 — Index-based citations, one retry, and a key-optional ask path

**Status:** Accepted (Phase 7)

**Context:** The architecture asks the model to copy the source URL verbatim,
while the implementation plan asks it to cite context by index so orchestration
can map back to chunk metadata. Letting a small model write URLs risks
hallucinated links; returning unresolved markers risks stray `[1]` text in the
UI. The Groq key is also absent in local and CI runs, yet ingestion, health and
all guard/retrieval tests must still pass.

**Decision:**

- The system prompt (`backend/prompts/system.txt`) numbers every context block
  and requires exactly one `Source: [n]` marker. URLs are still present in the
  block metadata for transparency.
- `backend/rag/generator.py` resolves the first valid marker to that chunk's
  URL, removes any other markers, accepts a model-written URL only if it is in
  `APPROVED_URLS`, strips Qwen-style `<think>` blocks, and returns
  `GeneratedAnswer(text, cited_chunk_ids, model)`.
- Requests use `temperature=0`, `max_tokens=220` and a 20 s timeout. Transport
  errors, timeouts, HTTP 429 and 5xx are retried once; other 4xx responses fail
  immediately. Missing/empty `GROK_API_KEY` raises `LLMUnavailable` without a
  network call.
- `backend/api/ask.py` runs the fixed order: PII (400) → intent refusal →
  retrieval/no-answer → generation → output guard. `LLMUnavailable` becomes a
  friendly HTTP 503 with a fixed facts-only message. Logs carry intent, scheme,
  score, chunk ids, citation host and latency, never the question or answer.
- `/api/examples` serves three questions that the corpus can actually answer,
  replacing the architecture's illustrative capital-gains example (no approved
  page contains that section yet).

**Consequence:** 30 new tests (16 generator with `httpx.MockTransport`, 14 API
with mocked retrieval/generation) exercise citation resolution, retries,
timeouts, refusals, PII rejection, no-answer and 503 paths without any network
call; the suite is 241 tests. The live-Groq half of the Phase 7 gate (10 factual
questions, p95 < 6 s on 20 requests) remains pending until `GROK_API_KEY` is
added; the same `POST /api/ask` path is what those probes will exercise.

**Update (deployment):** A live check confirms `qwen/qwen3.8-27b` is available
and returns grounded answers. Groq's free tier limits input tokens per minute,
so a 429 now waits for the response's `Retry-After` header (capped at 8 s)
before the single retry. A burst of ~30 golden questions still exceeds the
free-tier cap; the offline golden set remains the release gate.

---

## ADR-012 — Static, framework-free UI served by the API

**Status:** Accepted (Phase 8)

**Context:** Phase 8 needs a Claude-inspired single page with example chips,
citation cards, refusal and error states, keyboard access and WCAG AA contrast.
The prototype has no Node toolchain, and adding a framework build would make a
fresh-clone demo heavier for no product benefit. The UI must also never reflect
server text as markup.

**Decision:**

- `frontend/` is plain HTML, CSS and JavaScript with no build step. FastAPI
  mounts it at `/` with `StaticFiles(html=True)` after the API routers, so
  `uvicorn backend.app:app` serves both the page and `POST /api/ask` from one
  origin.
- `frontend/config.js` sets `apiBase` (empty means same origin). A `?api=...`
  query parameter overrides it for split deployments; the existing CORS list
  covers `localhost:3000` and `Origin: null`.
- All server text is inserted with `textContent` and created elements; the code
  never uses `innerHTML`. Answer cards parse the enforced response into a clean
  body, one citation anchor (`target="_blank"`, `rel="noopener noreferrer"`) and
  the muted freshness line. `refused` selects the refusal card; a citation with
  no `source_updated_at` selects the neutral no-answer card.
- Error paths render fixed facts-only notices for HTTP 400/422/503 and network
  failures; HTML is static, so no stack trace or provider payload reaches the
  page.
- Visual system: warm neutral surfaces, serif heading, sans body, no decorative
  gradients, pulse-only shimmer disabled under `prefers-reduced-motion`.

**Consequence:** Four smoke tests (`tests/test_frontend.py`) cover the served
page, assets, API routes surviving the static mount, and the no-`innerHTML`
rule; the suite is 245 tests. Lighthouse against the live page scored **100**
for accessibility, best practices and SEO with no failing audits. Keyboard tab
order starts on the three chips, then the textarea and send button; Enter
activates a focused chip and submits the question. An iframe viewport probe
showed no horizontal overflow at 360 px (mobile media query active) or 1440 px
(820 px centred column). The manual Chrome/Edge matrix and the live-Groq answer
path remain part of the Phase 9 release gate.

---

## ADR-013 — Golden evaluation with a committed corpus snapshot

**Status:** Accepted (Phase 9)

**Context:** The release gate needs a repeatable evaluation of citation
compliance, refusal behaviour, PII rejection and fact accuracy. A test that
depends on `Data/raw` or `Data/chroma` would skip on a fresh clone, and a test
that mocks both retrieval and generation would not exercise the pipeline.

**Decision:**

- `tests/golden/questions.yaml` holds 41 items: 30 factual questions (six fact
  types across all five schemes), seven refusal items, two PII attempts and two
  in-scope/no-answer items.
- `tests/golden/corpus.json` is a committed snapshot of the 46 ingested chunks.
  It is regenerated with the corpus, so the evaluation does not need network
  access or the git-ignored `Data/` tree.
- The default run embeds the snapshot into a throwaway Chroma collection and
  replaces only the LLM with a deterministic stub. The stub states the fact from
  the chunk that matches the question's intent, so retrieval, scheme filtering,
  guards, citation resolution and formatting are still real.
- `pytest tests/test_golden.py --live` skips the stub and runs the same items
  against Groq and the persisted store. It skips with a clear message when
  `GROK_API_KEY` is absent or the store is empty.
- Fact accuracy requires ≥90%; citation and refusal compliance require 100%.
  The citation audit asserts the URL equals the expected scheme page, appears
  exactly once in the answer, and matches the freshness date.

**Consequence:** `pytest -q` stays hermetic and runs 260 tests. The CI half of
the gate reports 100% fact accuracy, citation compliance and refusal compliance;
the live half remains pending until a key is configured.

---

## ADR-014 — Demo hardening: body limits, rate limiting, statement intent

**Status:** Accepted (Phase 9)

**Context:** The release gate asks for rate limiting, bounded request bodies,
no PII in logs and a graceful answer for document-download questions. The
frontend only sends small JSON, but the API is publicly reachable during a demo.

**Decision:**

- A `SlidingWindowLimiter` in `backend/rate_limit.py` allows 30 requests per
  minute per client IP for `POST /api/ask`, returns HTTP 429 with `Retry-After`,
  and is disabled by `RATE_LIMIT_PER_MINUTE=0`. State is in-process, which
  matches the single-process demo; tests reset it per test.
- `BodyLimitMiddleware` rejects `POST /api/ask` bodies over 16 KiB with HTTP 413
  and non-JSON media types with HTTP 415 before FastAPI parses the body. The
  middleware is added before CORS so CORS stays outermost.
- The intent guard checks a statement-request pattern before the performance
  rules. This stops "capital gains statement" from being refused as a
  performance question; the retriever correctly returns the no-answer path
  because no approved page documents statements.
- The UI maps HTTP 429 to a "Too many questions" notice. `.env` remains ignored
  and untracked, and logs continue to record intent/type only, never question
  text or PII values.

**Consequence:** `tests/test_hardening.py` covers 413, 415, 429, the disabled
limiter, `.env` hygiene and a log grep for a test PAN/e-mail. The full suite is
green at 260 tests.

---

## ADR-015 — Vercel frontend + Render backend for the public demo

**Status:** Accepted (deployment)

**Context:** The project needs a shareable URL, and Vercel is the preferred
frontend host. The runtime stack (`torch`, `sentence-transformers`, ChromaDB)
does not fit Vercel Functions: this checkout's `site-packages` is about 1.3 GB
against the standard 500 MB Python bundle limit, and ChromaDB needs a writable
filesystem while Vercel only provides ephemeral `/tmp`. Ingestion also needs
network access plus the MiniLM download.

**Decision:**

- **Render** runs the Python backend via `render.yaml`: build installs
  CPU-only torch (`https://download.pytorch.org/whl/cpu`, to avoid the
  multi-GB CUDA wheel), then requirements, then runs
  `python -m backend.ingest --all`; start runs
  `uvicorn backend.app:app --host 0.0.0.0 --port $PORT`; health check is
  `/api/health`. The Groq key lives in the Render dashboard, never in git.
- **Vercel** serves the static UI and one dependency-free Node function,
  `api/proxy.js`. `vercel.json` sets `outputDirectory: "Public"` and rewrites
  the four API routes (`ask`, `examples`, `schemes`, `health`) to the proxy.
- The proxy forwards only those allowlisted paths to `BACKEND_URL`, caps the
  body at 16 KiB, forwards `X-Forwarded-For` and never logs the question.
- Render runs with `TRUST_FORWARDED_FOR=true`, so the rate limiter keys on the
  visitor address forwarded by Vercel. The flag remains `false` by default for
  direct deployments where the header could be spoofed.
- The UI directory is `Public/` (renamed from `frontend/`) to make the Vercel
  static output explicit. `backend/app.py`, tests, README and deployment docs
  were updated to the new path.
- The earlier `[tool.vercel]` FastAPI entrypoint in `pyproject.toml` is kept for
  reference, but `.vercelignore` excludes it so the static project does not
  select the Python preset and attempt to bundle torch/ChromaDB.

**Consequence:** The browser only talks to the Vercel origin, so no CORS change
is needed and the API key never reaches the client. The trade-off is two
services to operate: Render can sleep on the free tier (30–60 s cold start), and
the Vercel proxy adds one network hop. `tests/test_deploy.py` keeps the Vercel
config, proxy allowlist, `.vercelignore` and Render commands aligned;
`tests/test_hardening.py` covers the forwarded-IP rate-limit behaviour. The full
deployment click path is in `Docs/deploy-vercel.md`.

