"""Phase 8 smoke tests for the static chat UI served by FastAPI."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app import app

client = TestClient(app)


def test_root_serves_the_chat_page() -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    body = response.text
    assert "Mutual fund FAQ" in body
    assert "Facts-only. No investment advice." in body
    assert 'id="examples"' in body
    assert 'id="ask-form"' in body
    assert 'aria-live="polite"' in body
    assert "app.js" in body


def test_static_assets_are_reachable() -> None:
    for path, marker in [
        ("/config.js", "MF_FAQ_CONFIG"),
        ("/app.js", "/api/ask"),
        ("/styles.css", "--surface"),
    ]:
        response = client.get(path)
        assert response.status_code == 200, path
        assert marker in response.text, path


def test_frontend_uses_citations_and_escapes_text() -> None:
    script = client.get("/app.js").text
    assert "/api/examples" in script
    assert "/api/schemes" in script
    assert 'rel = "noopener noreferrer"' in script
    assert "Last updated from sources:" in script
    assert "status === 429" in script
    # Server text must never be injected as markup.
    assert ".innerHTML" not in script


def test_static_mount_does_not_shadow_api_routes() -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
