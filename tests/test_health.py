"""Phase 4 smoke test: the liveness probe reports real store counts."""

from fastapi.testclient import TestClient

from backend.app import app


def test_health_returns_ok_and_integer_counts() -> None:
    client = TestClient(app)
    response = client.get("/api/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert isinstance(payload["corpus_size"], int)
    assert isinstance(payload["chunks"], int)
    assert payload["corpus_size"] >= 0
    assert payload["chunks"] >= 0
