"""Phase 1 gate: corpus, settings and approved-URL invariants."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.config import (
    DEFAULT_LLM_MODEL,
    PROJECT_ROOT,
    MissingAPIKeyError,
    Settings,
    get_settings,
)
from backend.corpus import (
    APPROVED_SCHEMES,
    APPROVED_URLS,
    SCHEMES_BY_ID,
    URL_TO_SCHEME,
    find_scheme,
)

# Copied verbatim from PRD §4 so a typo in corpus.py fails the build.
PRD_SCHEMES = {
    "mosl_nifty500": (
        "Motilal Oswal Nifty 500 Index Fund Direct Growth",
        "https://groww.in/mutual-funds/motilal-oswal-nifty-500-index-fund-direct-growth",
    ),
    "mosl_midsmall_fin": (
        "Motilal Oswal Nifty MidSmall Financial Services Index Fund Direct Growth",
        "https://groww.in/mutual-funds/"
        "motilal-oswal-nifty-midsmall-financial-services-index-fund-direct-growth",
    ),
    "mosl_flexi": (
        "Motilal Oswal Flexi Cap Fund Direct Growth",
        "https://groww.in/mutual-funds/"
        "motilal-oswal-most-focused-multicap-35-fund-direct-growth",
    ),
    "mosl_elss": (
        "Motilal Oswal ELSS Tax Saver Fund Direct Growth",
        "https://groww.in/mutual-funds/"
        "motilal-oswal-most-focused-long-term-fund-direct-growth",
    ),
    "mosl_largemid": (
        "Motilal Oswal Large and Midcap Fund Direct Growth",
        "https://groww.in/mutual-funds/"
        "motilal-oswal-large-and-midcap-fund-direct-growth",
    ),
}


def test_exactly_five_approved_schemes() -> None:
    assert len(APPROVED_SCHEMES) == 5


def test_scheme_ids_names_and_urls_match_prd() -> None:
    assert {scheme.scheme_id for scheme in APPROVED_SCHEMES} == set(PRD_SCHEMES)
    for scheme in APPROVED_SCHEMES:
        name, url = PRD_SCHEMES[scheme.scheme_id]
        assert scheme.scheme_name == name
        assert scheme.url == url


def test_ids_and_urls_are_unique() -> None:
    ids = [scheme.scheme_id for scheme in APPROVED_SCHEMES]
    urls = [scheme.url for scheme in APPROVED_SCHEMES]
    assert len(set(ids)) == len(ids)
    assert len(set(urls)) == len(urls)


def test_approvals_are_derived_from_schemes() -> None:
    assert APPROVED_URLS == frozenset(PRD_SCHEMES[s][1] for s in PRD_SCHEMES)
    assert set(SCHEMES_BY_ID) == set(PRD_SCHEMES)
    assert set(URL_TO_SCHEME) == set(APPROVED_URLS)
    assert all(scheme.url.startswith("https://groww.in/") for scheme in APPROVED_SCHEMES)


def test_find_scheme_matches_aliases_and_full_names() -> None:
    assert find_scheme("What is the ELSS lock-in?").scheme_id == "mosl_elss"
    assert find_scheme("expense ratio of the flexi cap fund").scheme_id == "mosl_flexi"
    assert find_scheme("Nifty 500 index fund exit load").scheme_id == "mosl_nifty500"
    assert find_scheme("Large and Midcap benchmark").scheme_id == "mosl_largemid"
    assert find_scheme("midsmall financial expense ratio").scheme_id == "mosl_midsmall_fin"
    assert find_scheme("what is the expense ratio?") is None


def test_settings_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("LLM_MODEL", "EMBED_MODEL", "TOP_K", "TOP_N", "SIM_FLOOR"):
        monkeypatch.delenv(key, raising=False)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.llm_model == DEFAULT_LLM_MODEL == "qwen/qwen3.8-27b"
    assert settings.embed_model == "all-MiniLM-L6-v2"
    assert settings.collection_name == "mf_faq_chunks"
    assert settings.top_k == 6
    assert settings.top_n == 3
    assert settings.sim_floor == pytest.approx(0.30)
    assert settings.max_answer_sentences == 3
    assert settings.chroma_dir == PROJECT_ROOT / "Data" / "chroma"
    assert settings.grok_base_url == "https://api.groq.com/openai/v1"
    assert settings.approved_urls == APPROVED_URLS
    assert len(settings.approved_schemes) == 5


def test_settings_read_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROK_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL", "test/model")
    monkeypatch.setenv("TOP_K", "8")
    monkeypatch.setenv("TOP_N", "4")
    monkeypatch.setenv("CHROMA_PATH", "C:/tmp/chroma")

    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    assert settings.require_grok_api_key() == "test-key"
    assert settings.llm_model == "test/model"
    assert settings.top_k == 8
    assert settings.top_n == 4
    assert settings.chroma_dir.parts[-2:] == ("tmp", "chroma")


def test_missing_api_key_fails_only_when_requested(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GROK_API_KEY", raising=False)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]

    # Import/instantiation is fine without a key (health checks must work).
    assert settings.grok_api_key is None
    with pytest.raises(MissingAPIKeyError):
        settings.require_grok_api_key()


def test_blank_api_key_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROK_API_KEY", "   ")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    with pytest.raises(MissingAPIKeyError):
        settings.require_grok_api_key()


def test_top_n_cannot_exceed_top_k(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TOP_K", "2")
    monkeypatch.setenv("TOP_N", "3")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_get_settings_is_cached() -> None:
    assert get_settings() is get_settings()
