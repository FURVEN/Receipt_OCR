from datetime import datetime, timezone
from typing import Literal

from sqlalchemy import Column, Text
from sqlmodel import Field, SQLModel


JobStatus = Literal["pending", "processing", "completed", "failed"]
SourceType = Literal["text", "file", "image", "pdf"]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class User(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    email: str = Field(unique=True, index=True)
    password_hash: str
    is_admin: bool = False
    is_active: bool = True
    created_at: datetime = Field(default_factory=utc_now)


class AnalysisJob(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    status: str = "completed"
    source_type: str = "text"
    original_filename: str | None = None
    raw_text: str = Field(sa_column=Column(Text, nullable=False))
    result_json: str = Field(default="", sa_column=Column(Text, nullable=False))
    error_message: str | None = None
    source_object_key: str | None = None
    excel_object_key: str | None = None
    error_code: str | None = None
    ocr_provider: str = "mock"
    llm_provider: str = "mock"
    fallback_used: bool = False
    processing_ms: int | None = None
    processing_started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime = Field(default_factory=utc_now, index=True)
