import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import exists
from sqlmodel import Session, col, func, select

from app.db_models import AnalysisJob, VoucherRevision
from app.services.job_service import (
    JobDeleteFinalizeError,
    StorageDeleteError,
    delete_job_if_retention_eligible,
)
from app.storage import StorageBackend


logger = logging.getLogger(__name__)
RETENTION_CONFIRMATION_PHRASE = "PURGE EXPIRED UNAPPROVED"
RETENTION_PREVIEW_LIMIT = 20
RETENTION_BATCH_LIMIT = 100


class RetentionPurgeDisabled(RuntimeError):
    """Raised before any mutation when retention apply is disabled."""


@dataclass(frozen=True)
class RetentionPreviewRow:
    job_id: int
    status: str
    source_type: str
    terminal_at: datetime
    age_days: int


@dataclass(frozen=True)
class RetentionPreview:
    cutoff: datetime
    eligible_count: int
    rows: list[RetentionPreviewRow]


@dataclass(frozen=True)
class RetentionPurgeResult:
    selected: int
    attempted: int
    deleted: int
    skipped_missing: int
    skipped_ineligible: int
    skipped_protected: int
    storage_failed: int
    finalize_failed: int
    unexpected_failed: int

    @property
    def not_attempted(self) -> int:
        return self.selected - self.attempted


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _eligible_conditions(cutoff: datetime):
    terminal_at = func.coalesce(AnalysisJob.completed_at, AnalysisJob.created_at)
    revision_exists = exists().where(VoucherRevision.job_id == AnalysisJob.id)
    return (
        col(AnalysisJob.status).in_(("completed", "failed")),
        terminal_at < cutoff,
        ~revision_exists,
    )


def build_retention_preview(
    session: Session,
    *,
    retention_days: int,
    now: datetime | None = None,
    row_limit: int = RETENTION_PREVIEW_LIMIT,
) -> RetentionPreview:
    if not 1 <= retention_days <= 3_650:
        raise ValueError("retention_days is out of range")
    current_time = _utc(now or datetime.now(timezone.utc))
    cutoff = current_time - timedelta(days=retention_days)
    conditions = _eligible_conditions(cutoff)
    eligible_count = int(
        session.exec(
            select(func.count()).select_from(AnalysisJob).where(*conditions)
        ).one()
    )
    terminal_at = func.coalesce(AnalysisJob.completed_at, AnalysisJob.created_at)
    bounded_limit = min(max(row_limit, 1), RETENTION_PREVIEW_LIMIT)
    records = session.exec(
        select(
            AnalysisJob.id,
            AnalysisJob.status,
            AnalysisJob.source_type,
            terminal_at.label("terminal_at"),
        )
        .where(*conditions)
        .order_by(terminal_at, col(AnalysisJob.id))
        .limit(bounded_limit)
    ).all()
    rows = [
        RetentionPreviewRow(
            job_id=int(job_id),
            status=status,
            source_type=source_type,
            terminal_at=_utc(terminal_time),
            age_days=max(0, (current_time - _utc(terminal_time)).days),
        )
        for job_id, status, source_type, terminal_time in records
    ]
    return RetentionPreview(cutoff=cutoff, eligible_count=eligible_count, rows=rows)


def purge_expired_unapproved_jobs(
    session: Session,
    storage: StorageBackend,
    actor_user_id: int,
    *,
    retention_days: int,
    batch_size: int,
    enabled: bool,
    now: datetime | None = None,
) -> RetentionPurgeResult:
    if not enabled:
        raise RetentionPurgeDisabled
    if not 1 <= retention_days <= 3_650:
        raise ValueError("retention_days is out of range")
    current_time = _utc(now or datetime.now(timezone.utc))
    cutoff = current_time - timedelta(days=retention_days)
    terminal_at = func.coalesce(AnalysisJob.completed_at, AnalysisJob.created_at)
    candidate_ids = list(
        session.exec(
            select(AnalysisJob.id)
            .where(*_eligible_conditions(cutoff))
            .order_by(terminal_at, col(AnalysisJob.id))
            .limit(min(max(batch_size, 1), RETENTION_BATCH_LIMIT))
        ).all()
    )

    counters = {
        "attempted": 0,
        "deleted": 0,
        "skipped_missing": 0,
        "skipped_ineligible": 0,
        "skipped_protected": 0,
        "storage_failed": 0,
        "finalize_failed": 0,
        "unexpected_failed": 0,
    }
    for job_id in candidate_ids:
        counters["attempted"] += 1
        try:
            outcome = delete_job_if_retention_eligible(
                session,
                storage,
                int(job_id),
                actor_user_id,
                cutoff,
            )
        except StorageDeleteError:
            session.rollback()
            counters["storage_failed"] += 1
            continue
        except JobDeleteFinalizeError:
            session.rollback()
            counters["finalize_failed"] += 1
            continue
        except Exception as exc:
            session.rollback()
            counters["unexpected_failed"] += 1
            logger.error(
                "retention_job_failed",
                extra={"job_id": int(job_id), "exception_type": type(exc).__name__},
            )
            break
        counter_key = {
            "deleted": "deleted",
            "missing": "skipped_missing",
            "ineligible": "skipped_ineligible",
            "protected": "skipped_protected",
        }[outcome]
        counters[counter_key] += 1

    return RetentionPurgeResult(
        selected=len(candidate_ids),
        **counters,
    )
