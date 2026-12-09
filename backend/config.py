"""Central settings for the FAQ assistant.

Values come from (in order) constructor arguments, environment variables and
the project ``.env`` file. ``.env`` is git-ignored; ``.env.example`` documents
every supported key.

The Grok API key is *not* required at import time — health checks and the
offline ingestion pipeline must run without it. It is only required when an
LLM call is attempted, via :meth:`Settings.require_grok_api_key`.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from backend.corpus import APPROVED_SCHEMES, APPROVED_URLS, Scheme

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "Data"
DEFAULT_CHROMA_PATH = "Data/chroma"

# Groq (https://grok.com/dashboard/api-keys) exposes an OpenAI-compatible API.
DEFAULT_GROK_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_LLM_MODEL = "qwen/qwen3.8-27b"
DEFAULT_EMBED_MODEL = "all-MiniLM-L6-v2"

__all__ = [
    "APPROVED_SCHEMES",
    "APPROVED_URLS",
    "DATA_DIR",
    "DEFAULT_CHROMA_PATH",
    "MissingAPIKeyError",
    "PROJECT_ROOT",
    "Scheme",
    "Settings",
    "get_settings",
]


class MissingAPIKeyError(RuntimeError):
    """Raised when an LLM call is attempted without ``GROK_API_KEY``."""


class Settings(BaseSettings):
    """Runtime configuration, validated once and cached by ``get_settings``."""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- LLM ---
    grok_api_key: SecretStr | None = None
    grok_base_url: str = DEFAULT_GROK_BASE_URL
    llm_model: str = DEFAULT_LLM_MODEL
    llm_timeout_seconds: float = Field(default=20.0, gt=0)
    llm_max_tokens: int = Field(default=220, ge=1)

    # --- Embeddings / vector store ---
    embed_model: str = DEFAULT_EMBED_MODEL
    chroma_path: str = DEFAULT_CHROMA_PATH
    collection_name: str = "mf_faq_chunks"

    # --- Retrieval and answer limits ---
    top_k: int = Field(default=6, ge=1)
    top_n: int = Field(default=3, ge=1)
    sim_floor: float = Field(default=0.30, ge=0.0, le=1.0)
    max_answer_sentences: int = Field(default=3, ge=1)
    rate_limit_per_minute: int = Field(default=30, ge=0)
    # Set true only when the app sits behind a trusted proxy (the Vercel
    # deployment does). The limiter then keys on the first X-Forwarded-For
    # address instead of the proxy's own IP.
    trust_forwarded_for: bool = False

    # --- Facts-only fallbacks ---
    amc_index_url: str = (
        "https://groww.in/mutual-funds/amc/motilal-oswal-mutual-funds"
    )
    educational_link: str = "https://groww.in/mutual-funds"

    @field_validator("grok_base_url", "amc_index_url", "educational_link")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @model_validator(mode="after")
    def _top_n_within_top_k(self) -> "Settings":
        if self.top_n > self.top_k:
            raise ValueError("TOP_N must be less than or equal to TOP_K")
        return self

    @property
    def chroma_dir(self) -> Path:
        """Absolute path to the persistent Chroma directory."""
        path = Path(self.chroma_path)
        return path if path.is_absolute() else PROJECT_ROOT / path

    @property
    def approved_schemes(self) -> tuple[Scheme, ...]:
        return APPROVED_SCHEMES

    @property
    def approved_urls(self) -> frozenset[str]:
        return APPROVED_URLS

    def require_grok_api_key(self) -> str:
        """Return the API key or fail fast. Call right before any LLM request."""
        if self.grok_api_key is None:
            raise MissingAPIKeyError(
                "GROK_API_KEY is not set. Add it to .env "
                "(see https://grok.com/dashboard/api-keys) before using /api/ask."
            )
        key = self.grok_api_key.get_secret_value().strip()
        if not key:
            raise MissingAPIKeyError(
                "GROK_API_KEY is empty. Add a real key to .env "
                "(see https://grok.com/dashboard/api-keys) before using /api/ask."
            )
        return key


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings singleton."""
    return Settings()
