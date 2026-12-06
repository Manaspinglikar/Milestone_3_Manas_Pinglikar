"""Offline ingestion CLI: Loading -> Chunking -> Embedding.

Phase 2 implements ``--step load`` only. Later phases fill in chunking and
embedding, and ``--all`` runs the full pipeline.
"""

from __future__ import annotations

import argparse
import sys

from backend.rag.loader import LoaderError, load_all


def _print_summary(results: list) -> None:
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
    _print_summary(results)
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
        print(
            "--all is available once chunking (Phase 3) and embedding (Phase 4) "
            "are implemented. Running the load stage only.",
        )
        return _run_load(force=args.rebuild)

    if args.step == "load":
        return _run_load(force=args.rebuild)

    if args.step in {"chunk", "embed"}:
        print(
            f"--step {args.step} is not implemented yet; see "
            f"Docs/implementation.md Phase {'3' if args.step == 'chunk' else '4'}.",
            file=sys.stderr,
        )
        return 2

    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
