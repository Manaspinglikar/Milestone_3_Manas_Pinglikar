"""Generation stage: grounded answers via the Groq API.

The model never invents citations: context blocks are numbered and the system
prompt requires a single ``Source: [n]`` marker, which this module resolves to
the chunk's approved URL. A direct approved URL in the reply is also accepted.
Failures raise :class:`LLMUnavailable` so the API can return a friendly 503
instead of fabricating an answer.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import httpx

from backend.config import APPROVED_URLS, MissingAPIKeyError, get_settings
from backend.schemas import RetrievedChunk

logger = logging.getLogger(__name__)

PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "system.txt"
RETRIES = 1
MAX_TOKENS = 220
# Groq's free tier limits input tokens per minute and returns 429 with a
# Retry-After header. Wait for it (bounded so a request cannot hang) before the
# single retry instead of failing immediately with a 503.
MAX_RETRY_AFTER_SECONDS = 8.0

MARKER_RE = re.compile(r"\[(\d{1,2})\]")
THINK_RE = re.compile(r"<think(?:ing)?>.*?</think(?:ing)?>", re.IGNORECASE | re.DOTALL)
URL_RE = re.compile(r"https?://[^\s<>\"')\]]+")

UNAVAILABLE_MESSAGE = (
    "I couldn't generate an answer right now because the answer service is "
    "temporarily unavailable. Please try again shortly. "
    "*Facts-only. No investment advice.*"
)


class LLMUnavailable(RuntimeError):
    """Raised when no grounded answer can be generated. Never fabricate."""


@dataclass(frozen=True)
class GeneratedAnswer:
    """Raw model text plus the chunk IDs it cited by index."""

    text: str
    cited_chunk_ids: tuple[str, ...] = ()
    model: str = ""


def load_system_prompt(path: Path | None = None) -> str:
    """Read the system prompt shipped with the backend."""
    return (path or PROMPT_PATH).read_text(encoding="utf-8").strip()


def _clean_url(raw: str) -> str:
    return raw.rstrip(".,;:!?)]}'\"'")


def _strip_reasoning(text: str) -> str:
    """Drop Qwen-style thinking blocks; keep only the final answer."""
    text = THINK_RE.sub("", text)
    if "</think>" in text:
        text = text.split("</think>", 1)[1]
    return text.strip()


def build_context(chunks: Sequence[RetrievedChunk]) -> str:
    """Numbered context blocks: index, chunk id, scheme, section, source, date."""
    blocks = []
    for index, chunk in enumerate(chunks, start=1):
        blocks.append(
            f"[{index}] chunk_id={chunk.chunk_id} | scheme={chunk.scheme_name} | "
            f"section={chunk.section} | source={chunk.source_url} | "
            f"updated={chunk.source_updated_at.isoformat()}\n{chunk.text}"
        )
    return "\n\n".join(blocks)


def build_messages(
    question: str, chunks: Sequence[RetrievedChunk], *, system_prompt: str | None = None
) -> list[dict[str, str]]:
    """Build the chat messages: strict system prompt, then context + question."""
    system = system_prompt if system_prompt is not None else load_system_prompt()
    user = f"CONTEXT:\n{build_context(chunks)}\n\nQUESTION: {question}"
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def resolve_citations(
    text: str, chunks: Sequence[RetrievedChunk]
) -> tuple[str, tuple[str, ...]]:
    """Replace the first valid ``[n]`` marker with its URL and note the chunk id.

    Markers are removed afterwards; a URL the model wrote itself is accepted
    only if it is an approved source. Returns ``(text, cited_chunk_ids)``.
    """
    markers = list(MARKER_RE.finditer(text))
    cited: list[str] = []

    if markers:
        valid = next(
            (
                match
                for match in markers
                if 1 <= int(match.group(1)) <= len(chunks)
            ),
            None,
        )
        if valid is not None:
            chunk = chunks[int(valid.group(1)) - 1]
            text = text[: valid.start()] + chunk.source_url + text[valid.end() :]
            cited.append(chunk.chunk_id)
        text = MARKER_RE.sub("", text)

    if not cited:
        for match in URL_RE.finditer(text):
            url = _clean_url(match.group(0))
            if url in APPROVED_URLS:
                match_chunk = next(
                    (chunk for chunk in chunks if chunk.source_url == url), None
                )
                if match_chunk is not None:
                    cited.append(match_chunk.chunk_id)
                break

    def tidy(line: str) -> str:
        if "Source:" in line and not URL_RE.search(line):
            line = re.sub(r"Source:\s*", "", line)
        return line

    text = "\n".join(tidy(line) for line in text.splitlines())
    text = re.sub(r"[ \t]{2,}", " ", text).strip()
    return text, tuple(cited)


def _is_retryable(exc: Exception) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        return status == 429 or status >= 500
    return isinstance(exc, (httpx.TransportError, httpx.TimeoutException))


def _retry_after_seconds(exc: Exception) -> float:
    """Return a bounded ``Retry-After`` delay for a 429, or zero."""
    if not isinstance(exc, httpx.HTTPStatusError):
        return 0.0
    if exc.response.status_code != 429:
        return 0.0
    raw = exc.response.headers.get("retry-after", "").strip()
    try:
        delay = float(raw)
    except ValueError:
        return 0.0
    return max(0.0, min(delay, MAX_RETRY_AFTER_SECONDS))


def _request(
    payload: dict,
    *,
    client: httpx.Client | None = None,
) -> str:
    """POST to the chat-completions endpoint, retrying once on transient errors."""
    settings = get_settings()
    try:
        key = settings.require_grok_api_key()
    except MissingAPIKeyError as exc:
        logger.warning("generation unavailable: GROK_API_KEY is not set")
        raise LLMUnavailable("LLM is not configured") from exc

    url = f"{settings.grok_base_url}/chat/completions"
    headers = {"Authorization": f"Bearer {key}"}

    last_error: Exception | None = None
    for attempt in range(RETRIES + 1):
        try:
            if client is not None:
                response = client.post(url, headers=headers, json=payload)
            else:
                with httpx.Client(timeout=settings.llm_timeout_seconds) as owned:
                    response = owned.post(url, headers=headers, json=payload)
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ValueError("empty completion")
            return content
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
            last_error = exc
            if not _is_retryable(exc) and not isinstance(exc, ValueError):
                break
            if attempt < RETRIES:
                delay = _retry_after_seconds(exc)
                logger.warning(
                    "generation attempt=%d failed=%s; retrying delay_s=%.1f",
                    attempt + 1,
                    type(exc).__name__,
                    delay,
                )
                if delay > 0:
                    time.sleep(delay)

    logger.error(
        "generation failed error=%s",
        type(last_error).__name__ if last_error is not None else "unknown",
    )
    raise LLMUnavailable("LLM request failed") from last_error


def generate(
    question: str,
    chunks: Sequence[RetrievedChunk],
    *,
    client: httpx.Client | None = None,
) -> GeneratedAnswer:
    """Generate a grounded answer for ``question`` from ``chunks``."""
    if not chunks:
        raise ValueError("generation requires at least one retrieved chunk")

    settings = get_settings()
    payload = {
        "model": settings.llm_model,
        "temperature": 0.0,
        "max_tokens": settings.llm_max_tokens,
        "messages": build_messages(question, chunks),
        "stream": False,
    }

    started = time.perf_counter()
    raw = _strip_reasoning(_request(payload, client=client))
    text, cited = resolve_citations(raw, chunks)
    latency_ms = (time.perf_counter() - started) * 1000

    logger.info(
        "generation model=%s chunks=%d cited=%s latency_ms=%.1f",
        settings.llm_model,
        len(chunks),
        ",".join(cited) if cited else "-",
        latency_ms,
    )
    return GeneratedAnswer(text=text, cited_chunk_ids=cited, model=settings.llm_model)


__all__ = [
    "GeneratedAnswer",
    "LLMUnavailable",
    "UNAVAILABLE_MESSAGE",
    "build_context",
    "build_messages",
    "generate",
    "load_system_prompt",
    "resolve_citations",
]
