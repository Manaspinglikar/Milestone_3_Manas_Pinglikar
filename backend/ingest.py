"""Offline ingestion CLI: Loading -> Chunking -> Embedding.

Implemented across Phases 2-4 (``Docs/implementation.md``). Until then this
exits with a clear message rather than pretending to do work.

Usage (from later phases):

    python -m backend.ingest --step load
    python -m backend.ingest --step chunk
    python -m backend.ingest --step embed
    python -m backend.ingest --all [--rebuild]
"""

import sys


def main() -> int:
    print("Ingestion is not implemented yet; see Docs/implementation.md Phase 2.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
