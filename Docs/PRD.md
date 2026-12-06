# PRD — Mutual Fund FAQ Assistant (Groww · Motilal Oswal)

**Status:** Draft
**Source:** `Docs/Problem Statement.docx`

---

## 1. Overview

We are picking **Groww** (https://groww.in/) as the platform for this project, scoped to one AMC: **Motilal Oswal Mutual Fund** (https://groww.in/mutual-funds/amc/motilal-oswal-mutual-funds).

We are building a small **FAQ assistant** that answers factual questions about mutual fund schemes — e.g. expense ratio, exit load, minimum SIP, lock-in (ELSS), riskometer, benchmark, and how to download statements — using **only official public pages**. Every answer must include **one source link**. The assistant gives **no advice**.

## 2. Problem & Users

**Who this helps**

- Retail users comparing mutual fund schemes.
- Support/content teams answering repetitive MF questions.

**Problem:** Scheme facts are scattered across AMC and platform pages, and users repeatedly ask the same factual questions. Users also need a trustworthy answer that always points back to the official source.

## 3. Goals & Non-Goals

**Goals**

- Answer factual queries about the in-scope schemes accurately, using only the approved public sources.
- Always show one clear citation link per answer.
- Politely refuse advice/opinion questions and redirect to a relevant educational link.
- Deliver a working prototype with a clean, Claude-inspired UI.

**Non-Goals (explicitly out of scope)**

- Investment advice, recommendations, or buy/sell guidance.
- Performance claims, return calculations, or scheme comparisons.
- Handling personal or financial data (see Constraints).
- Sources beyond the approved public links.

## 4. Scope — Corpus

Pick one AMC and 3–5 schemes under it (one large-cap, one flexi-cap, one ELSS, etc.). The corpus for this build is the following five Motilal Oswal schemes:

| Sr. No. | Scheme | URL |
| --- | --- | --- |
| 1 | Motilal Oswal Nifty 500 Index Fund Direct Growth | https://groww.in/mutual-funds/motilal-oswal-nifty-500-index-fund-direct-growth |
| 2 | Motilal Oswal Nifty MidSmall Financial Services Index Fund Direct Growth | https://groww.in/mutual-funds/motilal-oswal-nifty-midsmall-financial-services-index-fund-direct-growth |
| 3 | Motilal Oswal Flexi Cap Fund Direct Growth | https://groww.in/mutual-funds/motilal-oswal-most-focused-multicap-35-fund-direct-growth |
| 4 | Motilal Oswal ELSS Tax Saver Fund Direct Growth | https://groww.in/mutual-funds/motilal-oswal-most-focused-long-term-fund-direct-growth |
| 5 | Motilal Oswal Large and Midcap Fund Direct Growth | https://groww.in/mutual-funds/motilal-oswal-large-and-midcap-fund-direct-growth |

> **Note:** Do not use any sources other than the links given above to generate the prompt/corpus.

## 5. Functional Requirements

### 5.1 FAQ Assistant (working prototype)

1. **Factual answers only.** Handle queries such as:
   - "Expense ratio?"
   - "ELSS lock-in?"
   - "Minimum SIP?"
   - "Exit load?"
   - "Riskometer / benchmark?"
   - "How to download capital-gains statement?"
2. **Citation required.** Every answer must show **one clear citation link** to the official source used.
3. **Refuse advice.** Refuse opinionated/portfolio questions (e.g. "Should I buy/sell?") with a polite, facts-only message and a relevant educational link.
4. **Answer style.** Keep answers **≤ 3 sentences** and append **"Last updated from sources: "** with the source date.

### 5.2 UI Requirements

- Beautiful UI inspired by **Claude's current UI**: a welcome line plus **3 example questions**.
- Persistent note: **"Facts-only. No investment advice."**

## 6. Constraints

- **Public sources only.** No screenshots of the app back-end; no third-party blogs as sources.
- **No PII.** Do not accept or store PAN, Aadhaar, account numbers, OTPs, emails, or phone numbers.
- **No performance claims.** Do not compute or compare returns; link to the official factsheet if asked.
- **Clarity & transparency.** Answers ≤ 3 sentences; include "Last updated from sources: ".

## 7. Technical Architecture (RAG)

This is the demo project. The architecture must explicitly call out **each stage of RAG**: **Loading → Chunking → Embedding → Retrieval**.

| Stage | Requirement |
| --- | --- |
| **Loading** | Ingest only the approved public pages listed in §4. |
| **Chunking** | Strategy is left to the implementing LLM coding agent's choice (must be documented). |
| **Embedding** | `all-MiniLM-L6-v2` |
| **Retrieval** | Retrieve relevant chunks and ground the answer; return the source link. |
| **Vector DB** | `ChromaDB` |
| **LLM** | `qwen/qwen3.8-27b` via Grok API (https://grok.com/dashboard/api-keys) |

## 8. Acceptance Criteria

- [ ] Assistant answers the listed factual question types for all five in-scope schemes.
- [ ] Every answer contains exactly one clear citation link to an approved source.
- [ ] Advice/opinion questions are refused politely with a facts-only message and an educational link.
- [ ] Answers are ≤ 3 sentences and include "Last updated from sources: ".
- [ ] No PII fields are accepted or stored anywhere in the flow.
- [ ] No return/performance computations or scheme comparisons are produced.
- [ ] UI shows a Claude-inspired welcome line, 3 example questions, and the "Facts-only. No investment advice." note.
- [ ] RAG pipeline explicitly implements and documents Loading, Chunking, Embedding, and Retrieval.
- [ ] Stack uses `all-MiniLM-L6-v2`, `ChromaDB`, and `qwen/qwen3.8-27b` as specified.

## 9. Open Questions

- Which chunking strategy and chunk size will be used? (owner: implementing engineer)
- How will "Last updated from sources" timestamps be captured and displayed?
- Which educational link should be used for advice refusals?
