"""Phase 7 generator tests: prompt shape, citation resolution, retries, failures."""

from __future__ import annotations

from datetime import date

import httpx
import pytest
from pydantic import SecretStr

from backend.config import APPROVED_SCHEMES, get_settings
from backend.rag import generator
from backend.schemas import RetrievedChunk

ELSS = next(s for s in APPROVED_SCHEMES if s.scheme_id == "mosl_elss")
NIFTY = next(s for s in APPROVED_SCHEMES if s.scheme_id == "mosl_nifty500")


def _chunk(scheme=ELSS, section: str = "Exit load", score: float = 0.8) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=f"{scheme.scheme_id}::exit-load::001",
        text=f"{scheme.scheme_name} — {section}\nExit load: Nil.",
        scheme_id=scheme.scheme_id,
        scheme_name=scheme.scheme_name,
        section=section,
        source_url=scheme.url,
        source_updated_at=date(2026, 12, 4),
        score=score,
    )


def _completion(content: str) -> dict:
    return {"choices": [{"message": {"content": content}}]}


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "grok_api_key", SecretStr("test-key"))


def test_context_blocks_are_numbered_with_metadata() -> None:
    context = generator.build_context([_chunk(ELSS), _chunk(NIFTY)])
    assert "[1] chunk_id=mosl_elss::exit-load::001" in context
    assert "[2] chunk_id=mosl_nifty500::exit-load::001" in context
    assert f"source={ELSS.url}" in context
    assert "updated=2026-12-04" in context


def test_messages_include_prompt_context_and_question() -> None:
    messages = generator.build_messages("What is the exit load?", [_chunk()])
    assert messages[0]["role"] == "system"
    assert "facts-only" in messages[0]["content"].lower()
    assert "CONTEXT:" in messages[1]["content"]
    assert "QUESTION: What is the exit load?" in messages[1]["content"]


def test_marker_is_replaced_with_the_chunk_url() -> None:
    text, cited = generator.resolve_citations("The exit load is Nil. Source: [1]", [_chunk()])
    assert text == f"The exit load is Nil. Source: {ELSS.url}"
    assert cited == (_chunk().chunk_id,)


def test_second_marker_maps_to_the_second_chunk() -> None:
    text, cited = generator.resolve_citations("Answer. Source: [2]", [_chunk(ELSS), _chunk(NIFTY)])
    assert NIFTY.url in text
    assert cited == (_chunk(NIFTY).chunk_id,)


def test_model_written_approved_url_is_accepted() -> None:
    text, cited = generator.resolve_citations(f"Fact. Source: {ELSS.url}", [_chunk()])
    assert cited == (_chunk().chunk_id,)
    assert text == f"Fact. Source: {ELSS.url}"


def test_unapproved_url_is_not_cited() -> None:
    text, cited = generator.resolve_citations("Fact. Source: https://evil.example/x", [_chunk()])
    assert "evil.example" in text
    assert cited == ()


def test_out_of_range_marker_is_removed() -> None:
    text, cited = generator.resolve_citations("Fact. Source: [9]", [_chunk()])
    assert "[9]" not in text
    assert cited == ()


def test_only_the_first_marker_is_resolved() -> None:
    text, cited = generator.resolve_citations("Fact [1] [2].", [_chunk(ELSS), _chunk(NIFTY)])
    assert ELSS.url in text
    assert NIFTY.url not in text
    assert cited == (_chunk(ELSS).chunk_id,)


def test_thinking_blocks_are_stripped(monkeypatch: pytest.MonkeyPatch, api_key: None) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(
            200, json=_completion("Respuesta. Source: [1]")
        )

    result = generator.generate(
        "What is the exit load?", [_chunk()], client=_client(handler)
    )
    assert result.text == f"Respuesta. Source: {ELSS.url}"
    assert result.cited_chunk_ids == (_chunk().chunk_id,)
    assert calls["n"] == 1
    assert result.model == get_settings().llm_model


def test_think_tags_are_removed(monkeypatch: pytest.MonkeyPatch, api_key: None) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion(" thinkingplan</think>Answer. Source: [1]"))

    result = generator.generate(
        "What is the exit load?", [_chunk()], client=_client(handler)
    )
    assert result.text.startswith("Answer.")
    assert "plan" not in result.text


def test_transient_error_is_retried_once(monkeypatch: pytest.MonkeyPatch, api_key: None) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(500, json={"error": "boom"})
        return httpx.Response(200, json=_completion("Answer. Source: [1]"))

    result = generator.generate(
        "What is the exit load?", [_chunk()], client=_client(handler)
    )
    assert calls["n"] == 2
    assert ELSS.url in result.text


def test_rate_limit_retry_honors_retry_after(
    monkeypatch: pytest.MonkeyPatch, api_key: None
) -> None:
    calls = {"n": 0}
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(
                429, headers={"retry-after": "3"}, json={"error": "rate"}
            )
        return httpx.Response(200, json=_completion("Answer. Source: [1]"))

    monkeypatch.setattr(generator.time, "sleep", sleeps.append)

    result = generator.generate(
        "What is the exit load?", [_chunk()], client=_client(handler)
    )
    assert calls["n"] == 2
    assert sleeps == [3.0]
    assert ELSS.url in result.text


def test_retry_after_is_bounded() -> None:
    request = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    rate_limited = httpx.HTTPStatusError(
        "rate limited",
        request=request,
        response=httpx.Response(429, headers={"retry-after": "120"}),
    )
    assert (
        generator._retry_after_seconds(rate_limited)
        == generator.MAX_RETRY_AFTER_SECONDS
    )

    server_error = httpx.HTTPStatusError(
        "down", request=request, response=httpx.Response(503)
    )
    assert generator._retry_after_seconds(server_error) == 0.0


def test_client_error_is_not_retried(monkeypatch: pytest.MonkeyPatch, api_key: None) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(400, json={"error": "bad"})

    with pytest.raises(generator.LLMUnavailable):
        generator.generate("What is the exit load?", [_chunk()], client=_client(handler))
    assert calls["n"] == 1


def test_repeated_server_errors_raise_unavailable(
    monkeypatch: pytest.MonkeyPatch, api_key: None
) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503, json={"error": "down"})

    with pytest.raises(generator.LLMUnavailable):
        generator.generate("What is the exit load?", [_chunk()], client=_client(handler))
    assert calls["n"] == 2


def test_timeout_raises_unavailable(api_key: None) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(generator.LLMUnavailable):
        generator.generate("What is the exit load?", [_chunk()], client=_client(handler))


def test_missing_api_key_raises_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "grok_api_key", None)

    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("must not call the API without a key")

    with pytest.raises(generator.LLMUnavailable):
        generator.generate("What is the exit load?", [_chunk()], client=_client(handler))


def test_generate_requires_chunks() -> None:
    with pytest.raises(ValueError):
        generator.generate("What is the exit load?", [])
