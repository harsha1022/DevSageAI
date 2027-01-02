"""Application configuration loaded from environment variables."""

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Typed environment settings for Repo Explainer backend."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "Repo Explainer"
    app_version: str = "0.2.0"
    environment: Literal["development", "test", "staging", "production"] = "development"
    debug: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    api_v1_prefix: str = "/api/v1"
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )

    # Database
    mongodb_uri: str = "mongodb://localhost:27017"
    mongodb_db_name: str = "repo_explainer"
    mongodb_server_selection_timeout_ms: int = 2000

    # Security / Auth
    jwt_secret_key: str = "change-me-in-production-use-a-long-random-secret"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60

    # GitHub & Ingestion
    github_token: str | None = None
    github_api_base_url: str = "https://api.github.com"
    github_request_timeout_seconds: float = 15.0
    max_repo_archive_bytes: int = 50 * 1024 * 1024
    max_file_bytes: int = 512 * 1024
    max_chunk_lines: int = 120
    max_chunk_chars: int = 4000
    chunk_overlap_lines: int = 15

    # Security Hardening
    rate_limit_enabled: bool = True
    rate_limit_requests_per_minute: int = 120
    auth_rate_limit_per_minute: int = 20
    trust_proxy_headers: bool = False

    # AI Provider Abstraction
    # OpenAI: gpt-6-luna (gpt-4o-mini shuts down on 2027-01-14) & text-embedding-3-small
    # Gemini: gemini-3.5-flash-lite & gemini-embedding-001 (text-embedding-004 was shut down)
    llm_provider: Literal["openai", "gemini"] = "openai"
    openai_api_key: str | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    openai_chat_model: str = "gpt-6-luna"
    openai_embedding_model: str = "text-embedding-3-small"
    gemini_api_key: str | None = None
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    gemini_chat_model: str = "gemini-3.5-flash-lite"
    gemini_embedding_model: str = "gemini-embedding-001"
    llm_timeout_seconds: float = 45.0
    llm_max_retries: int = 2
    embedding_batch_size: int = 32

    # Retrieval & RAG
    mongodb_vector_index_name: str = "code_chunks_vector_index"
    mongodb_text_index_name: str = "code_chunks_text_index"
    reranker_enabled: bool = True
    retrieval_top_k: int = 8
    max_context_chars: int = 24000

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: str | list[str]) -> list[str]:
        """Support comma-separated or JSON-array CORS origins in environment files."""
        if isinstance(value, str):
            cleaned = value.strip()
            if cleaned.startswith("["):
                import json

                loaded = json.loads(cleaned)
                return [str(origin).strip() for origin in loaded if str(origin).strip()]
            return [origin.strip() for origin in cleaned.split(",") if origin.strip()]
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
