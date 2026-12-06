"""Phase 0 smoke test: the service boots and answers the liveness probe."""

from fastapi.testclient import TestClient

from backend.app import app


def test_health_returns_ok() -> None:
    client = TestClient(app)
    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "corpus_size": 0, "chunks": 0}
