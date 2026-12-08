"""Phase 7 gate: ``POST /api/ask`` orchestration with a mocked LLM."""

from __future__ import annotations

import logging
from datetime import date

import pytest
from fastapi.testclient import TestClient

from backend.api import ask as ask_module
from backend.app import app
from backend.config import APPROVED_SCHEMES, APPROVED_URLS, get_settings
from backend.rag import generator
from backend.rag.generator import GeneratedAnswer
from backend.schemas import RetrievedChunk

ELSS = next(s for s in APPROVED_SCHEMES if s.scheme_id == "mosl_elss")
NIFTY = next(s for s in APPROVED_SCHEMES if s.scheme_id == "mosl_nifty500")
SOURCE_DATE = date(2026, 12, 4)


def _chunk(scheme=ELSS, section: str = "Exit load", score: float = 0.8) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=f"{scheme.scheme_id}::exit-load::001",
        text=f"{scheme.scheme_name} — {section}\nExit load: Nil.",
        scheme_id=scheme.scheme_id,
        scheme_name=scheme.scheme_name,
        section=section,
        source_url=scheme.url,
        source_updated_at=SOURCE_DATE,
        score=score,
    )


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def _post(client: TestClient, question: str):
    return client.post("/api/ask", json={"question": question})


def _set_factual(monkeypatch: pytest.MonkeyPatch, *, chunks=None) -> dict[str, int]:
    chunks = [_chunk()] if chunks is None else chunks
    calls = {"search": 0, "generate": 0}

    def fake_search(question: str):
        calls["search"] += 1
        return chunks

    def fake_generate(question: str, retrieved):
        calls["generate"] += 1
        return GeneratedAnswer(
            text=f"The exit load is Nil. Source: {ELSS.url}",
            cited_chunk_ids=(chunks[0].chunk_id,),
            model="test-model",
        )

    monkeypatch.setattr(ask_module.retriever, "search", fake_search)
    monkeypatch.setattr(ask_module.generator, "generate", fake_generate)
    return calls


def test_factual_answer_has_one_allowed_citation_and_freshness(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _set_factual(monkeypatch)
    response = _post(client, "What is the exit load for the ELSS fund?")

    assert response.status_code == 200
    payload = response.json()
    assert payload["refused"] is False
    assert payload["citation_url"] == ELSS.url
    assert payload["citation_url"] in APPROVED_URLS
    assert payload["source_updated_at"] == SOURCE_DATE.isoformat()
    assert payload["answer"].count("Last updated from sources:") == 1
    assert len(ask_module.output.URL_RE.findall(payload["answer"])) == 1
    assert calls == {"search": 1, "generate": 1}


def test_answer_is_capped_at_three_sentences(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    chunks = [_chunk()]
    monkeypatch.setattr(ask_module.retriever, "search", lambda question: chunks)
    monkeypatch.setattr(
        ask_module.generator,
        "generate",
        lambda question, retrieved: GeneratedAnswer(
            text=(
                "One. Two. Three. Four. "
                f"Source: {ELSS.url}"
            )
        ),
    )
    payload = _post(client, "What is the exit load for the ELSS fund?").json()
    assert ask_module.output.count_sentences(payload["answer"]) == 3


@pytest.mark.parametrize(
    "question",
    [
        "Should I buy the ELSS fund?",
        "Is the flexi cap fund a good investment?",
    ],
)
def test_advice_is_refused_without_retrieval_or_llm(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, question: str
) -> None:
    def boom(*args, **kwargs):  # pragma: no cover
        raise AssertionError("advice must not search or generate")

    monkeypatch.setattr(ask_module.retriever, "search", boom)
    monkeypatch.setattr(ask_module.generator, "generate", boom)

    response = _post(client, question)
    assert response.status_code == 200
    payload = response.json()
    assert payload["refused"] is True
    assert payload["citation_url"] is None
    assert payload["source_updated_at"] is None


def test_performance_is_refused_without_llm(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        ask_module.generator, "generate", lambda *args: pytest.fail("LLM called")
    )
    payload = _post(client, "What returns has the ELSS fund given?").json()
    assert payload["refused"] is True
    assert "return calculations" in payload["answer"]


def test_out_of_scope_is_refused(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ask_module.retriever, "search", lambda question: [])
    payload = _post(client, "What is the weather in Mumbai?").json()
    assert payload["refused"] is True
    assert payload["citation_url"] is None


def test_pii_is_rejected_without_echo_or_retrieval(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*args, **kwargs):  # pragma: no cover
        raise AssertionError("PII must stop before retrieval")

    monkeypatch.setattr(ask_module.retriever, "search", boom)
    monkeypatch.setattr(ask_module.generator, "generate", boom)

    secret = "ABCDE1234F"
    response = _post(client, f"My PAN is {secret}, what is the exit load?")
    assert response.status_code == 400
    assert secret not in response.text
    assert "privacy" in response.json()["detail"].lower()


def test_no_match_returns_the_facts_only_message(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ask_module.retriever, "search", lambda question: [])
    monkeypatch.setattr(
        ask_module.generator, "generate", lambda *args: pytest.fail("LLM called")
    )
    response = _post(client, "What is the NAV of HDFC Top 100?")
    assert response.status_code == 200
    payload = response.json()
    assert payload["refused"] is False
    assert payload["citation_url"] == get_settings().amc_index_url
    assert "couldn't find" in payload["answer"].lower()


def test_llm_failure_returns_friendly_503(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ask_module.retriever, "search", lambda question: [_chunk()])

    def fail(question, chunks):
        raise generator.LLMUnavailable("provider down")

    monkeypatch.setattr(ask_module.generator, "generate", fail)
    response = _post(client, "What is the exit load for the ELSS fund?")
    assert response.status_code == 503
    assert response.json()["detail"] == generator.UNAVAILABLE_MESSAGE
    assert "Traceback" not in response.text


def test_logs_do_not_contain_the_question(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _set_factual(monkeypatch)
    question = "What is the exit load for the ELSS fund?"
    caplog.set_level(logging.INFO)
    assert _post(client, question).status_code == 200
    assert question not in caplog.text
    assert "status=ok" in caplog.text
    assert "citation_host=groww.in" in caplog.text


def test_blank_question_is_rejected_by_validation(client: TestClient) -> None:
    response = client.post("/api/ask", json={"question": "   "})
    assert response.status_code == 422


def test_too_long_question_is_rejected(client: TestClient) -> None:
    response = client.post("/api/ask", json={"question": "a" * 501})
    assert response.status_code == 422


def test_examples_are_three_answerable_questions(client: TestClient) -> None:
    response = client.get("/api/examples")
    assert response.status_code == 200
    payload = response.json()
    assert len(payload) == 3
    assert all(isinstance(question, str) and question for question in payload)


def test_schemes_lists_the_five_approved_pages(client: TestClient) -> None:
    response = client.get("/api/schemes")
    assert response.status_code == 200
    payload = response.json()
    assert len(payload) == 5
    assert {item["scheme_id"] for item in payload} == {
        scheme.scheme_id for scheme in APPROVED_SCHEMES
    }
    assert {item["url"] for item in payload} == set(APPROVED_URLS)
