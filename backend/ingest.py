"""Offline ingestion CLI: Loading -> Chunking -> Embedding.

Phase 2 implements ``--step load`` and Phase 3 ``--step chunk``. Embedding
(Phase 4) is still a stub; ``--all`` runs load and chunk today and reports what
is left.
"""

from __future__ import annotations

import argparse
import sys

from backend.corpus import APPROVED_SCHEMES, Scheme
from backend.intents import INTENTS
from backend.rag.chunker import (
    ChunkStats,
    ChunkingError,
    chunk_document,
    chunk_stats,
    chunks_path,
    write_chunks,
)
from backend.rag.loader import RAW_DIR, LoaderError, load_all
from backend.schemas import DocumentRecord


def _print_load_summary(results: list) -> None:
    header = f"{'scheme_id':<18} {'status':<10} {'sections':>8} {'chars':>8} {'source_date':>12}"
    print(header)
    print("-" * len(header))
    for result in results:
        record = result.record
        chars = sum(len(section.text) for section in record.sections)
        print(
            f"{result.scheme_id:<18} {result.status:<10} "
            f"{len(record.sections):>8} {chars:>8} "
            f"{record.source_updated_at.isoformat():>12}"
        )


def _run_load(*, force: bool) -> int:
    try:
        results = load_all(force=force)
    except LoaderError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    _print_load_summary(results)
    return 0


def _read_record(scheme: Scheme) -> DocumentRecord:
    path = RAW_DIR / f"{scheme.scheme_id}.json"
    if not path.exists():
        raise LoaderError(
            f"{path} is missing; run `python -m backend.ingest --step load` first"
        )
    return DocumentRecord.model_validate_json(path.read_text(encoding="utf-8"))


def _print_chunk_summary(stats: list[ChunkStats], written: int) -> None:
    header = (
        f"{'scheme_id':<18} {'sections':>8} {'chunks':>7} {'avg_tok':>8} "
        f"{'min':>4} {'max':>4} {'overlap':>8}"
    )
    print(header)
    print("-" * len(header))
    for item in stats:
        overlap = (
            "n/a" if item.overlap_pairs == 0 else f"{item.overlap_ok}/{item.overlap_pairs}"
        )
        print(
            f"{item.scheme_id:<18} {item.sections:>8} {item.chunks:>7} "
            f"{item.avg_tokens:>8.1f} {item.min_tokens:>4} {item.max_tokens:>4} "
            f"{overlap:>8}"
        )

    total_chunks = sum(item.chunks for item in stats)
    pairs = sum(item.overlap_pairs for item in stats)
    overlapping = sum(item.overlap_ok for item in stats)
    missing = set(INTENTS)
    for item in stats:
        missing &= set(item.missing_intents)
    print(
        f"\ntotal chunks: {total_chunks} | files written: {written} | "
        f"overlap: {overlapping}/{pairs} pairs"
    )
    print(f"max tokens per chunk: {max(item.max_tokens for item in stats)} (limit 600)")
    if missing:
        print(
            "intents with no source section on any approved page: "
            + ", ".join(sorted(missing))
        )


def _run_chunk(*, force: bool) -> int:
    stats: list[ChunkStats] = []
    written = 0
    try:
        for scheme in APPROVED_SCHEMES:
            record = _read_record(scheme)
            chunks = chunk_document(record)
            changed = write_chunks(
                chunks_path(RAW_DIR, scheme.scheme_id),
                record,
                chunks,
                force=force,
            )
            written += int(changed)
            stats.append(chunk_stats(record, chunks))
    except (LoaderError, ChunkingError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    _print_chunk_summary(stats, written)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.ingest")
    parser.add_argument(
        "--step",
        choices=("load", "chunk", "embed"),
        help="run a single ingestion stage",
    )
    parser.add_argument(
        "--all", action="store_true", help="run load -> chunk -> embed"
    )
    parser.add_argument(
        "--rebuild", action="store_true", help="ignore caches and rebuild"
    )
    args = parser.parse_args(argv)

    if args.all:
        if _run_load(force=args.rebuild) != 0:
            return 1
        print()
        if _run_chunk(force=args.rebuild) != 0:
            return 1
        print(
            "\nEmbedding (Phase 4) is not implemented yet; stopping after chunking."
        )
        return 0

    if args.step == "load":
        return _run_load(force=args.rebuild)

    if args.step == "chunk":
        return _run_chunk(force=args.rebuild)

    if args.step == "embed":
        print(
            "--step embed is not implemented yet; see Docs/implementation.md "
            "Phase 4.",
            file=sys.stderr,
        )
        return 2

    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
