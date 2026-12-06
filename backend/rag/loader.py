"""Loading stage: fetch, clean, extract and cache approved Groww scheme pages.

Only the five URLs in :mod:`backend.corpus` may be loaded. Each page is parsed
into intent-aligned sections (expense ratio, exit load, minimum SIP, lock-in,
riskometer, benchmark, fund management, ...) and cached as
``Data/raw/<scheme_id>.json`` so ingestion is reproducible and idempotent.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Callable, Literal

import httpx
from bs4 import BeautifulSoup
from bs4.element import Tag

from backend.config import DATA_DIR
from backend.corpus import APPROVED_SCHEMES, APPROVED_URLS, Scheme
from backend.intents import intent_for_section, normalize
from backend.schemas import DocumentRecord, DocumentSection

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
FETCH_TIMEOUT_SECONDS = 15.0
FETCH_ATTEMPTS = 3
MIN_CONTENT_CHARS = 800
MAX_CONTENT_CHARS = 200_000
MIN_INTENT_SECTIONS = 4
RAW_DIR = DATA_DIR / "raw"

# Headings that prove we found the scheme content, not the site chrome.
ANCHOR_LABELS = (
    "Minimum investments",
    "Exit load",
    "Fund management",
    "Fund benchmark",
    "Fund house",
    "About",
)

RISK_PATTERN = re.compile(
    r"\b(Very High|Moderately High|High|Moderate|Moderately Low|Low|Very Low)\s+Risk\b",
    re.IGNORECASE,
)
LOCK_IN_PATTERN = re.compile(
    r"\b(\d+\s*(?:Y|Yr|Year|Years)\s*Lock[-\s]?in)\b", re.IGNORECASE
)
DATE_PATTERN = re.compile(
    r"\b(?:last updated[:\s]*|as of\s+|nav[:\s]+)"
    r"(\d{1,2})\s+([A-Za-z]{3,9})\s+'?(\d{2,4})\b",
    re.IGNORECASE,
)
CHROME_PATTERN = re.compile(
    r"(?:^|[\s_-])(nav|navbar|footer|cookie|consent|breadcrumb|menu)(?:$|[\s_-])",
    re.IGNORECASE,
)
# UI-only labels that carry no scheme facts.
SECTION_NOISE = {"view details", "see all", "also manages these schemes"}
# Fund-house contact fields; excluded so the corpus never carries PII.
PRIVATE_FIELDS = {"phone", "e-mail", "email", "address"}


def _is_about_heading(line: str) -> bool:
    heading = normalize(line)
    return heading == "about" or heading.startswith("about ")


class LoaderError(RuntimeError):
    """A page could not be fetched or is not an approved source."""


class SchemaAssertionError(LoaderError):
    """A fetched page did not look like the expected scheme page."""


@dataclass(frozen=True, slots=True)
class ParsedPage:
    lines: list[str]
    sections: list[DocumentSection]
    source_updated_at: date
    doc_hash: str


@dataclass(frozen=True, slots=True)
class LoadResult:
    scheme_id: str
    status: Literal["written", "unchanged"]
    path: Path
    record: DocumentRecord


# ---------------------------------------------------------------------------
# Fetch
# ---------------------------------------------------------------------------


def fetch(url: str, client: httpx.Client | None = None) -> str:
    """Fetch an approved URL with retries. Rejects any other domain up front."""
    if url not in APPROVED_URLS:
        raise LoaderError(f"Refusing to load unapproved URL: {url}")

    owns_client = client is None
    if client is None:
        client = httpx.Client(
            headers={
                "User-Agent": USER_AGENT,
                "Accept-Language": "en-IN,en;q=0.9",
                "Accept": "text/html,application/xhtml+xml",
            },
            follow_redirects=True,
            timeout=FETCH_TIMEOUT_SECONDS,
        )

    try:
        last_error: object | None = None
        for attempt in range(FETCH_ATTEMPTS):
            try:
                response = client.get(url)
                if response.status_code == 200:
                    return response.text
                last_error = LoaderError(
                    f"HTTP {response.status_code} while loading {url}"
                )
                if response.status_code == 404:
                    break
            except httpx.HTTPError as exc:  # network error, timeout, ...
                last_error = exc
            if attempt + 1 < FETCH_ATTEMPTS:
                time.sleep(2**attempt)
        raise LoaderError(f"Failed to load {url}: {last_error}")
    finally:
        if owns_client:
            client.close()


# ---------------------------------------------------------------------------
# Clean and locate the scheme content
# ---------------------------------------------------------------------------


def _soup(html: str) -> BeautifulSoup:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(
        ["script", "style", "noscript", "svg", "iframe", "template", "nav", "footer"]
    ):
        tag.decompose()
    for tag in soup.find_all(True):  # strip site chrome if we fall back to body
        attrs = getattr(tag, "attrs", None) or {}
        ident = " ".join(attrs.get("class") or []) + " " + (attrs.get("id") or "")
        if CHROME_PATTERN.search(ident):
            tag.decompose()
    return soup


def clean(html: str) -> str:
    """Visible text with scripts, styles, navigation, footer and chrome removed."""
    soup = _soup(html)
    root = soup.body or soup
    return "\n".join(visible_lines(root))


def content_root(soup: BeautifulSoup, scheme_name: str) -> Tag:
    """Deepest ancestor of the scheme ``<h1>`` that holds the scheme content.

    Walking up from the heading avoids Groww's site-wide nav/footer without
    depending on brittle CSS class names.
    """
    needle = normalize(scheme_name)
    heading = None
    for tag in soup.find_all("h1"):
        if needle in normalize(tag.get_text(" ", strip=True)):
            heading = tag
            break
    if heading is None:
        raise SchemaAssertionError(
            f"No <h1> naming the scheme ({scheme_name!r}) was found"
        )

    for ancestor in heading.parents:
        if not isinstance(ancestor, Tag) or ancestor.name in {"body", "html"}:
            break
        text = ancestor.get_text(" ", strip=True)
        if len(text) < 500:
            continue
        hits = sum(1 for label in ANCHOR_LABELS if normalize(label) in normalize(text))
        if hits >= MIN_INTENT_SECTIONS:
            return ancestor

    if soup.body is not None:
        return soup.body
    raise SchemaAssertionError("Page has no body")


def _clean_line(line: str) -> str:
    return " ".join(line.split())


def visible_lines(root: Tag) -> list[str]:
    """Text lines in document order, with consecutive duplicates collapsed."""
    lines: list[str] = []
    for raw in root.get_text("\n", strip=True).splitlines():
        line = _clean_line(raw)
        if line and (not lines or lines[-1] != line):
            lines.append(line)
    return lines


def _index(lines: list[str], label: str, start: int = 0) -> int | None:
    target = normalize(label)
    for position in range(start, len(lines)):
        if normalize(lines[position]) == target:
            return position
    return None


def _block(
    lines: list[str],
    start_label: str,
    *,
    start_predicate: Callable[[str], bool] | None = None,
    stop_labels: tuple[str, ...] = (),
    stop_predicate: Callable[[str], bool] | None = None,
) -> list[str]:
    """Return the lines from the start heading up to (excluding) the next stop."""
    start = None
    if start_predicate is not None:
        for position, line in enumerate(lines):
            if start_predicate(line):
                start = position
                break
    else:
        start = _index(lines, start_label)
    if start is None:
        return []

    stops = {normalize(label) for label in stop_labels}
    end = len(lines)
    for position in range(start + 1, len(lines)):
        line = lines[position]
        if normalize(line) in stops or (stop_predicate and stop_predicate(line)):
            end = position
            break
    return lines[start:end]


# ---------------------------------------------------------------------------
# Extract sections
# ---------------------------------------------------------------------------


def _prune_manager_blocks(block: list[str]) -> list[str]:
    """Drop the long "Also manages these schemes" lists, keep manager facts."""
    pruned: list[str] = []
    skipping = False
    for line in block:
        if normalize(line) == "also manages these schemes":
            skipping = True
            continue
        if skipping:
            if re.fullmatch(r"[A-Z]{2}", line):
                skipping = False
            else:
                continue
        pruned.append(line)
    return pruned


def _is_performance_noise(line: str) -> bool:
    """Header returns/widget labels that must not enter the facts-only corpus."""
    text = line.strip()
    if not text:
        return True
    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?%?", text):
        return True
    if text == "%":
        return True
    if re.fullmatch(r"\d+\s*[dmy]", text, re.IGNORECASE):
        return True
    if normalize(text) in {"all", "max", "since inception"}:
        return True
    return "annualised" in normalize(text)


def _is_section_noise(line: str) -> bool:
    """Drop UI labels, duplicated stamp-duty fragments and empty lines."""
    text = line.strip()
    if not text or normalize(text) in SECTION_NOISE:
        return True
    return bool(re.fullmatch(r"from july 1st \d{4}", normalize(text)))


def _trim_private_fields(block: list[str]) -> list[str]:
    """Cut fund-house contact details (phone, e-mail, address) from the block."""
    for position, line in enumerate(block):
        if normalize(line) in PRIVATE_FIELDS:
            return block[:position]
    return block


def _overview_lines(lines: list[str], scheme_name: str) -> list[str]:
    """Compact header facts: category/risk + NAV, SIP, AUM, expense ratio."""
    nav_index = next(
        (i for i, line in enumerate(lines) if normalize(line).startswith("nav")),
        None,
    )
    if nav_index is None:
        header = lines[:12]
        nav_index = len(header)
    else:
        header = lines[:nav_index]

    overview = [
        line
        for line in header
        if line != scheme_name and not _is_performance_noise(line)
    ]
    if nav_index < len(lines) - 1:
        overview.extend((lines[nav_index], lines[nav_index + 1]))
    for label in ("Min. for SIP", "Fund size (AUM)", "Expense ratio"):
        position = _index(lines, label)
        if position is not None and position + 1 < len(lines):
            overview.extend((lines[position], lines[position + 1]))
    # Keep first occurrence only (the header repeats e.g. the category).
    return list(dict.fromkeys(overview))


def _metric(lines: list[str], label: str) -> str | None:
    position = _index(lines, label)
    if position is None or position + 1 >= len(lines):
        return None
    value = lines[position + 1]
    return value or None


def _add(
    sections: list[DocumentSection], name: str, body: list[str] | str
) -> None:
    """Append a section once; body may be a list of lines or a single string."""
    if any(existing.section == name for existing in sections):
        return
    text = body.strip() if isinstance(body, str) else "\n".join(body).strip()
    if text:
        sections.append(DocumentSection(section=name, text=text))


def parse(
    html: str,
    scheme: Scheme,
    fetched_at: datetime | None = None,
) -> ParsedPage:
    """Parse one page into sections plus the metadata needed for caching."""
    fetched_at = fetched_at or datetime.now(timezone.utc)
    soup = _soup(html)
    root = content_root(soup, scheme.scheme_name)
    lines = visible_lines(root)

    # --- schema assertions: fail loudly, never ingest a broken page ---
    joined = "\n".join(lines)
    if normalize(scheme.scheme_name) not in normalize(joined):
        raise SchemaAssertionError(
            f"{scheme.scheme_id}: scheme name missing from page content"
        )
    if not MIN_CONTENT_CHARS <= len(joined) <= MAX_CONTENT_CHARS:
        raise SchemaAssertionError(
            f"{scheme.scheme_id}: cleaned text length {len(joined)} outside "
            f"{MIN_CONTENT_CHARS}..{MAX_CONTENT_CHARS}"
        )

    sections: list[DocumentSection] = []

    # --- Overview: category/risk plus headline metrics (no return widgets) ---
    overview = _overview_lines(lines, scheme.scheme_name)
    _add(sections, "Overview", overview)

    # --- Headline metrics ---
    expense = _metric(lines, "Expense ratio")
    if expense:
        _add(sections, "Expense ratio", f"Expense ratio: {expense}")

    minimum_investments = _block(
        lines, "Minimum investments", stop_labels=("Understand terms",)
    )
    minimum_investments = [
        line for line in minimum_investments if not _is_section_noise(line)
    ]
    if len(minimum_investments) > 1:
        _add(sections, "Minimum SIP", minimum_investments[1:])
    else:
        min_sip = _metric(lines, "Min. for SIP")
        if min_sip:
            _add(sections, "Minimum SIP", f"Minimum SIP: {min_sip}")

    exit_load = _block(
        lines,
        "Exit load, stamp duty and tax",
        stop_labels=("Check past data", "Fund management"),
    )
    tax_index = _index(exit_load, "Tax implication")
    if tax_index is not None:
        exit_load = exit_load[:tax_index]
    exit_load = [line for line in exit_load if not _is_section_noise(line)]
    if len(exit_load) > 1:
        _add(sections, "Exit load", exit_load[1:])

    lock_in = LOCK_IN_PATTERN.search("\n".join(overview))
    if lock_in:
        _add(sections, "Lock-in", _clean_line(lock_in.group(1)))

    risk = RISK_PATTERN.search("\n".join(overview))
    if risk:
        _add(sections, "Riskometer", f"Risk level: {_clean_line(risk.group(0))}")

    benchmark = _block(lines, "Fund benchmark")
    if len(benchmark) > 1:
        _add(sections, "Benchmark", benchmark[1:2])

    management = _block(
        lines,
        "Fund management",
        stop_predicate=_is_about_heading,
    )
    management = _prune_manager_blocks(management)
    management = [line for line in management if not _is_section_noise(line)]
    if len(management) > 1:
        _add(sections, "Fund management", management[1:])

    about = _block(
        lines,
        "About",
        start_predicate=_is_about_heading,
        stop_labels=("Fund benchmark", "Scheme Information Document(SID)"),
        stop_predicate=_is_about_heading,
    )
    about = [
        line
        for line in about
        if not _is_section_noise(line) and line not in {scheme.scheme_name, ";"}
    ]
    if len(about) > 1:
        _add(sections, "About the scheme", about[1:])

    fund_house = _block(
        lines,
        "Fund house",
        stop_labels=("Home", "Contact Us", "Download the App"),
    )
    fund_house = _trim_private_fields(fund_house)
    fund_house = [line for line in fund_house if not _is_section_noise(line)]
    if len(fund_house) > 1:
        _add(sections, "Fund house", fund_house[1:])

    intent_sections = {
        intent
        for section in sections
        if (intent := intent_for_section(section.section)) is not None
    }
    if len(intent_sections) < MIN_INTENT_SECTIONS:
        raise SchemaAssertionError(
            f"{scheme.scheme_id}: only {len(intent_sections)} intent sections "
            f"found ({sorted(intent_sections)}); expected >= {MIN_INTENT_SECTIONS}"
        )

    return ParsedPage(
        lines=lines,
        sections=sections,
        source_updated_at=source_date_from_lines(lines, fetched_at.date()),
        doc_hash=content_hash(lines),
    )


def extract(html: str, scheme: Scheme) -> list[DocumentSection]:
    """Convenience wrapper returning only the parsed sections."""
    return parse(html, scheme).sections


# ---------------------------------------------------------------------------
# Dates and hashing
# ---------------------------------------------------------------------------


def source_date_from_lines(lines: list[str], fallback: date) -> date:
    """Use the page's latest data date (e.g. the NAV date) when available."""
    text = " ".join(lines)
    for match in DATE_PATTERN.finditer(text):
        day, month, year = match.groups()
        year_number = int(year)
        if year_number < 100:
            year_number += 2000
        for fmt in ("%d %b %Y", "%d %B %Y"):
            try:
                parsed = datetime.strptime(
                    f"{int(day)} {month.title()} {year_number}", fmt
                ).date()
            except ValueError:
                continue
            if 2000 <= parsed.year <= 2100:
                return parsed
    return fallback


def content_hash(lines: list[str]) -> str:
    digest = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------


def _record_for(
    scheme: Scheme,
    parsed: ParsedPage,
    fetched_at: datetime,
) -> DocumentRecord:
    return DocumentRecord(
        scheme_id=scheme.scheme_id,
        scheme_name=scheme.scheme_name,
        source_url=scheme.url,
        fetched_at=fetched_at,
        source_updated_at=parsed.source_updated_at,
        doc_hash=parsed.doc_hash,
        sections=parsed.sections,
    )


def _unchanged(path: Path, record: DocumentRecord) -> bool:
    try:
        existing = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (
        existing.get("doc_hash") == record.doc_hash
        and existing.get("source_updated_at") == record.source_updated_at.isoformat()
        and existing.get("scheme_id") == record.scheme_id
    )


def load_scheme(
    scheme: Scheme,
    *,
    raw_dir: Path = RAW_DIR,
    client: httpx.Client | None = None,
    force: bool = False,
    fetched_at: datetime | None = None,
) -> LoadResult:
    """Fetch, parse and cache one scheme. Skips the write when nothing changed."""
    fetched_at = (fetched_at or datetime.now(timezone.utc)).replace(microsecond=0)
    html = fetch(scheme.url, client=client)
    parsed = parse(html, scheme, fetched_at)
    record = _record_for(scheme, parsed, fetched_at)

    raw_dir.mkdir(parents=True, exist_ok=True)
    path = raw_dir / f"{scheme.scheme_id}.json"

    if not force and path.exists() and _unchanged(path, record):
        return LoadResult(
            scheme_id=scheme.scheme_id, status="unchanged", path=path, record=record
        )

    path.write_text(record.model_dump_json(indent=2), encoding="utf-8")
    return LoadResult(
        scheme_id=scheme.scheme_id, status="written", path=path, record=record
    )


def load_all(
    *,
    raw_dir: Path = RAW_DIR,
    client: httpx.Client | None = None,
    force: bool = False,
) -> list[LoadResult]:
    """Load every approved scheme; raise if any page fails (no partial corpus)."""
    results: list[LoadResult] = []
    failures: list[str] = []

    for scheme in APPROVED_SCHEMES:
        try:
            results.append(
                load_scheme(scheme, raw_dir=raw_dir, client=client, force=force)
            )
        except LoaderError as exc:
            failures.append(f"{scheme.scheme_id}: {exc}")

    if failures:
        raise LoaderError(
            "Ingestion aborted; fix these pages before continuing:\n  "
            + "\n  ".join(failures)
        )
    return results
