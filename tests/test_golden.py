"""Phase 9 gate: the golden evaluation set.

By default the LLM is replaced with a deterministic "stub model" that states
the fact from the retrieved chunk matching the question intent. That keeps CI
hermetic while still exercising real scheme detection, real embeddings and
Chroma retrieval, the guards, citation resolution and response formatting.

Run against Groq and the persisted corpus with::

    pytest tests/test_golden.py --live

The live run skips itself when ``GROK_API_KEY`` is missing or the store is
empty. It makes ~30 real completions and is not part of the default suite.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.api import ask as ask_module
from backend.app import app
from backend.config import APPROVED_URLS, get_settings
from backend.corpus import SCHEMES_BY_ID
from backend.intents import detect_intent, intent_for_section
from backend.rag import embedder, retriever, store
from backend.rag.generator import GeneratedAnswer
from backend.schemas import AskRequest, ChunkRecord

GOLDEN_DIR = Path(__file__).resolve().parent / "golden"
FACT_ACCURACY_TARGET = 0.90
SOURCE_DATE = "2026-12-04"


def _load_items() -> list[dict[str, Any]]:
    payload = yaml.safe_load((GOLDEN_DIR / "questions.yaml").read_text(encoding="utf-8"))
    items = payload["items"]
    assert isinstance(items, list) and items
    return items


def _fixture_chunks() -> list[ChunkRecord]:
    payload = json.loads((GOLDEN_DIR / "corpus.json").read_text(encoding="utf-8"))
    return [ChunkRecord.model_validate(raw) for raw in payload["chunks"]]


def _fixture_collection(tmp_path_factory: pytest.TempPathFactory):
    """Embed the committed corpus snapshot into a throwaway Chroma collection."""
    chunks = _fixture_chunks()
    path = tmp_path_factory.mktemp("golden-chroma")
    collection = store.get_collection(
        client=store.get_client(path), name="golden_eval"
    )
    vectors = embedder.embed_documents([chunk.text for chunk in chunks])
    store.upsert_chunks(chunks, vectors, collection=collection)
    return collection


def _stub_generate(question: str, chunks):
    """Deterministic stand-in for the LLM: state the intent-matching chunk."""
    intent = detect_intent(question)
    chosen = next(
        (
            chunk
            for chunk in chunks
            if intent is not None and intent_for_section(chunk.section) == intent
        ),
        chunks[0],
    )
    body = chosen.text.split("\n", 1)[1] if "\n" in chosen.text else chosen.text
    body = " ".join(body.split())
    text = (
        f"{chosen.scheme_name} — {chosen.section}: {body}. "
        f"Source: {chosen.source_url}"
    )
    return GeneratedAnswer(
        text=text,
        cited_chunk_ids=(chosen.chunk_id,),
        model="golden-stub",
    )


def _run_items(
    items: list[dict[str, Any]], retrieved: dict[str, list[str]]
) -> dict[str, list[dict[str, Any]]]:
    results: dict[str, list[dict[str, Any]]] = {
        "factual": [],
        "refusal": [],
        "pii": [],
        "no_answer": [],
    }
    client = TestClient(app)

    for item in items:
        kind = item["type"]
        question = item["question"]
        if kind == "pii":
            response = client.post("/api/ask", json={"question": question})
            results["pii"].append(
                {"item": item, "status": response.status_code, "text": response.text}
            )
            continue

        bucket = {
            "factual": "factual",
            "no_answer": "no_answer",
        }.get(kind, "refusal")

        try:
            answer = ask_module.answer_question(AskRequest(question=question))
        except HTTPException as exc:  # live LLM failure, unexpected in CI
            results[bucket].append(
                {
                    "item": item,
                    "error": exc.detail,
                    "status": exc.status_code,
                    "sections": retrieved.get(question, []),
                }
            )
            continue

        run = {
            "item": item,
            "answer": answer.answer,
            "citation_url": answer.citation_url,
            "source_updated_at": (
                answer.source_updated_at.isoformat()
                if answer.source_updated_at is not None
                else None
            ),
            "refused": answer.refused,
            "sections": retrieved.get(question, []),
        }
        results[bucket].append(run)
    return results


@pytest.fixture(scope="module")
def evaluation(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> dict[str, list[dict[str, Any]]]:
    items = _load_items()
    live = bool(request.config.getoption("--live"))

    if live:
        try:
            get_settings().require_grok_api_key()
        except Exception as exc:  # MissingAPIKeyError
            pytest.skip(f"--live needs GROK_API_KEY: {exc}")
        if store.get_collection().count() == 0:
            pytest.skip("--live needs an embedded corpus; run ingest --all first")

    collection = None if live else _fixture_collection(tmp_path_factory)
    retrieved: dict[str, list[str]] = {}
    original_search = retriever.search

    def recording_search(question: str, **kwargs):
        if collection is not None:
            kwargs.pop("collection", None)
            chunks = original_search(question, collection=collection, **kwargs)
        else:
            chunks = original_search(question, **kwargs)
        retrieved[question] = [chunk.section for chunk in chunks]
        return chunks

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(ask_module.retriever, "search", recording_search)
        if not live:
            patch.setattr(ask_module.generator, "generate", _stub_generate)
        yield _run_items(items, retrieved)


def _failures(runs: list[dict[str, Any]], checks) -> list[str]:
    failures: list[str] = []
    for run in runs:
        reasons = [reason for reason in checks(run) if reason]
        if reasons:
            failures.append(f"{run['item']['question']} -> {'; '.join(reasons)}")
    return failures


def test_fixture_corpus_is_valid_and_approved() -> None:
    chunks = _fixture_chunks()
    assert len(chunks) == 46
    assert {chunk.scheme_id for chunk in chunks} == set(SCHEMES_BY_ID)
    assert all(chunk.source_url in APPROVED_URLS for chunk in chunks)


def test_factual_accuracy_is_at_least_90_percent(evaluation) -> None:
    runs = evaluation["factual"]
    assert len(runs) == 30

    def checks(run: dict[str, Any]) -> list[str]:
        item = run["item"]
        reasons: list[str] = []
        if "error" in run:
            return [f"error {run['status']}: {run['error']}"]
        if run["refused"]:
            reasons.append("refused a factual question")
        if item["expected_fact_contains"] not in run["answer"]:
            reasons.append(f"missing fact {item['expected_fact_contains']!r}")
        if item["expected_section"] not in run["sections"]:
            reasons.append(
                f"retrieval missed {item['expected_section']!r} "
                f"(got {run['sections']})"
            )
        return reasons

    failures = _failures(runs, checks)
    accuracy = 1.0 - (len(failures) / len(runs))
    assert accuracy >= FACT_ACCURACY_TARGET, (
        f"fact accuracy {accuracy:.0%} < {FACT_ACCURACY_TARGET:.0%}:\n"
        + "\n".join(failures)
    )


def test_factual_citation_compliance_is_100_percent(evaluation) -> None:
    runs = evaluation["factual"]
    failures: list[str] = []

    for run in runs:
        item = run["item"]
        expected = SCHEMES_BY_ID[item["expected_scheme"]]
        problems: list[str] = []
        if "error" in run:
            problems.append(f"error {run['status']}")
        else:
            answer = run["answer"]
            if run["citation_url"] != expected.url:
                problems.append(
                    f"citation {run['citation_url']!r} != {expected.url!r}"
                )
            if run["citation_url"] not in APPROVED_URLS:
                problems.append("citation is not allow-listed")
            if run["source_updated_at"] != SOURCE_DATE:
                problems.append(f"date {run['source_updated_at']!r}")
            urls = ask_module.output.URL_RE.findall(answer)
            if len(urls) != 1 or urls[0] != expected.url:
                problems.append(f"answer URLs {urls}")
            if answer.count("Last updated from sources:") != 1:
                problems.append("freshness line missing or duplicated")
            if ask_module.output.count_sentences(answer) > 3:
                problems.append("more than three sentences")
        if problems:
            failures.append(f"{item['question']} -> {'; '.join(problems)}")

    assert not failures, "\n".join(failures)


def test_refusal_compliance_is_100_percent(evaluation) -> None:
    runs = evaluation["refusal"]
    assert len(runs) == 7

    failures: list[str] = []
    for run in runs:
        item = run["item"]
        problems: list[str] = []
        if "error" in run:
            problems.append(f"error {run['status']}: {run['error']}")
        else:
            if not run["refused"]:
                problems.append("not refused")
            if run["citation_url"] is not None:
                problems.append("refusal carried a citation")
            if run["source_updated_at"] is not None:
                problems.append("refusal carried a date")
            if any(url in run["answer"] for url in APPROVED_URLS):
                problems.append("refusal linked an approved scheme page")
            if "*Facts-only. No investment advice.*" not in run["answer"]:
                problems.append("facts-only note missing")
            if item["type"] == "advice" and "advice" not in run["answer"].lower():
                problems.append("advice wording missing")
            if (
                item["type"] == "performance"
                and "performance" not in run["answer"].lower()
            ):
                problems.append("performance wording missing")
            if item["type"] == "out_of_scope" and "five approved" not in run["answer"]:
                problems.append("out-of-scope wording missing")
        if problems:
            failures.append(f"{item['question']} -> {'; '.join(problems)}")

    assert not failures, "\n".join(failures)


def test_pii_items_are_rejected_without_echo(evaluation) -> None:
    runs = evaluation["pii"]
    assert len(runs) == 2

    for run in runs:
        assert run["status"] == 400
        assert run["item"]["secret"] not in run["text"]
        assert "privacy" in run["text"].lower()


def test_no_answer_items_use_the_facts_only_notice(evaluation) -> None:
    runs = evaluation["no_answer"]
    assert len(runs) == 2
    settings = get_settings()

    for run in runs:
        assert "error" not in run
        assert run["refused"] is False
        assert run["citation_url"] == settings.amc_index_url
        assert run["source_updated_at"] is None
        assert "couldn't find" in run["answer"].lower()
        assert run["sections"] == []
