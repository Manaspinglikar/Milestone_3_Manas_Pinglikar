"""PII detection and rejection.

The contract forbids ever returning or logging the matched value: :func:`scan`
reports only the *types* it found and the rejection message is static. Regexes
cover PAN, Aadhaar, e-mail, Indian phone numbers, OTP-like tokens and long
account-number-like digit runs.
"""

from __future__ import annotations

import re
from typing import Final

PII_TYPES: Final[tuple[str, ...]] = (
    "pan",
    "aadhaar",
    "email",
    "phone",
    "otp",
    "account_number",
)

PAN_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{5}[0-9]{4}[A-Za-z](?![A-Za-z0-9])")
AADHAAR_RE = re.compile(r"(?<!\d)\d{4}[\s-]?\d{4}[\s-]?\d{4}(?!\d)")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?91[\s-]?)?[6-9](?:[\s-]?\d){9}(?!\d)"
)
ACCOUNT_RE = re.compile(r"(?<!\d)\d{11,18}(?!\d)")
# Standalone 4-8 digit token; years and currency/decimal neighbours are not OTPs.
OTP_RE = re.compile(r"(?<![\d.])(\d{4,8})(?!\d|\.\d)")
YEAR_RE = re.compile(r"^(?:19|20)\d{2}$")

PII_REJECTION_MESSAGE: Final[str] = (
    "For privacy, please don't share personal or financial identifiers such as "
    "PAN, Aadhaar, account numbers, OTPs, e-mail addresses or phone numbers. "
    "Those details are not accepted or stored. Please ask your question again "
    "without them."
)


def _has_otp(text: str) -> bool:
    for match in OTP_RE.finditer(text):
        token = match.group(1)
        if YEAR_RE.match(token):
            continue
        before = text[max(0, match.start(1) - 16) : match.start(1)].lower()
        after = text[match.end(1) : match.end(1) + 1]
        if after == "%":
            continue
        if any(
            marker in before
            for marker in ("₹", "rs.", "rs ", "$", "sip", "amount", "invest", "rupee")
        ):
            continue
        # Round amounts (500, 1000, 50000) are SIP/lumpsum figures, not OTPs.
        if len(token) <= 6 and int(token) % 1000 == 0:
            continue
        return True
    return False


def scan(text: str) -> dict[str, object]:
    """Return ``{"found": bool, "types": [...]}`` without echoing any value."""
    found: list[str] = []
    if PAN_RE.search(text):
        found.append("pan")
    if AADHAAR_RE.search(text):
        found.append("aadhaar")
    if EMAIL_RE.search(text):
        found.append("email")
    if PHONE_RE.search(text):
        found.append("phone")
    if _has_otp(text):
        found.append("otp")
    if ACCOUNT_RE.search(text):
        found.append("account_number")
    return {"found": bool(found), "types": found}


def contains_pii(text: str) -> bool:
    """Convenience boolean wrapper used by the API orchestration."""
    return bool(scan(text)["found"])


def rejection_message() -> str:
    """Static, value-free message returned when PII is detected."""
    return PII_REJECTION_MESSAGE
