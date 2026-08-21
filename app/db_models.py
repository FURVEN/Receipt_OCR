from datetime import datetime, timezone
from typing import Literal

from sqlalchemy import Column, Text, UniqueConstraint, event
from sqlmodel import Field, SQLModel


JobStatus = Literal["pending", "processing", "completed", "failed", "deleting"]
SourceType = Literal["text", "file", "image", "pdf"]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class User(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    email: str = Field(unique=True, index=True)
    password_hash: str
    is_admin: bool = False
    is_approver: bool = False
    is_active: bool = True
    created_at: datetime = Field(default_factory=utc_now)


class AnalysisJob(SQLModel, table=True):
    __table_args__ = {"sqlite_autoincrement": True}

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
    source_digest: str | None = Field(default=None, max_length=64)
    deletion_started_at: datetime | None = None
    created_at: datetime = Field(default_factory=utc_now, index=True)


class UsageEvent(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    job_id: int = Field(unique=True)
    source_type: str
    created_at: datetime = Field(default_factory=utc_now, index=True)


class VoucherRevision(SQLModel, table=True):
    __table_args__ = (
        UniqueConstraint("job_id", "revision_number"),
        UniqueConstraint("job_id", "content_hash"),
    )

    id: int | None = Field(default=None, primary_key=True)
    job_id: int = Field(foreign_key="analysisjob.id", index=True)
    revision_number: int = 1
    payload_json: str = Field(sa_column=Column(Text, nullable=False))
    content_hash: str = Field(index=True, max_length=64)
    created_by_id: int = Field(foreign_key="user.id")
    created_at: datetime = Field(default_factory=utc_now)


class ApprovalRequest(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    revision_id: int = Field(foreign_key="voucherrevision.id", unique=True, index=True)
    requested_by_id: int = Field(foreign_key="user.id", index=True)
    status: str = Field(default="pending", index=True)
    reviewed_by_id: int | None = Field(default=None, foreign_key="user.id", index=True)
    review_comment: str | None = None
    requested_at: datetime = Field(default_factory=utc_now)
    decided_at: datetime | None = None


class DispatchAttempt(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    revision_id: int = Field(foreign_key="voucherrevision.id", index=True)
    approval_request_id: int = Field(foreign_key="approvalrequest.id")
    provider: str
    idempotency_key: str = Field(unique=True, index=True, max_length=64)
    status: str = Field(default="processing", index=True)
    external_reference: str | None = None
    error_code: str | None = None
    requested_by_id: int = Field(foreign_key="user.id")
    created_at: datetime = Field(default_factory=utc_now)
    completed_at: datetime | None = None


class AuditEvent(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    actor_user_id: int | None = Field(default=None, foreign_key="user.id", index=True)
    action: str = Field(index=True)
    subject_type: str
    subject_id: int
    revision_hash: str | None = Field(default=None, max_length=64)
    before_state: str | None = None
    after_state: str | None = None
    metadata_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(default_factory=utc_now, index=True)


@event.listens_for(AuditEvent, "before_update")
def _prevent_audit_event_update(mapper, connection, target) -> None:
    raise RuntimeError("audit events are append-only")


@event.listens_for(AuditEvent, "before_delete")
def _prevent_audit_event_delete(mapper, connection, target) -> None:
    raise RuntimeError("audit events are append-only")


@event.listens_for(UsageEvent, "before_update")
def _prevent_usage_event_update(mapper, connection, target) -> None:
    raise RuntimeError("usage events are append-only")


@event.listens_for(UsageEvent, "before_delete")
def _prevent_usage_event_delete(mapper, connection, target) -> None:
    raise RuntimeError("usage events are append-only")


@event.listens_for(VoucherRevision, "before_update")
def _prevent_voucher_revision_update(mapper, connection, target) -> None:
    raise RuntimeError("voucher revisions are immutable")


@event.listens_for(VoucherRevision, "before_delete")
def _prevent_voucher_revision_delete(mapper, connection, target) -> None:
    raise RuntimeError("voucher revisions are immutable")
