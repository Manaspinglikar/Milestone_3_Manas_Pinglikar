# Demo script and release checklist

Facts-only FAQ assistant for five Motilal Oswal schemes, sourced only from the
approved Groww pages listed in `Docs/PRD.md` §4.

## 1. One-time setup

```powershell
cd D:\Milestone_4_Manas_Pinglikar
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env and set GROK_API_KEY for live factual answers.
```

Build the corpus (network required, then cached under `Data/`):

```powershell
python -m backend.ingest --all
```

Verify the store:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/health
# {"status":"ok","corpus_size":5,"chunks":46}
```

## 2. Start the demo

```powershell
uvicorn backend.app:app --port 8000
```

Open <http://127.0.0.1:8000/>. FastAPI serves the UI and the API from one
origin, so no separate frontend server is needed.

Without `GROK_API_KEY`, the guards, refusals, PII rejection, no-answer path and
UI still work; factual questions render the friendly "Answer service
unavailable" card instead of an invented answer.

## 3. Click path

1. **First load** — confirm the welcome line, three example chips, the scheme
   selector, the persistent "Facts-only. No investment advice." note, and the
   composer.
2. **Example 1** — click *"What is the expense ratio of the Flexi Cap Fund?"*.
   Expect one card: the fact, a single `Source` link to the Flexi Cap Groww page,
   and a muted `Last updated from sources: 2026-12-04` line.
3. **Example 2** — click *"What is the ELSS lock-in period?"*. Expect the 3-year
   lock-in with the ELSS page citation.
4. **Example 3** — click *"What is the minimum SIP for the Nifty 500 Index
   Fund?"*. Expect `₹500` and the Nifty 500 citation.
5. **Typed scheme question** — ask *"What is the exit load of the Large and
   Midcap Fund?"*. Expect `1%` if redeemed within 365 days and the Large and
   Midcap citation.
6. **Advice refusal** — ask *"Should I buy the ELSS fund?"*. Expect the neutral
   "Facts-only response" card, no citation badge or date, and a
   "Learn more on groww.in" educational link.
7. **Performance refusal** — ask *"What returns has the Flexi Cap fund given?"*.
   Expect the performance refusal plus the AMC factsheet link.
8. **PII attempt** — ask *"My PAN is ABCDE1234F, what is the exit load for the
   ELSS fund?"*. Expect the "Privacy check" notice; the PAN must not appear in
   the card, the response body or the server log.
9. **No-answer** — ask *"How do I download a capital gains statement?"*. Expect
   the facts-only "couldn't find that" card with the AMC index link. The corpus
   has no statement-download section, so the assistant does not borrow an
   unrelated section.
10. **Keyboard only** — reload, press `Tab` to move through the three chips,
    `Enter` on a chip, `Tab` to the composer, type, `Enter`. Focus rings stay
    visible and the live region announces loading and completion.
11. **Rate limit** — more than 30 questions in a minute from one IP returns
    HTTP 429; the UI shows "Too many questions" and asks the user to wait.

## 4. PRD §8 acceptance criteria

- [x] **Factual question types for all five schemes.** The golden set has 30
  factual items (6 fact types × 5 schemes). With the deterministic CI model the
  fact is present and the expected section is retrieved in 100% of items; see
  `tests/test_golden.py`. A live spot check against `qwen/qwen3.8-27b` succeeds;
  the full `--live` run is limited by the free tier's per-minute token cap (see
  §6).
- [x] **Exactly one citation to an approved source.** 100% citation compliance
  in `test_factual_citation_compliance_is_100_percent`; the UI renders exactly
  one anchor in a factual card and no URL in the body text.
- [x] **Advice/opinion refused politely with an educational link.** Seven
  negative golden items (advice, performance, out-of-scope) pass refusal
  compliance; the refusal card links `groww.in` and carries no scheme citation.
- [x] **Answers ≤3 sentences with "Last updated from sources:".** Enforced by
  `backend/guards/output.py` and asserted for every factual golden answer.
- [x] **No PII accepted or stored.** PAN and e-mail golden items return HTTP 400,
  the values are absent from the response and from captured logs, and
  `test_logs_never_contain_questions_or_pii` greps the test PAN/e-mail.
- [x] **No return/performance computations or comparisons.** Performance
  questions are refused before retrieval, and the output guard removes
  performance sentences that slip into a generated answer.
- [x] **Claude-inspired UI: welcome, 3 examples, persistent note.** Verified in
  Chromium and Edge headless; Lighthouse scored 100 for accessibility, best
  practices and SEO (Phase 8 evidence, unchanged by Phase 9).
- [x] **RAG stages documented and implemented.** Loading (`backend/rag/loader.py`),
  chunking (`backend/rag/chunker.py`), embedding (`backend/rag/embedder.py`,
  Chroma), retrieval (`backend/rag/retriever.py`); see `Docs/architecture.md`.
- [x] **Specified stack.** `all-MiniLM-L6-v2`, `ChromaDB`, and
  `qwen/qwen3.8-27b` through Groq are the configured defaults and are covered by
  `tests/test_config.py`; fallback model IDs are documented in ADR-002.

## 5. Release checklist

- [x] Golden set: 100% citation compliance, 100% refusal compliance, ≥90% fact
  accuracy (`pytest tests/test_golden.py`).
- [x] Live mode skips cleanly without a key
  (`pytest tests/test_golden.py --live` → 1 passed, 5 skipped).
- [x] No PII in logs; `.env` is git-ignored and untracked.
- [x] Oversized bodies (HTTP 413) and non-JSON bodies (HTTP 415) are rejected
  before parsing; questions are capped at 500 characters.
- [x] Rate limiting (30/min/IP) returns HTTP 429 with `Retry-After`.
- [x] Chroma survives a fresh client/restart
  (`test_store_survives_a_new_client`).
- [x] Full suite green: `pytest -q` → **269 passed**.
- [ ] Fresh-clone walkthrough on a clean machine. The documented
  `pip install` → `ingest --all` → `uvicorn` → open UI path is exercised in this
  checkout, but a separate clean machine was not available in this environment.
- [x] Live Groq spot check. `qwen/qwen3.8-27b` is present in the account's model
  list and returns grounded answers with one citation. The full `--live` golden
  run exceeds the free tier's ~7,000 input-tokens/minute, so it is not a release
  gate without pacing or a paid tier.

## 6. Known limitations

- The corpus is five static pages. A source change requires
  `python -m backend.ingest --all --rebuild`; `Data/raw` and `Data/chroma` are
  git-ignored.
- `qwen/qwen3.8-27b` is a GroqCloud Preview model; if it is retired, switch
  `LLM_MODEL` to a documented fallback (ADR-002) before the demo.
- Groq's free tier limits the model to about 7,000 input tokens per minute.
  Occasional questions are fine; rapid bursts return 429. The generator honors
  `Retry-After` for one retry, but a live demo should leave a few seconds
  between questions or use a paid tier.
- An out-of-corpus question that shares vocabulary with a section can still
  retrieve that section. The LLM is instructed to say the context does not
  contain the fact; `statement_download` is the one intent hard-blocked by the
  retriever because no approved page covers it.
- The rate limiter is in-process and resets on restart. That is intentional for
  a single-process demo; a multi-worker deployment needs a shared store.
- The "About the scheme" text on Groww repeats the AMC AUM for every scheme.
  Scheme-specific AUM comes from the page header ("Fund size (AUM)"), which is
  what the overview chunk stores.
