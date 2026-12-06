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
