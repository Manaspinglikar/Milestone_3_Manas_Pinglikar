"""Deployment configuration tests for the Vercel + Render split.

Vercel serves the static UI and a small Node proxy; Render hosts the Python
backend. These tests keep the two halves from drifting apart.
"""

from __future__ import annotations

import json

from backend.config import PROJECT_ROOT


def test_vercel_serves_the_frontend_and_proxies_known_routes() -> None:
    config = json.loads((PROJECT_ROOT / "vercel.json").read_text(encoding="utf-8"))

    assert config["framework"] is None
    assert config["outputDirectory"] == "Public"
    assert "api/proxy.js" in config["functions"]
    assert config["functions"]["api/proxy.js"]["maxDuration"] >= 60

    rewrites = {
        item["source"]: item["destination"] for item in config["rewrites"]
    }
    for endpoint in ("ask", "examples", "schemes", "health"):
        assert rewrites[f"/api/{endpoint}"] == f"/api/proxy?path={endpoint}"

    # The proxy must not become an open relay.
    assert all(source.startswith("/api/") for source in rewrites)


def test_vercel_proxy_is_allowlisted_and_configured_by_env() -> None:
    script = (PROJECT_ROOT / "api" / "proxy.js").read_text(encoding="utf-8")

    for endpoint in ("ask", "examples", "schemes", "health"):
        assert f'"{endpoint}"' in script
    assert "BACKEND_URL" in script
    assert "MAX_BODY_BYTES" in script
    assert "16 * 1024" in script
    assert "x-forwarded-for" in script
    assert "cache-control" in script

    # The question or credentials must never be logged by the proxy.
    assert "console.log" not in script
    assert "GROK_API_KEY" not in script


def test_vercel_upload_excludes_backend_and_secrets() -> None:
    ignore = (PROJECT_ROOT / ".vercelignore").read_text(encoding="utf-8")
    entries = {line.strip() for line in ignore.splitlines() if line.strip()}
    entries.discard("")

    for entry in (
        ".env",
        ".env.*",
        "backend/",
        "Data/",
        "tests/",
        "requirements.txt",
        "pyproject.toml",
    ):
        assert entry in entries

    # The UI and the proxy must still be uploaded.
    assert "Public/" not in entries
    assert "api/" not in entries


def test_frontend_uses_same_origin_so_the_vercel_proxy_applies() -> None:
    config = (PROJECT_ROOT / "Public" / "config.js").read_text(encoding="utf-8")
    assert "apiBase" in config
    assert 'apiBase: ""' in config


def test_render_blueprint_matches_the_local_start_command() -> None:
    blueprint = (PROJECT_ROOT / "render.yaml").read_text(encoding="utf-8")

    assert "runtime: python" in blueprint
    assert "download.pytorch.org/whl/cpu" in blueprint
    assert "pip install -r requirements.txt" in blueprint
    assert "python -m backend.ingest --all" in blueprint
    assert "uvicorn backend.app:app --host 0.0.0.0 --port $PORT" in blueprint
    assert "healthCheckPath: /api/health" in blueprint
    assert "TRUST_FORWARDED_FOR" in blueprint
    assert "sync: false" in blueprint
