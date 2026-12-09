"""Phase 9 hardening: rate limiting, body limits, no-PII logs, secret hygiene."""

from __future__ import annotations

import logging
import subprocess

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.config import PROJECT_ROOT, get_settings
from backend.middleware import MAX_BODY_BYTES, TOO_LARGE_MESSAGE
from backend.rate_limit import RATE_LIMIT_MESSAGE


@pytest.fixture()
def zero_rate_limit(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "0")
    get_settings.cache_clear()
    yield
    monkeypatch.delenv("RATE_LIMIT_PER_MINUTE", raising=False)
    get_settings.cache_clear()


def _client() -> TestClient:
    return TestClient(app)


def _post_advice(client: TestClient):
    # A refusal answer needs no retrieval or LLM, so the limit test is offline.
    return client.post("/api/ask", json={"question": "Should I buy the ELSS fund?"})


def test_rate_limit_returns_429_with_retry_after() -> None:
    client = _client()
    limit = get_settings().rate_limit_per_minute

    for _ in range(limit):
        assert _post_advice(client).status_code == 200

    limited = _post_advice(client)
    assert limited.status_code == 429
    assert limited.json()["detail"] == RATE_LIMIT_MESSAGE
    assert int(limited.headers["Retry-After"]) >= 1


def test_rate_limit_can_be_disabled(zero_rate_limit) -> None:
    client = _client()
    for _ in range(35):
        assert _post_advice(client).status_code == 200


def _post_with_forwarded_for(client: TestClient, ip: str):
    return client.post(
        "/api/ask",
        json={"question": "Should I buy the ELSS fund?"},
        headers={"x-forwarded-for": ip},
    )


def test_forwarded_for_separates_visitors_when_trusted(monkeypatch) -> None:
    monkeypatch.setenv("TRUST_FORWARDED_FOR", "true")
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "1")
    get_settings.cache_clear()
    try:
        client = _client()
        assert _post_with_forwarded_for(client, "203.0.113.10").status_code == 200
        assert _post_with_forwarded_for(client, "203.0.113.10").status_code == 429
        # A different visitor behind the same proxy gets its own bucket.
        assert _post_with_forwarded_for(client, "203.0.113.11").status_code == 200
    finally:
        get_settings.cache_clear()


def test_forwarded_for_is_ignored_by_default(monkeypatch) -> None:
    monkeypatch.setenv("TRUST_FORWARDED_FOR", "false")
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "1")
    get_settings.cache_clear()
    try:
        client = _client()
        assert _post_with_forwarded_for(client, "203.0.113.10").status_code == 200
        # Spoofing a new header must not create a new bucket by default.
        assert _post_with_forwarded_for(client, "203.0.113.11").status_code == 429
    finally:
        get_settings.cache_clear()


def test_oversized_body_is_rejected_before_parsing() -> None:
    client = _client()
    body = b'{"question": "' + b"x" * (MAX_BODY_BYTES + 1) + b'"}'
    response = client.post(
        "/api/ask", content=body, headers={"content-type": "application/json"}
    )
    assert response.status_code == 413
    assert response.json()["detail"] == TOO_LARGE_MESSAGE


def test_non_json_body_is_rejected() -> None:
    client = _client()
    response = client.post(
        "/api/ask", content=b"\x00\x01binary", headers={"content-type": "text/plain"}
    )
    assert response.status_code == 415
    assert "JSON" in response.json()["detail"]


def test_json_with_charset_is_accepted() -> None:
    client = _client()
    response = client.post(
        "/api/ask",
        content='{"question": "Should I buy the ELSS fund?"}'.encode(),
        headers={"content-type": "application/json; charset=utf-8"},
    )
    assert response.status_code == 200
    assert response.json()["refused"] is True


def test_logs_never_contain_questions_or_pii(caplog: pytest.LogCaptureFixture) -> None:
    client = _client()
    pan = "ABCDE1234F"
    email = "manas.pinglikar@example.com"
    question = f"My PAN is {pan} and my email is {email}."

    caplog.set_level(logging.INFO)
    response = client.post("/api/ask", json={"question": question})

    assert response.status_code == 400
    assert pan not in response.text
    assert email not in response.text
    assert question not in caplog.text
    assert pan not in caplog.text
    assert email not in caplog.text
    assert "status=pii_rejected" in caplog.text


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_env_file_stays_ignored_and_untracked() -> None:
    gitignore = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert ".env" in gitignore.splitlines()
    assert "!.env.example" in gitignore

    if _git("rev-parse", "--is-inside-work-tree").returncode != 0:
        pytest.skip("not a git checkout")
    assert _git("check-ignore", "-q", ".env").returncode == 0
    assert _git("ls-files", "--error-unmatch", ".env").returncode != 0


def test_project_root_points_at_the_repository() -> None:
    assert (PROJECT_ROOT / "backend" / "app.py").is_file()
    assert (PROJECT_ROOT / "Public" / "index.html").is_file()
