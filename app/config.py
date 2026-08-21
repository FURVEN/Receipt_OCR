from functools import lru_cache
from ipaddress import ip_address
from typing import Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


MAX_S3_OPERATION_BUDGET_SECONDS = 45


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: Literal["dev", "test", "prod"] = "dev"
    ocr_provider: str = "mock"
    clova_ocr_invoke_url: str | None = None
    clova_ocr_secret: str | None = None
    clova_ocr_allowed_hosts: str = ""
    ocr_timeout_seconds: float = Field(default=45.0, gt=0, le=120)
    llm_provider: str = "mock"
    llm_model: str = "HCX-DASH-002"
    llm_base_url: str = "https://clovastudio.stream.ntruss.com"
    clova_studio_api_key: str | None = None
    llm_allowed_hosts: str = "clovastudio.stream.ntruss.com"
    llm_timeout_seconds: float = Field(default=30.0, gt=0, le=120)
    integration_provider: Literal["disabled", "dry_run"] = "disabled"
    database_url: str = "sqlite:///./app.db"
    db_pool_size: int = Field(default=5, ge=1, le=20)
    db_max_overflow: int = Field(default=5, ge=0, le=20)
    db_pool_timeout_seconds: int = Field(default=10, ge=1, le=60)
    db_pool_recycle_seconds: int = Field(default=300, ge=30, le=3_600)
    db_connect_timeout_seconds: int = Field(default=5, ge=1, le=30)
    secret_key: str = "REDACTED_LEGACY_SESSION_KEY"
    invite_code: str = "REDACTED_LEGACY_INVITE_CODE"
    session_max_age_seconds: int = Field(default=28_800, ge=300, le=604_800)
    allowed_hosts: str = "*"
    storage_backend: Literal["local", "s3"] = "local"
    storage_local_dir: str = "./storage"
    s3_endpoint_url: str | None = None
    s3_bucket: str | None = None
    s3_access_key_id: str | None = None
    s3_secret_access_key: str | None = None
    s3_connect_timeout_seconds: float = Field(default=3.0, gt=0, le=30)
    s3_read_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    s3_retry_max_attempts: int = Field(default=3, ge=1, le=5)
    job_daily_limit: int = Field(default=20, ge=1, le=1_000)
    business_timezone: str = "Asia/Seoul"
    max_upload_bytes: int = Field(default=1_000_000, ge=1_024, le=10_000_000)
    max_document_bytes: int = Field(default=10_000_000, ge=1_024, le=50_000_000)
    max_request_bytes: int = Field(default=12_000_000, ge=2_048, le=60_000_000)
    max_filename_chars: int = Field(default=255, ge=32, le=512)
    max_ocr_text_chars: int = Field(default=100_000, ge=1_000, le=1_000_000)
    processing_stale_minutes: int = Field(default=15, ge=5, le=1_440)
    operations_window_days: int = Field(default=7, ge=1, le=90)
    data_retention_days: int = Field(default=90, ge=1, le=3_650)
    retention_batch_size: int = Field(default=50, ge=1, le=100)
    retention_purge_enabled: bool = False

    @field_validator("business_timezone")
    @classmethod
    def validate_business_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("BUSINESS_TIMEZONE must be a valid IANA timezone") from exc
        return value

    @model_validator(mode="after")
    def validate_production_settings(self) -> "Settings":
        if self.max_request_bytes <= self.max_document_bytes:
            raise ValueError("MAX_REQUEST_BYTES must be larger than MAX_DOCUMENT_BYTES")
        s3_operation_budget = (
            self.s3_connect_timeout_seconds + self.s3_read_timeout_seconds
        ) * self.s3_retry_max_attempts
        if s3_operation_budget > MAX_S3_OPERATION_BUDGET_SECONDS:
            raise ValueError(
                "S3 connect/read/retry budget must not exceed "
                f"{MAX_S3_OPERATION_BUDGET_SECONDS} seconds"
            )
        if self.app_env != "prod":
            return self

        errors: list[str] = []
        if self.secret_key == "REDACTED_LEGACY_SESSION_KEY" or len(self.secret_key) < 32:
            errors.append("SECRET_KEY must be a non-default value of at least 32 characters")
        if self.invite_code == "REDACTED_LEGACY_INVITE_CODE" or len(self.invite_code) < 12:
            errors.append("INVITE_CODE must be a non-default value of at least 12 characters")
        if not self.allowed_hosts.strip() or "*" in self.allowed_hosts_list:
            errors.append("ALLOWED_HOSTS must list explicit production hosts")
        if self.database_url.startswith("sqlite"):
            errors.append("DATABASE_URL must use Postgres in production")
        if self.storage_backend != "s3":
            errors.append("STORAGE_BACKEND must be s3 in production")
        if not all((self.s3_bucket, self.s3_access_key_id, self.s3_secret_access_key)):
            errors.append("S3 bucket and credentials are required in production")
        if self.s3_endpoint_url:
            errors.extend(_validate_external_url(self.s3_endpoint_url, "S3_ENDPOINT_URL"))
        if self.ocr_provider == "clova":
            if not self.clova_ocr_invoke_url or not self.clova_ocr_secret:
                errors.append("CLOVA OCR URL and secret are required when OCR_PROVIDER=clova")
            else:
                errors.extend(
                    _validate_external_url(
                        self.clova_ocr_invoke_url,
                        "CLOVA_OCR_INVOKE_URL",
                        self.clova_ocr_allowed_hosts_list,
                    )
                )
                if not self.clova_ocr_allowed_hosts_list:
                    errors.append("CLOVA_OCR_ALLOWED_HOSTS must explicitly allow the invoke host")
        if self.llm_provider == "hyperclova":
            if not self.clova_studio_api_key:
                errors.append("CLOVA Studio API key is required when LLM_PROVIDER=hyperclova")
            if not self.llm_allowed_hosts_list:
                errors.append("LLM_ALLOWED_HOSTS must explicitly allow the LLM host")
            errors.extend(
                _validate_external_url(
                    self.llm_base_url,
                    "LLM_BASE_URL",
                    self.llm_allowed_hosts_list,
                )
            )
        if errors:
            raise ValueError("; ".join(errors))
        return self

    @property
    def allowed_hosts_list(self) -> list[str]:
        return [host.strip() for host in self.allowed_hosts.split(",") if host.strip()]

    @property
    def clova_ocr_allowed_hosts_list(self) -> list[str]:
        return [host.strip().lower() for host in self.clova_ocr_allowed_hosts.split(",") if host.strip()]

    @property
    def llm_allowed_hosts_list(self) -> list[str]:
        return [host.strip().lower() for host in self.llm_allowed_hosts.split(",") if host.strip()]


def _validate_external_url(
    value: str,
    label: str,
    allowed_hosts: list[str] | None = None,
) -> list[str]:
    parsed = urlsplit(value)
    errors: list[str] = []
    if parsed.scheme != "https":
        errors.append(f"{label} must use HTTPS in production")
    if parsed.username or parsed.password:
        errors.append(f"{label} must not contain URL credentials")
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        errors.append(f"{label} must contain a hostname")
        return errors
    if hostname == "localhost" or hostname.endswith(".localhost") or hostname.endswith(".local"):
        errors.append(f"{label} must not target a local hostname")
    try:
        address = ip_address(hostname)
    except ValueError:
        address = None
    if address is not None and not address.is_global:
        errors.append(f"{label} must not target a private or reserved IP address")
    if allowed_hosts is not None and allowed_hosts and hostname not in allowed_hosts:
        errors.append(f"{label} host is not in the configured allowlist")
    return errors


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
