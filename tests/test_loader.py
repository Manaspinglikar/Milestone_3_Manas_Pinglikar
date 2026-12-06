"""Phase 2 gate: loader extraction, schema assertions and caching."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from backend.corpus import APPROVED_SCHEMES
from backend.rag import loader
from backend.schemas import DocumentRecord

FIXTURE = Path(__file__).parent / "fixtures" / "elss_page.html"
ELSS = next(s for s in APPROVED_SCHEMES if s.scheme_id == "mosl_elss")
FIXED_NOW = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def html() -> str:
    return FIXTURE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def parsed(html: str) -> loader.ParsedPage:
    return loader.parse(html, ELSS, FIXED_NOW)


def _by_name(parsed: loader.ParsedPage) -> dict[str, str]:
    return {section.section: section.text for section in parsed.sections}


# ---------------------------------------------------------------------------
# Fetch guard
# ---------------------------------------------------------------------------


def test_fetch_rejects_unapproved_url() -> None:
    with pytest.raises(loader.LoaderError, match="unapproved"):
        loader.fetch("https://example.com/mutual-funds/not-approved")


def test_clean_strips_scripts_nav_and_footer() -> None:
    html = """
    <html><body>
      <nav>Site navigation</nav>
      <script>window.secret = true;</script>
      <div>Expense ratio</div><div>0.90%</div>
      <footer>Footer junk</footer>
    </body></html>
    """
    text = loader.clean(html)
    assert "Expense ratio" in text
    assert "0.90%" in text
    assert "Site navigation" not in text
    assert "window.secret" not in text
    assert "Footer junk" not in text


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


def test_sections_are_unique_and_include_all_faq_intents(
    parsed: loader.ParsedPage,
) -> None:
    names = [section.section for section in parsed.sections]
    assert len(names) == len(set(names))
    for expected in (
        "Overview",
        "Expense ratio",
        "Minimum SIP",
        "Exit load",
        "Lock-in",
        "Riskometer",
        "Benchmark",
        "Fund management",
        "About the scheme",
        "Fund house",
    ):
        assert expected in names


def test_headline_metrics(parsed: loader.ParsedPage) -> None:
    sections = _by_name(parsed)
    assert "0.90%" in sections["Expense ratio"]
    assert "₹500" in sections["Minimum SIP"]
    assert "Very High Risk" in sections["Riskometer"]
    assert "3Y Lock-in" in sections["Lock-in"]
    assert sections["Benchmark"] == "NIFTY 500 Total Return Index"


def test_exit_load_section(parsed: loader.ParsedPage) -> None:
    text = _by_name(parsed)["Exit load"]
    assert "Exit load" in text
    assert "Nil" in text
    assert "0.005%" in text


def test_fund_management_keeps_managers_and_drops_fund_lists(
    parsed: loader.ParsedPage,
) -> None:
    text = _by_name(parsed)["Fund management"]
    assert "Ajay Khandelwal" in text
    assert "Canara Robeco" in text
    # The "Also manages these schemes" tail must not pollute the chunk.
    assert "Motilal Oswal Midcap Fund Direct Growth" not in text
    assert "Motilal Oswal Flexi Cap Fund Direct Growth" not in text


def test_about_and_fund_house(parsed: loader.ParsedPage) -> None:
    sections = _by_name(parsed)
    assert "long-term capital appreciation" in sections["About the scheme"]
    assert "Motilal Oswal Mutual Fund" in sections["Fund house"]
    assert "#19 in India" in sections["Fund house"]


def test_fund_house_excludes_contact_pii(parsed: loader.ParsedPage) -> None:
    text = _by_name(parsed)["Fund house"]
    assert "022-39804238" not in text
    assert "funds@example.com" not in text
    assert "Mumbai 400025" not in text
    assert "Phone" not in text


def test_overview_excludes_return_widgets(parsed: loader.ParsedPage) -> None:
    overview = _by_name(parsed)["Overview"]
    assert "All" not in overview.splitlines()
    assert "Return calculator" not in overview
    assert "annualised" not in overview.lower()


def test_sections_exclude_ui_noise(parsed: loader.ParsedPage) -> None:
    sections = _by_name(parsed)
    assert "View details" not in sections["Fund management"]
    assert "from July 1st 2020" not in sections["Exit load"]


def test_parse_ignores_site_chrome(parsed: loader.ParsedPage) -> None:
    overview = _by_name(parsed)["Overview"]
    assert "Invest in Stocks" not in overview
    assert "footer junk" not in overview


def test_source_date_uses_nav_date(parsed: loader.ParsedPage) -> None:
    assert parsed.source_updated_at == date(2026, 12, 4)


def test_doc_hash_is_sha256(parsed: loader.ParsedPage) -> None:
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", parsed.doc_hash)


def test_hash_is_deterministic(html: str) -> None:
    assert loader.parse(html, ELSS, FIXED_NOW).doc_hash == loader.parse(
        html, ELSS, FIXED_NOW
    ).doc_hash


# ---------------------------------------------------------------------------
# Schema assertions (fail loudly)
# ---------------------------------------------------------------------------


def _page(body: str, h1: str = ELSS.scheme_name, pad: int = 0) -> str:
    filler = "".join(
        f"<div>Filler sentence number {index} for page length checks.</div>"
        for index in range(pad)
    )
    return f"<html><body><h1>{h1}</h1>{body}{filler}</body></html>"


def test_missing_scheme_heading_fails() -> None:
    with pytest.raises(loader.SchemaAssertionError, match="No <h1>"):
        loader.parse(_page("<div>Expense ratio</div><div>0.9%</div>", h1="Other Fund"), ELSS)


def test_too_short_page_fails() -> None:
    with pytest.raises(loader.SchemaAssertionError, match="length"):
        loader.parse(
            _page("<h3>Expense ratio</h3><div>0.9%</div><h3>Exit load</h3><div>Nil</div>"),
            ELSS,
        )


def test_too_few_intent_sections_fails() -> None:
    body = """
      <h3>Expense ratio</h3><div>0.90%</div>
      <h3>Exit load</h3><div>Nil</div>
    """
    with pytest.raises(loader.SchemaAssertionError, match="intent sections"):
        loader.parse(_page(body, pad=40), ELSS)


# ---------------------------------------------------------------------------
# Caching
# ---------------------------------------------------------------------------


def test_load_scheme_writes_document_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, html: str
) -> None:
    monkeypatch.setattr(loader, "fetch", lambda url, client=None: html)
    result = loader.load_scheme(ELSS, raw_dir=tmp_path, fetched_at=FIXED_NOW)

    assert result.status == "written"
    assert result.path == tmp_path / "mosl_elss.json"

    raw = json.loads(result.path.read_text(encoding="utf-8"))
    record = DocumentRecord.model_validate(raw)
    assert record.scheme_id == ELSS.scheme_id
    assert record.source_url == ELSS.url
    assert record.source_updated_at == date(2026, 12, 4)
    assert record.doc_hash == result.record.doc_hash
    assert record.sections


def test_load_scheme_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, html: str
) -> None:
    monkeypatch.setattr(loader, "fetch", lambda url, client=None: html)

    first = loader.load_scheme(ELSS, raw_dir=tmp_path, fetched_at=FIXED_NOW)
    original_bytes = first.path.read_bytes()

    second = loader.load_scheme(
        ELSS, raw_dir=tmp_path, fetched_at=FIXED_NOW.replace(hour=11)
    )

    assert second.status == "unchanged"
    assert second.path.read_bytes() == original_bytes  # no rewrite


def test_force_rewrites_even_when_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, html: str
) -> None:
    monkeypatch.setattr(loader, "fetch", lambda url, client=None: html)

    loader.load_scheme(ELSS, raw_dir=tmp_path, fetched_at=FIXED_NOW)
    forced = loader.load_scheme(
        ELSS, raw_dir=tmp_path, fetched_at=FIXED_NOW, force=True
    )

    assert forced.status == "written"
