"""Configuration from environment variables."""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _blank_to_none(value: object) -> object:
    return None if isinstance(value, str) and not value.strip() else value


type Optional[T] = Annotated[T | None, BeforeValidator(_blank_to_none)]


_INGEST_KEY = re.compile(r"agk_[a-z0-9]{12}_[\w-]{32,}")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore", frozen=True, hide_input_in_errors=True)

    database_url: SecretStr
    database_url_direct: Optional[SecretStr] = None
    redis_url: SecretStr
    jwt_secret: SecretStr = Field(min_length=32)
    app_encryption_key: SecretStr = Field(min_length=32)
    cors_allowed_origins: str = "http://localhost:5183"
    client_ip_header: Optional[str] = None

    demo_mode: bool = False
    demo_email: str = "demo@example.com"
    demo_password: Optional[SecretStr] = None
    simulator_ingest_key: Optional[SecretStr] = None
    # A real application that reports to the demo workspace.
    demo_partner_name: Optional[str] = None
    demo_partner_key: Optional[SecretStr] = None

    llm_provider: Literal["gemini", "groq", "ollama"] = "gemini"
    llm_api_key: Optional[SecretStr] = None
    llm_model: Optional[str] = None
    ollama_base_url: Optional[str] = None
    ai_requests_per_minute: int = Field(default=5, ge=0)

    learning_hours: int = Field(default=24, ge=1)
    detection_grace_seconds: int = Field(default=20, ge=0)
    baseline_history_days: int = Field(default=14, ge=1, le=28)
    raw_retention_days: int = Field(default=3, ge=2)
    rollup_retention_days: int = Field(default=14, ge=7, le=28)
    client_retention_days: int = Field(default=7, ge=2, le=14)
    incident_retention_days: int = Field(default=90, ge=1)
    storage_soft_limit_mb: int = Field(default=700, ge=1)
    storage_hard_limit_mb: int = Field(default=1000, ge=1)

    ingest_queue_max: int = Field(default=200, ge=1)
    ingest_batches_per_minute: int = Field(default=300, ge=1)

    db_pool_size: int = Field(default=5, ge=1)
    db_max_overflow: int = Field(default=5, ge=0)
    log_level: str = "INFO"

    @model_validator(mode="after")
    def _demo_needs_password(self) -> Self:
        if self.demo_mode and self.demo_password is None:
            raise ValueError("DEMO_PASSWORD is required when DEMO_MODE is enabled")
        if (self.demo_partner_name is None) != (self.demo_partner_key is None):
            raise ValueError("DEMO_PARTNER_NAME and DEMO_PARTNER_KEY belong together")
        key = self.demo_partner_key
        if key is not None and not _INGEST_KEY.fullmatch(key.get_secret_value()):
            raise ValueError("DEMO_PARTNER_KEY does not look like an ingestion key")
        return self

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_allowed_origins.split(",") if origin.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
