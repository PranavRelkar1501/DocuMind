"""Typed configuration from the environment (DOCUMIND_*), .env in development."""

from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from documind.services.ask import DEFAULT_MIN_SIMILARITY


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="DOCUMIND_", extra="ignore")

    database_url: SecretStr
    # Protects POST /sync (re-indexing is expensive). 32+ characters.
    admin_key: SecretStr = Field(min_length=32)

    cms_url: str = "http://127.0.0.1:8001"

    # Free-tier key from Google AI Studio. Optional: without it, /search works
    # and /ask answers 503, so the rest of the system runs with no key at all.
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-flash-latest"

    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_cache_dir: str | None = None
    chunk_max_chars: int = Field(default=1200, ge=200, le=4000)
    min_similarity: float = Field(default=DEFAULT_MIN_SIMILARITY, ge=0.0, le=1.0)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # values come from the environment
