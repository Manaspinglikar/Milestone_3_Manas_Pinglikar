"""Shared test fixtures.

The rate limiter is process-global by design (a single demo process). Tests run
many requests against one ``TestClient`` address, so each test starts and ends
with a clean window.
"""

from __future__ import annotations

import pytest

from backend.rate_limit import limiter


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--live",
        action="store_true",
        default=False,
        help="Run the golden set against the real Groq model and persisted corpus.",
    )


@pytest.fixture(autouse=True)
def reset_rate_limiter():
    limiter.reset()
    yield
    limiter.reset()
