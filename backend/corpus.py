"""The five approved Groww scheme pages — single source of truth.

These URLs are copied verbatim from PRD §4. They are the only pages the
assistant may ingest, retrieve from, or cite. Do not add sources here without
updating the PRD first.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True, slots=True)
class Scheme:
    """An in-scope mutual fund scheme and its approved public page."""

    scheme_id: str
    scheme_name: str
    url: str
    aliases: tuple[str, ...] = ()


APPROVED_SCHEMES: tuple[Scheme, ...] = (
    Scheme(
        scheme_id="mosl_nifty500",
        scheme_name="Motilal Oswal Nifty 500 Index Fund Direct Growth",
        url="https://groww.in/mutual-funds/motilal-oswal-nifty-500-index-fund-direct-growth",
        aliases=("nifty 500", "nifty500"),
    ),
    Scheme(
        scheme_id="mosl_midsmall_fin",
        scheme_name=(
            "Motilal Oswal Nifty MidSmall Financial Services Index Fund "
            "Direct Growth"
        ),
        url=(
            "https://groww.in/mutual-funds/"
            "motilal-oswal-nifty-midsmall-financial-services-index-fund-direct-growth"
        ),
        aliases=(
            "nifty midsmall financial services",
            "midsmall financial",
            "mid small financial",
            "financial services index",
        ),
    ),
    Scheme(
        scheme_id="mosl_flexi",
        scheme_name="Motilal Oswal Flexi Cap Fund Direct Growth",
        url=(
            "https://groww.in/mutual-funds/"
            "motilal-oswal-most-focused-multicap-35-fund-direct-growth"
        ),
        aliases=("flexi cap", "flexicap", "multicap 35", "most focused multicap"),
    ),
    Scheme(
        scheme_id="mosl_elss",
        scheme_name="Motilal Oswal ELSS Tax Saver Fund Direct Growth",
        url=(
            "https://groww.in/mutual-funds/"
            "motilal-oswal-most-focused-long-term-fund-direct-growth"
        ),
        aliases=("elss", "tax saver", "tax saving"),
    ),
    Scheme(
        scheme_id="mosl_largemid",
        scheme_name="Motilal Oswal Large and Midcap Fund Direct Growth",
        url=(
            "https://groww.in/mutual-funds/"
            "motilal-oswal-large-and-midcap-fund-direct-growth"
        ),
        aliases=("large and midcap", "large & midcap", "large midcap", "largemid"),
    ),
)

SCHEMES_BY_ID = MappingProxyType({s.scheme_id: s for s in APPROVED_SCHEMES})

URL_TO_SCHEME = MappingProxyType({s.url: s for s in APPROVED_SCHEMES})

APPROVED_URLS: frozenset[str] = frozenset(s.url for s in APPROVED_SCHEMES)


def find_scheme(text: str) -> Scheme | None:
    """Return the scheme mentioned in ``text``, or ``None`` if ambiguous/absent.

    Matches the full scheme name and every alias, preferring the longest match
    so "large and midcap" wins over the shorter "large".
    """
    haystack = " ".join(text.lower().split())
    best: tuple[int, Scheme] | None = None

    for scheme in APPROVED_SCHEMES:
        candidates = (scheme.scheme_name.lower(), *scheme.aliases)
        for candidate in candidates:
            needle = " ".join(candidate.lower().split())
            if needle and needle in haystack:
                if best is None or len(needle) > best[0]:
                    best = (len(needle), scheme)

    return best[1] if best else None
