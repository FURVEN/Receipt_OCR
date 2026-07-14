from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "dev"
    extractor_mode: str = "mock"
    anthropic_api_key: str | None = None
    openai_api_key: str | None = None
    openai_model: str = "gpt-5.6-sol"
    openai_timeout_seconds: float = 45.0
    database_url: str = "sqlite:///./app.db"
    secret_key: str = "REDACTED_LEGACY_SESSION_KEY"
    invite_code: str = "REDACTED_LEGACY_INVITE_CODE"
    storage_backend: str = "local"
    storage_local_dir: str = "./storage"
    s3_endpoint_url: str | None = None
    s3_bucket: str | None = None
    s3_access_key_id: str | None = None
    s3_secret_access_key: str | None = None
    job_daily_limit: int = 20
    max_upload_bytes: int = 1_000_000
    max_document_bytes: int = 10_000_000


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
