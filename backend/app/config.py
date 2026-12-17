from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: str = "development"
    log_level: str = "INFO"
    database_url: str = "postgresql+asyncpg://rag:rag@localhost:5434/rag"
    session_secret: SecretStr = SecretStr("dev-only-change-me")
    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)

    openai_api_key: SecretStr = SecretStr("")
    openai_timeout_seconds: float = 30.0
    openai_max_retries: int = 2
    chat_model: str = "gpt-5.4-mini"
    chat_reasoning_effort: str = "low"
    chat_max_output_tokens: int = 3000
    embedding_model: str = "text-embedding-3-small"
    moderation_model: str = "omni-moderation-latest"
    # When moderation is unavailable: refuse (True) or continue with prompt-level rules only.
    moderation_fail_closed: bool = True
    # illicit/violent score at or above which answers are blocked and passages withheld.
    unsafe_score_threshold: float = 0.5
    # Redact emails and phone numbers in uploads too (high-risk identifiers are always redacted).
    redact_contact_details: bool = False
    embedding_batch_size: int = 96

    # USD per 1M tokens; keep in sync with the provider's published pricing.
    chat_input_price: float = 0.75
    chat_output_price: float = 4.50
    embedding_price: float = 0.02

    chunk_size_tokens: int = 512
    chunk_overlap_tokens: int = 50

    retrieval_top_k: int = 5
    retrieval_candidates: int = 20
    retrieval_mode: str = "dense"
    rrf_k: int = 60
    min_relevance: float = 0.35
    use_query_rewrite: bool = True
    use_hyde: bool = False

    max_upload_bytes: int = 5 * 1024 * 1024
    max_documents_per_guest: int = 10
    max_pages_per_document: int = 150
    max_chunks_per_document: int = 400
    max_question_chars: int = 1000
    guest_ttl_days: int = 7
    run_ingestion_worker: bool = True
    static_dir: Path | None = None
    forwarded_ip_hops: int = 0

    rate_limit_per_minute: int = 10
    daily_questions_per_guest: int = 40
    daily_uploads_per_guest: int = 20
    daily_budget_usd: float = 0.50
    monthly_budget_usd: float = 5.00

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
