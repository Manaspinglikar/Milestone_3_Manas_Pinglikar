"""Phase 3 gate: heading-aware splitting, atomics, overlap and metadata."""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from backend.corpus import APPROVED_SCHEMES
from backend.rag import chunker, loader
from backend.schemas import ChunkRecord, DocumentRecord, DocumentSection

FIXTURE = Path(__file__).parent / "fixtures" / "elss_page.html"
ELSS = next(scheme for scheme in APPROVED_SCHEMES if scheme.scheme_id == "mosl_elss")
FIXED_NOW = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)
HASH = "sha256:" + "0" * 64


def _record(scheme, sections: list[tuple[str, str]]) -> DocumentRecord:
    return DocumentRecord(
        scheme_id=scheme.scheme_id,
        scheme_name=scheme.scheme_name,
        source_url=scheme.url,
        fetched_at=FIXED_NOW,
        source_updated_at=date(2026, 12, 4),
        doc_hash=HASH,
        sections=[
            DocumentSection(section=name, text=text) for name, text in sections
        ],
    )


@pytest.fixture(scope="module")
def elss_record() -> DocumentRecord:
    html = FIXTURE.read_text(encoding="utf-8")
    parsed = loader.parse(html, ELSS, FIXED_NOW)
    return DocumentRecord(
        scheme_id=ELSS.scheme_id,
        scheme_name=ELSS.scheme_name,
        source_url=ELSS.url,
        fetched_at=FIXED_NOW,
        source_updated_at=parsed.source_updated_at,
        doc_hash=parsed.doc_hash,
        sections=parsed.sections,
    )


@pytest.fixture(scope="module")
def elss_chunks(elss_record: DocumentRecord) -> list[ChunkRecord]:
    return chunker.chunk_document(elss_record)


# ---------------------------------------------------------------------------
# Real document: one chunk per section, complete metadata
# ---------------------------------------------------------------------------


def test_one_chunk_per_section_in_canonical_order(
    elss_record: DocumentRecord, elss_chunks: list[ChunkRecord]
) -> None:
    assert len(elss_chunks) == len(elss_record.sections) == 10
    assert [chunk.section for chunk in elss_chunks] == [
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
    ]


def test_every_chunk_has_the_full_metadata_contract(
    elss_record: DocumentRecord, elss_chunks: list[ChunkRecord]
) -> None:
    for chunk in elss_chunks:
        assert chunk.scheme_id == elss_record.scheme_id
        assert chunk.scheme_name == elss_record.scheme_name
        assert chunk.source_url == elss_record.source_url
        assert chunk.source_updated_at == elss_record.source_updated_at
        assert re.fullmatch(r"mosl_elss::[a-z0-9-]+::\d{3}", chunk.chunk_id)
        assert chunk.text.startswith(
            f"{elss_record.scheme_name} — {chunk.section}\n"
        )


def test_facts_survive_chunking(elss_chunks: list[ChunkRecord]) -> None:
    by_section = {chunk.section: chunk.text for chunk in elss_chunks}
    assert "0.90%" in by_section["Expense ratio"]
    assert "₹500" in by_section["Minimum SIP"]
    assert "Nil" in by_section["Exit load"]
    assert "3Y Lock-in" in by_section["Lock-in"]
    assert "Very High Risk" in by_section["Riskometer"]
    assert "NIFTY 500" in by_section["Benchmark"]
    assert "Ajay Khandelwal" in by_section["Fund management"]


def test_chunking_is_deterministic(
    elss_record: DocumentRecord, elss_chunks: list[ChunkRecord]
) -> None:
    again = chunker.chunk_document(elss_record)
    assert [chunk.model_dump() for chunk in again] == [
        chunk.model_dump() for chunk in elss_chunks
    ]


def test_chunk_ids_are_unique_across_all_five_schemes() -> None:
    ids: list[str] = []
    for scheme in APPROVED_SCHEMES:
        doc = _record(
            scheme,
            [
                ("Overview", f"{scheme.scheme_name} overview facts."),
                ("Exit load", "Exit load: 1% if redeemed within 365 days."),
            ],
        )
        ids.extend(chunk.chunk_id for chunk in chunker.chunk_document(doc))
    assert len(ids) == len(set(ids)) == 10


def test_split_sections_orders_unknown_headings_last() -> None:
    doc = _record(
        ELSS,
        [
            ("Fund house", "Motilal Oswal Mutual Fund"),
            ("Overview", "Equity"),
            ("Custom note", "Not a canonical heading"),
            ("Exit load", "Exit load: Nil"),
        ],
    )
    sections = [section.section for section in chunker.split_sections(doc)]
    assert sections == ["Overview", "Exit load", "Fund house", "Custom note"]


# ---------------------------------------------------------------------------
# Atomic blocks: label/value pairs are never broken
# ---------------------------------------------------------------------------


def test_inline_label_value_is_one_atomic_block() -> None:
    line = "Exit load: 1% if redeemed within 365 days."
    assert chunker.atomic_blocks(line) == [line]


def test_label_and_value_on_separate_lines_stay_together() -> None:
    assert chunker.atomic_blocks("Exit load\nNil") == ["Exit load\nNil"]


def test_long_inline_pairs_are_never_split_mid_pair() -> None:
    pairs = [f"Metric {index:02d}: value-{index:02d} percent" for index in range(120)]
    chunks = chunker.recursive_split("\n".join(pairs))
    assert len(chunks) > 1

    for chunk in chunks:
        for line in chunk.splitlines():
            if line.startswith("Metric "):
                assert re.fullmatch(r"Metric \d+: value-\d+ percent", line)


def test_oversized_single_line_is_hard_split_under_the_cap() -> None:
    chunks = chunker.recursive_split("x" * 5000)
    assert len(chunks) > 1
    assert all(
        chunker.estimate_tokens(chunk) <= chunker.MAX_TOKENS for chunk in chunks
    )


# ---------------------------------------------------------------------------
# Recursive split: size and overlap
# ---------------------------------------------------------------------------


def test_long_section_splits_with_overlap_and_size_caps() -> None:
    sentences = [
        f"Sentence {index} states a factual detail about the scheme and its rules."
        for index in range(200)
    ]
    chunks = chunker.recursive_split(" ".join(sentences))

    assert len(chunks) > 2
    assert all(
        chunker.estimate_tokens(chunk) <= chunker.MAX_TOKENS for chunk in chunks
    )
    for previous, following in zip(chunks, chunks[1:]):
        assert previous[-chunker.OVERLAP_PROBE_CHARS :] in following


def test_small_section_is_returned_whole() -> None:
    text = "Exit load: Nil"
    assert chunker.recursive_split(text) == [text]


def test_merge_small_folds_into_preceding_chunk() -> None:
    big = "a" * 1000
    merged = chunker.merge_small([big, "tiny"], min_tokens=100, max_chars=2000)
    assert merged == [f"{big}\ntiny"]


def test_merge_small_keeps_chunk_when_it_would_overflow() -> None:
    big = "a" * 1900
    chunks = [big, "tiny"]
    assert chunker.merge_small(chunks, min_tokens=100, max_chars=1900) == chunks


def test_empty_section_fails_loudly() -> None:
    doc = _record(ELSS, [("Exit load", "placeholder")])
    empty = DocumentSection.model_construct(section="Empty", text="   ")
    with pytest.raises(chunker.ChunkingError, match="empty"):
        chunker.chunk_section(doc, empty)


def test_section_slug_is_stable() -> None:
    assert chunker.section_slug("About the scheme") == "about-the-scheme"
    assert chunker.section_slug("Exit Load") == "exit-load"
    assert chunker.section_slug(" Fund house ") == "fund-house"


# ---------------------------------------------------------------------------
# Stats and cache
# ---------------------------------------------------------------------------


def test_stats_cover_sections_and_size_caps(
    elss_record: DocumentRecord, elss_chunks: list[ChunkRecord]
) -> None:
    stats = chunker.chunk_stats(elss_record, elss_chunks)
    assert stats.sections == 10
    assert stats.chunks == 10
    assert stats.max_tokens <= chunker.MAX_TOKENS
    assert stats.overlap_pairs == 0
    assert stats.missing_intents == ("statement_download",)


def test_stats_confirm_overlap_on_split_sections() -> None:
    sentences = [
        f"Fact {index} describes the benchmark and the risk level in detail."
        for index in range(200)
    ]
    doc = _record(ELSS, [("Benchmark", " ".join(sentences))])
    chunks = chunker.chunk_document(doc)
    stats = chunker.chunk_stats(doc, chunks)
    assert stats.chunks > 1
    assert stats.overlap_pairs == stats.chunks - 1
    assert stats.overlap_ok == stats.overlap_pairs
    assert stats.max_tokens <= chunker.MAX_TOKENS


def test_write_chunks_is_idempotent_and_forceable(
    tmp_path: Path, elss_record: DocumentRecord, elss_chunks: list[ChunkRecord]
) -> None:
    path = chunker.chunks_path(tmp_path, elss_record.scheme_id)

    assert chunker.write_chunks(path, elss_record, elss_chunks) is True
    assert chunker.write_chunks(path, elss_record, elss_chunks) is False
    assert chunker.write_chunks(path, elss_record, elss_chunks, force=True) is True

    assert chunker.read_chunks(path) == elss_chunks
