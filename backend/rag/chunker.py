"""Chunking stage: heading-aware recursive splitting.

The loader already separates a page into intent-aligned sections, so the
chunker's main job is to keep that alignment: one section never mixes an
expense ratio with an exit load. Within a section, text is split
paragraph -> sentence -> hard word split, label/value pairs are kept whole, and
adjacent chunks share a small overlap so a fact at a boundary stays answerable.

Token counts are approximated as ``len(text) / 3.6`` (see ``Docs/architecture.md``).
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from backend.intents import INTENTS, Intent, intent_for_section
from backend.schemas import ChunkRecord, DocumentRecord, DocumentSection

TARGET_TOKENS = 500
OVERLAP_TOKENS = 80
MIN_TOKENS = 100
MAX_TOKENS = 600
CHARS_PER_TOKEN = 3.6

TARGET_CHARS = int(TARGET_TOKENS * CHARS_PER_TOKEN)
OVERLAP_CHARS = int(OVERLAP_TOKENS * CHARS_PER_TOKEN)

# Canonical heading order from the loader; sorting keeps cache files stable.
SECTION_ORDER = (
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
)

# A label is a short title line, optionally ending in a colon. The value is
# either on the same line (``Exit load: 1%``) or the next line (``Exit load``).
INLINE_LABEL = re.compile(r"^[A-Z][A-Za-z0-9 .&()/'-]{0,70}:\s+\S")
TRAILING_LABEL = re.compile(r"^[A-Z][A-Za-z0-9 .&()/'-]{0,70}:$")
SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+")

# A 40-character suffix is enough to prove that adjacent chunks overlap.
OVERLAP_PROBE_CHARS = 40


class ChunkingError(RuntimeError):
    """A document cannot be chunked without losing or duplicating sections."""


def estimate_tokens(text: str) -> int:
    """Approximate token count used for all size gates."""
    return max(1, math.ceil(len(text) / CHARS_PER_TOKEN))


def section_slug(section: str) -> str:
    """Stable, schema-safe slug for a heading (``About the scheme`` -> ``about-the-scheme``)."""
    slug = re.sub(r"[^a-z0-9]+", "-", section.strip().lower()).strip("-")
    if not slug:
        raise ChunkingError(f"cannot build a slug from section {section!r}")
    return slug


# ---------------------------------------------------------------------------
# Atomic blocks
# ---------------------------------------------------------------------------


def _is_label(line: str) -> bool:
    text = line.strip()
    if not text:
        return False
    if TRAILING_LABEL.match(text):
        return True
    if len(text) > 70 or text[-1] in ".!?;":
        return False
    if any(character.isdigit() for character in text):
        return False
    return len(text.split()) <= 8


def atomic_blocks(text: str) -> list[str]:
    """Split section text into units that must never be broken.

    A unit is a whole ``Label: Value`` line, a ``Label`` immediately followed by
    its value line, or any other single line. Blank lines are dropped.
    """
    lines = [line.rstrip() for line in text.splitlines()]
    units: list[str] = []
    index = 0

    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue

        if INLINE_LABEL.match(line):
            units.append(line)
            index += 1
            continue

        has_value = index + 1 < len(lines) and lines[index + 1].strip()
        if has_value and _is_label(line):
            value = lines[index + 1]
            if not INLINE_LABEL.match(value):
                units.append(f"{line}\n{value}")
                index += 2
                continue

        units.append(line)
        index += 1

    return units


# ---------------------------------------------------------------------------
# Recursive splitting
# ---------------------------------------------------------------------------


def _hard_split(text: str, limit: int) -> list[str]:
    """Last resort: split on words, then characters, never exceeding ``limit``."""
    pieces: list[str] = []
    current = ""

    for word in text.split():
        if len(word) > limit:
            if current:
                pieces.append(current)
                current = ""
            pieces.extend(
                word[offset : offset + limit]
                for offset in range(0, len(word), limit)
            )
            continue

        candidate = f"{current} {word}".strip()
        if current and len(candidate) > limit:
            pieces.append(current)
            current = word
        else:
            current = candidate

    if current:
        pieces.append(current)
    return pieces


def _split_oversized(unit: str, limit: int) -> list[str]:
    """Split a single oversized unit on sentences, then words."""
    pieces: list[str] = []
    for sentence in (part for part in SENTENCE_BOUNDARY.split(unit) if part):
        if len(sentence) <= limit:
            if pieces and len(pieces[-1]) + 1 + len(sentence) <= limit:
                pieces[-1] = f"{pieces[-1]} {sentence}"
            else:
                pieces.append(sentence)
        else:
            pieces.extend(_hard_split(sentence, limit))
    return pieces


def _pack_units(units: Iterable[str], limit: int) -> list[str]:
    """Greedily pack atomic units into bodies no longer than ``limit`` chars."""
    bodies: list[str] = []
    current: list[str] = []
    length = 0

    for unit in units:
        if len(unit) > limit:
            if current:
                bodies.append("\n".join(current))
                current, length = [], 0
            bodies.extend(_split_oversized(unit, limit))
            continue

        addition = len(unit) + (1 if current else 0)
        if current and length + addition > limit:
            bodies.append("\n".join(current))
            current, length = [unit], len(unit)
        else:
            current.append(unit)
            length += addition

    if current:
        bodies.append("\n".join(current))
    return bodies


def merge_small(
    chunks: list[str],
    min_tokens: int = MIN_TOKENS,
    *,
    max_chars: int = TARGET_CHARS,
) -> list[str]:
    """Fold a too-small chunk into the preceding one when the result still fits."""
    merged: list[str] = []
    for chunk in chunks:
        if (
            merged
            and estimate_tokens(chunk) < min_tokens
            and len(merged[-1]) + 1 + len(chunk) <= max_chars
        ):
            merged[-1] = f"{merged[-1]}\n{chunk}"
        else:
            merged.append(chunk)
    return merged


def _overlap_tail(text: str, max_chars: int) -> str:
    """Return a suffix of ``text``, nudged forward to the next line/word start."""
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    tail = text[-max_chars:]
    for separator in ("\n", " "):
        position = tail.find(separator)
        if position != -1 and position + 1 < len(tail):
            return tail[position + 1 :]
    return tail


def recursive_split(
    text: str,
    size: int = TARGET_TOKENS,
    overlap: int = OVERLAP_TOKENS,
) -> list[str]:
    """Split section text into ordered chunks of ~``size`` tokens with overlap."""
    text = text.strip()
    if not text:
        return []

    limit = max(1, int(size * CHARS_PER_TOKEN))
    overlap_chars = max(0, int(overlap * CHARS_PER_TOKEN))
    if len(text) <= limit:
        return [text]

    body_limit = max(limit - overlap_chars, int(limit * 0.6))
    bodies = _pack_units(atomic_blocks(text), body_limit)
    bodies = merge_small(bodies, max_chars=limit)
    if len(bodies) <= 1:
        return bodies

    chunks = [bodies[0]]
    for body in bodies[1:]:
        tail = _overlap_tail(chunks[-1], overlap_chars)
        chunks.append(f"{tail}\n{body}" if tail else body)
    return chunks


# ---------------------------------------------------------------------------
# Chunk records
# ---------------------------------------------------------------------------


def split_sections(doc: DocumentRecord) -> list[DocumentSection]:
    """Sections in canonical heading order; unknown headings keep page order."""
    order = {name: index for index, name in enumerate(SECTION_ORDER)}
    return sorted(doc.sections, key=lambda section: order.get(section.section, len(order)))


def _chunk_text(doc: DocumentRecord, section: DocumentSection, piece: str) -> str:
    """Prefix each chunk with scheme + section so it is citable on its own."""
    return f"{doc.scheme_name} — {section.section}\n{piece}"


def chunk_section(doc: DocumentRecord, section: DocumentSection) -> list[ChunkRecord]:
    """Chunk one section, numbering pieces from 001."""
    pieces = recursive_split(section.text)
    if not pieces:
        raise ChunkingError(f"{doc.scheme_id}: section {section.section!r} is empty")

    slug = section_slug(section.section)
    return [
        ChunkRecord(
            chunk_id=f"{doc.scheme_id}::{slug}::{index:03d}",
            scheme_id=doc.scheme_id,
            scheme_name=doc.scheme_name,
            section=section.section,
            source_url=doc.source_url,
            source_updated_at=doc.source_updated_at,
            text=_chunk_text(doc, section, piece),
        )
        for index, piece in enumerate(pieces, start=1)
    ]


def chunk_document(doc: DocumentRecord) -> list[ChunkRecord]:
    """Chunk every section, failing if any section or chunk id is lost."""
    chunks: list[ChunkRecord] = []
    for section in split_sections(doc):
        chunks.extend(chunk_section(doc, section))

    if not chunks:
        raise ChunkingError(f"{doc.scheme_id}: no chunks produced")

    covered = {chunk.section for chunk in chunks}
    missing = [section.section for section in doc.sections if section.section not in covered]
    if missing:
        raise ChunkingError(f"{doc.scheme_id}: sections without chunks: {missing}")

    ids = [chunk.chunk_id for chunk in chunks]
    duplicates = sorted({chunk_id for chunk_id in ids if ids.count(chunk_id) > 1})
    if duplicates:
        raise ChunkingError(f"{doc.scheme_id}: duplicate chunk ids: {duplicates}")

    return chunks


# ---------------------------------------------------------------------------
# Stats and cache
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ChunkStats:
    scheme_id: str
    sections: int
    chunks: int
    avg_tokens: float
    min_tokens: int
    max_tokens: int
    overlap_pairs: int
    overlap_ok: int
    missing_intents: tuple[Intent, ...]


def chunk_stats(doc: DocumentRecord, chunks: list[ChunkRecord]) -> ChunkStats:
    """Per-document report used by the CLI gate and tests."""
    sizes = [estimate_tokens(chunk.text) for chunk in chunks]
    by_section: dict[str, list[str]] = {}
    for chunk in chunks:
        by_section.setdefault(chunk.section, []).append(chunk.text)

    pairs = ok = 0
    for texts in by_section.values():
        for previous, following in zip(texts, texts[1:]):
            pairs += 1
            if previous[-OVERLAP_PROBE_CHARS:] in following:
                ok += 1

    covered = {
        intent
        for chunk in chunks
        if (intent := intent_for_section(chunk.section)) is not None
    }
    missing = tuple(intent for intent in INTENTS if intent not in covered)

    return ChunkStats(
        scheme_id=doc.scheme_id,
        sections=len(doc.sections),
        chunks=len(chunks),
        avg_tokens=round(sum(sizes) / len(sizes), 1),
        min_tokens=min(sizes),
        max_tokens=max(sizes),
        overlap_pairs=pairs,
        overlap_ok=ok,
        missing_intents=missing,
    )


def chunks_path(raw_dir: Path, scheme_id: str) -> Path:
    return raw_dir / f"{scheme_id}.chunks.json"


def write_chunks(
    path: Path,
    doc: DocumentRecord,
    chunks: list[ChunkRecord],
    *,
    force: bool = False,
) -> bool:
    """Write the chunk cache atomically; return False when it was already current."""
    payload = {
        "scheme_id": doc.scheme_id,
        "doc_hash": doc.doc_hash,
        "chunks": [chunk.model_dump(mode="json") for chunk in chunks],
    }
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"

    if not force and path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            existing = None
        if existing == payload:
            return False

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return True


def read_chunks(path: Path) -> list[ChunkRecord]:
    """Load a chunk cache written by :func:`write_chunks`."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    return [ChunkRecord.model_validate(raw) for raw in payload["chunks"]]
