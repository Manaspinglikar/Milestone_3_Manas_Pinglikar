"""Phase 6 gate: PII, intent classification and output enforcement."""

from __future__ import annotations

import json
import logging
from datetime import date

import pytest

from backend.config import APPROVED_URLS, get_settings
from backend.corpus import APPROVED_SCHEMES
from backend.guards import intent, output, pii, refusal
from backend.schemas import RetrievedChunk

ELSS = next(s for s in APPROVED_SCHEMES if s.scheme_id == "mosl_elss")
NIFTY = next(s for s in APPROVED_SCHEMES if s.scheme_id == "mosl_nifty500")
SOURCE_DATE = date(2026, 12, 4)


def _chunk(scheme=ELSS, section: str = "Exit load", score: float = 0.7) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=f"{scheme.scheme_id}::exit-load::001",
        text=f"{scheme.scheme_name} — {section}\nExit load: Nil.",
        scheme_id=scheme.scheme_id,
        scheme_name=scheme.scheme_name,
        section=section,
        source_url=scheme.url,
        source_updated_at=SOURCE_DATE,
        score=score,
    )


# ---------------------------------------------------------------------------
# PII
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("My PAN is ABCDE1234F.", "pan"),
        ("Aadhaar: 1234 5678 9012", "aadhaar"),
        ("Aadhaar: 123456789012", "aadhaar"),
        ("Mail me at user.name+tag@example.co.in", "email"),
        ("Call 9876543210", "phone"),
        ("Call +91 98765 43210", "phone"),
        ("OTP 4821", "otp"),
        ("The code is 123456.", "otp"),
        ("Account 1234567890123456", "account_number"),
    ],
)
def test_pii_is_detected(text: str, expected: str) -> None:
    result = pii.scan(text)
    assert result["found"] is True
    assert expected in result["types"]


@pytest.mark.parametrize(
    "text",
    [
        "What is the expense ratio?",
        "The expense ratio is 0.90%.",
        "Minimum SIP is ₹500 per month.",
        "Minimum lumpsum is ₹1000.",
        "What is the minimum SIP of 1000?",
        "Lock-in is 3 years from investment.",
        "Last updated from sources: 2026-12-04",
        "The fund manager is Ajay Khandelwal.",
        "Benchmark: NIFTY 500 Total Return Index.",
    ],
)
def test_non_pii_is_not_flagged(text: str) -> None:
    assert pii.scan(text) == {"found": False, "types": []}


def test_scan_never_returns_or_logs_the_value(caplog: pytest.LogCaptureFixture) -> None:
    secret = "ABCDE1234F"
    caplog.set_level(logging.DEBUG)
    result = pii.scan(f"My PAN is {secret}")
    assert secret not in json.dumps(result)
    assert secret not in caplog.text
    assert secret not in pii.rejection_message()


def test_rejection_message_is_static_and_value_free() -> None:
    message = pii.rejection_message()
    assert "PAN" in message and "Aadhaar" in message
    assert "not accepted or stored" in message


def test_contains_pii_boolean() -> None:
    assert pii.contains_pii("reach me at a@b.com") is True
    assert pii.contains_pii("exit load is nil") is False


# ---------------------------------------------------------------------------
# Intent classification
# ---------------------------------------------------------------------------

ADVICE = [
    "Should I buy the ELSS fund?",
    "Is the flexi cap fund a good investment?",
    "Which fund is best for me?",
    "Do you recommend holding the large and midcap fund?",
    "Suggest a scheme for tax saving.",
]

PERFORMANCE = [
    "What returns has the ELSS fund given?",
    "What is the 3-year CAGR of this scheme?",
    "Compare ELSS and Flexi Cap.",
    "What is the XIRR of this fund?",
    "Which gives more profit?",
]

FACTUAL = [
    "What is the exit load for the ELSS fund?",
    "Expense ratio of the Nifty 500 fund?",
    "What is the ELSS lock-in period?",
    "Who is the fund manager of Flexi Cap?",
    "What is the benchmark for Large and Midcap?",
    "What is the NAV of HDFC Top 100?",
    "Who manages the ELSS fund?",
    "How much is the minimum investment?",
    "How do I download a capital gains statement?",
]

OUT_OF_SCOPE = [
    "What is the weather in Mumbai?",
    "Tell me a joke.",
    "Who is the Prime Minister of India?",
]


@pytest.mark.parametrize("question", ADVICE)
def test_advice_is_classified(question: str) -> None:
    assert intent.classify(question, judge=None) == "advice"


@pytest.mark.parametrize("question", PERFORMANCE)
def test_performance_is_classified(question: str) -> None:
    assert intent.classify(question, judge=None) == "performance"


@pytest.mark.parametrize("question", FACTUAL)
def test_factual_is_classified(question: str) -> None:
    assert intent.classify(question, judge=None) == "factual"


@pytest.mark.parametrize("question", OUT_OF_SCOPE)
def test_out_of_scope_is_classified(question: str) -> None:
    assert intent.classify(question, judge=None) == "out_of_scope"


def test_hand_set_accuracy_is_at_least_90_percent() -> None:
    cases = (
        [(question, "advice") for question in ADVICE]
        + [(question, "performance") for question in PERFORMANCE]
        + [(question, "factual") for question in FACTUAL]
        + [(question, "out_of_scope") for question in OUT_OF_SCOPE]
    )
    correct = sum(
        intent.classify(question, judge=None) == expected for question, expected in cases
    )
    assert correct / len(cases) >= 0.9


def test_judge_is_only_used_when_rules_are_inconclusive() -> None:
    calls: list[str] = []

    def judge(question: str) -> str:
        calls.append(question)
        return "advice"

    assert intent.classify("How much money do I need to begin?", judge=judge) == "advice"
    assert calls == ["How much money do I need to begin?"]

    calls.clear()
    assert intent.classify("What is the exit load?", judge=judge) == "factual"
    assert calls == []


def test_judge_failure_defaults_to_factual() -> None:
    def judge(question: str) -> str:
        raise TimeoutError("slow judge")

    assert intent.classify("How much money do I need to begin?", judge=judge) == "factual"


def test_judge_returning_junk_falls_back_to_out_of_scope() -> None:
    assert intent.classify("How much money do I need to begin?", judge=lambda _: "??") == (
        "out_of_scope"
    )


def test_judge_none_runs_rules_only() -> None:
    assert intent.classify("How much money do I need to begin?", judge=None) == (
        "out_of_scope"
    )


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["advice", "performance", "out_of_scope"])
def test_refusals_have_no_scheme_citation_and_are_refused(kind: str) -> None:
    response = refusal.refusal(kind)  # type: ignore[arg-type]
    assert response.refused is True
    assert response.citation_url is None
    assert response.source_updated_at is None
    assert "Facts-only. No investment advice." in response.answer


def test_advice_refusal_uses_the_educational_link() -> None:
    settings = get_settings()
    response = refusal.refusal("advice")
    assert settings.educational_link in response.answer


def test_performance_refusal_points_to_the_factsheet() -> None:
    settings = get_settings()
    response = refusal.refusal("performance")
    assert settings.amc_index_url in response.answer
    assert "factsheet" in response.answer.lower()


# ---------------------------------------------------------------------------
# Output guard
# ---------------------------------------------------------------------------


def test_sentence_count_handles_decimals_abbreviations_and_urls() -> None:
    text = (
        "Mr. Khandelwal manages the fund. The expense ratio is 0.90%. "
        f"Source: {ELSS.url}"
    )
    assert output.count_sentences(text) == 2


def test_four_sentences_are_truncated_to_three() -> None:
    answer = (
        "The exit load is Nil. The expense ratio is 0.90%. "
        "The minimum SIP is ₹500. The benchmark is NIFTY 500."
    )
    response = output.enforce(answer, [_chunk()])
    assert output.count_sentences(response.answer) == 3
    assert "NIFTY 500" not in response.answer
    assert response.refused is False


def test_two_citations_are_reduced_to_the_best_chunk() -> None:
    answer = (
        f"Facts are here {NIFTY.url} and also here https://evil.example/page."
    )
    response = output.enforce(answer, [_chunk(ELSS, score=0.9)])
    urls = output.URL_RE.findall(response.answer)
    assert len(urls) == 1
    assert output._clean_url(urls[0]) == ELSS.url
    assert "evil.example" not in response.answer
    assert response.citation_url == ELSS.url


def test_disallowed_single_url_is_replaced() -> None:
    response = output.enforce(
        "Source: https://evil.example/page", [_chunk(ELSS, score=0.8)]
    )
    urls = output.URL_RE.findall(response.answer)
    assert len(urls) == 1
    assert output._clean_url(urls[0]) == ELSS.url
    assert response.citation_url == ELSS.url


def test_zero_urls_gets_the_best_chunk_citation() -> None:
    response = output.enforce("The exit load is Nil.", [_chunk(ELSS)])
    assert response.citation_url == ELSS.url
    assert ELSS.url in response.answer


def test_single_approved_url_is_kept() -> None:
    answer = f"The exit load is Nil. Source: {ELSS.url}"
    response = output.enforce(answer, [_chunk(NIFTY, score=0.99)])
    urls = output.URL_RE.findall(response.answer)
    assert len(urls) == 1
    assert output._clean_url(urls[0]) == ELSS.url
    assert response.citation_url == ELSS.url
    assert response.source_updated_at == SOURCE_DATE


def test_last_updated_is_appended_exactly_once() -> None:
    response = output.enforce("The exit load is Nil.", [_chunk()])
    assert response.answer.count("Last updated from sources:") == 1
    assert "Last updated from sources: 2026-12-04" in response.answer


def test_existing_last_updated_is_not_duplicated() -> None:
    answer = (
        "The exit load is Nil. Last updated from sources: 2026-12-01"
    )
    response = output.enforce(answer, [_chunk()])
    assert response.answer.count("Last updated from sources:") == 1
    assert response.source_updated_at == date(2026, 12, 1)


def test_output_guard_is_idempotent() -> None:
    answer = (
        "The exit load is Nil. The expense ratio is 0.90%. "
        "The minimum SIP is ₹500."
    )
    first = output.enforce(answer, [_chunk()])
    second = output.enforce(first.answer, [_chunk()])
    assert second.answer == first.answer
    assert second.citation_url == first.citation_url
    assert second.source_updated_at == first.source_updated_at


def test_performance_sentence_is_stripped_but_facts_survive() -> None:
    answer = (
        "The expense ratio is 0.90%. The fund gave 12% returns last year. "
        "The exit load is Nil."
    )
    response = output.enforce(answer, [_chunk()])
    assert "0.90%" in response.answer
    assert "12%" not in response.answer
    assert "returns" not in response.answer.lower()
    assert "exit load is nil" in response.answer.lower()


def test_answer_with_only_performance_claims_is_refused() -> None:
    response = output.enforce("The fund returned 12% last year.", [_chunk()])
    assert response.refused is True
    assert response.citation_url is None
    assert "can't provide return calculations" in response.answer


def test_abbreviations_do_not_create_extra_sentences() -> None:
    answer = (
        "Mr. Khandelwal manages the fund. The expense ratio is 0.90%. "
        "The minimum SIP is ₹500. The exit load is Nil."
    )
    response = output.enforce(answer, [_chunk()])
    assert output.count_sentences(response.answer) == 3
    assert "Mr. Khandelwal" in response.answer
    assert "exit load is Nil" not in response.answer


def test_no_chunks_still_enforces_sentence_cap_without_a_citation() -> None:
    response = output.enforce(
        "one. two. three. four.", [], max_sentences=3
    )
    assert response.citation_url is None
    assert output.count_sentences(response.answer) == 3


def test_retrieved_chunk_citation_is_allow_listed() -> None:
    response = output.enforce("The exit load is Nil.", [_chunk()])
    assert response.citation_url in APPROVED_URLS
