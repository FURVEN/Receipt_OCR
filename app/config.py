from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True)

    app_env: str = "dev"
    extractor_mode: str = "mock"
    anthropic_api_key: str | None = None
    database_url: str = "sqlite:///./app.db"
    secret_key: str = Field(min_length=32)
    invite_code: str = Field(min_length=12)
    storage_backend: str = "local"
    storage_local_dir: str = "./storage"
    s3_endpoint_url: str | None = None
    s3_bucket: str | None = None
    s3_access_key_id: str | None = None
    s3_secret_access_key: str | None = None
    job_daily_limit: int = 20
    max_upload_bytes: int = 1_000_000


    @field_validator("secret_key", "invite_code")
    @classmethod
    def reject_history_placeholders(cls, value: str) -> str:
        if value.startswith("REDACTED_LEGACY_"):
            raise ValueError("Use a unique, randomly generated secret")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()


def normalize_database_url(url: str) -> str:
    """Use the installed psycopg v3 driver for provider-issued Postgres URLs."""
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    return url
