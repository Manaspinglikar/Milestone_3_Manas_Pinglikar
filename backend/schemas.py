"""Pydantic contracts shared by the API, ingestion pipeline and retrieval.

These models are the single definition of:
- the request/response shape of ``POST /api/ask``,
- the cached document format written by the loader (Phase 2),
- the chunk format emitted by the chunker (Phase 3) and stored in Chroma.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)

from backend.corpus import APPROVED_SCHEMES, APPROVED_URLS

CHUNK_ID_PATTERN = re.compile(r"^[a-z0-9_]+::[a-z0-9_-]+::\d{3}$")


class SchemeInfo(BaseModel):
    """Public scheme metadata served to the UI."""

    model_config = ConfigDict(frozen=True)

    scheme_id: str
    scheme_name: str
    url: str


class AskRequest(BaseModel):
    """A single user question."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    question: str = Field(min_length=1, max_length=500)

    @field_validator("question")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("question must not be blank")
        return value.strip()


class AskResponse(BaseModel):
    """The only response body the API may return for a question.

    ``refused`` responses route the user to an educational link and carry no
    scheme citation; ``source_updated_at`` is present for factual answers.
    """

    answer: str
    citation_url: str | None = None
    source_updated_at: date | None = None
    refused: bool = False


class DocumentSection(BaseModel):
    """One heading-and-body block extracted from an approved page."""

    model_config = ConfigDict(str_strip_whitespace=True)

    section: str = Field(min_length=1)
    text: str = Field(min_length=1)


class DocumentRecord(BaseModel):
    """Cached, cleaned representation of one scheme page (``Data/raw``)."""

    model_config = ConfigDict(str_strip_whitespace=True)

    scheme_id: str
    scheme_name: str
    source_url: str
    fetched_at: AwareDatetime
    source_updated_at: date
    doc_hash: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    sections: list[DocumentSection] = Field(min_length=1)

    @field_validator("source_url")
    @classmethod
    def _approved_source(cls, value: str) -> str:
        if value not in APPROVED_URLS:
            raise ValueError("source_url is not an approved public page")
        return value

    @field_validator("scheme_id")
    @classmethod
    def _known_scheme(cls, value: str) -> str:
        if value not in {scheme.scheme_id for scheme in APPROVED_SCHEMES}:
            raise ValueError("scheme_id is not an approved scheme")
        return value


class ChunkRecord(BaseModel):
    """One retrievable chunk with the metadata required for citation."""

    model_config = ConfigDict(str_strip_whitespace=True)

    chunk_id: str = Field(pattern=CHUNK_ID_PATTERN.pattern)
    scheme_id: str
    scheme_name: str
    section: str = Field(min_length=1)
    source_url: str
    source_updated_at: date
    text: str = Field(min_length=1)

    @field_validator("source_url")
    @classmethod
    def _approved_source(cls, value: str) -> str:
        if value not in APPROVED_URLS:
            raise ValueError("source_url is not an approved public page")
        return value

    @field_validator("scheme_id")
    @classmethod
    def _known_scheme(cls, value: str) -> str:
        if value not in {scheme.scheme_id for scheme in APPROVED_SCHEMES}:
            raise ValueError("scheme_id is not an approved scheme")
        return value


class RetrievedChunk(BaseModel):
    """A scored retrieval hit handed to the generator and output guard."""

    model_config = ConfigDict(frozen=True)

    chunk_id: str
    text: str
    scheme_id: str
    scheme_name: str
    section: str
    source_url: str
    source_updated_at: date
    score: float
    boosted: bool = False


class HealthResponse(BaseModel):
    """Liveness payload with counts read from the persisted vector store."""

    status: Literal["ok"] = "ok"
    corpus_size: int = 0
    chunks: int = 0


__all__ = [
    "AskRequest",
    "AskResponse",
    "ChunkRecord",
    "DocumentRecord",
    "DocumentSection",
    "HealthResponse",
    "RetrievedChunk",
    "SchemeInfo",
]
