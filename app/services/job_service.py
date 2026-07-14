import hashlib
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import or_
from sqlmodel import Session, col, func, select

from app.db_models import AnalysisJob, ApprovalRequest, AuditEvent, UsageEvent, User, VoucherRevision
from app.services.analyzer import analyze_extracted
from app.services.document_extractor import (
    DocumentExtractor,
    ExtractionOutcome,
    ExtractionRequest,
    MockLlmProvider,
    ProviderDocumentExtractor,
    UnavailableOcrProvider,
)
from app.storage import StorageBackend


logger = logging.getLogger(__name__)


class DailyLimitExceeded(RuntimeError):
    """Raised before provider work when a user's daily reservation limit is full."""


class StorageDeleteError(RuntimeError):
    """Raised when a private object could not be deleted safely."""


class WorkflowProtectedJobError(RuntimeError):
    """Raised when an approval snapshot makes a Job part of the audit trail."""


class JobDeleteFinalizeError(RuntimeError):
    """Raised when storage is gone but the durable deletion tombstone remains."""


class JobBusyError(RuntimeError):
    """Raised when an in-flight producer still owns the Job."""


RetentionDeleteOutcome = Literal["deleted", "missing", "ineligible", "protected"]
DeletionReason = Literal["manual_delete", "retention_expired", "stale_deletion_recovery"]
_DELETION_REASONS = {"manual_delete", "retention_expired", "stale_deletion_recovery"}


def _validate_request(request: ExtractionRequest) -> None:
    if request.raw_text is not None and not request.raw_text.strip():
        raise ValueError("raw_text is empty")
    if request.raw_text is None and not request.file_data:
        raise ValueError("document input is empty")


def reserve_document_job(
    session: Session,
    user_id: int,
    request: ExtractionRequest,
    *,
    source_type: str = "text",
    original_filename: str | None = None,
    daily_limit: int | None = None,
    ocr_provider: str = "mock",
    llm_provider: str = "mock",
    business_timezone: str = "Asia/Seoul",
) -> AnalysisJob:
    """Reserve quota and persist a processing Job before storage/provider work."""
    _validate_request(request)
    user = session.exec(
        select(User)
        .where(User.id == user_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    ).one_or_none()
    if user is None or not user.is_active:
        raise ValueError("user is unavailable")
    if daily_limit is not None and count_jobs_today(session, user_id, business_timezone) >= daily_limit:
        session.rollback()
        raise DailyLimitExceeded

    started_at = datetime.now(timezone.utc)
    evidence = request.file_data
    if evidence is None:
        evidence = (request.raw_text or "").encode("utf-8")
    job = AnalysisJob(
        user_id=user_id,
        status="processing",
        source_type=source_type,
        original_filename=original_filename,
        raw_text=request.raw_text or "",
        result_json="",
        ocr_provider=ocr_provider,
        llm_provider=llm_provider,
        processing_started_at=started_at,
        source_digest=hashlib.sha256(evidence).hexdigest(),
    )
    session.add(job)
    session.flush()
    session.add(
        UsageEvent(
            user_id=user_id,
            job_id=int(job.id),
            source_type=source_type,
            created_at=started_at,
        )
    )
    session.commit()
    logger.info("job_reserved", extra={"job_id": job.id, "source_type": source_type})
    return job


def fail_document_job(
    session: Session,
    job: AnalysisJob,
    *,
    error_code: str,
    message: str,
    processing_ms: int | None = None,
) -> AnalysisJob:
    session.refresh(job)
    if job.status != "processing":
        logger.warning(
            "late_job_failure_ignored",
            extra={"job_id": job.id, "current_status": job.status, "error_code": error_code},
        )
        return job
    if processing_ms is not None:
        job.processing_ms = processing_ms
    job.status = "failed"
    job.error_code = error_code
    job.error_message = message
    job.completed_at = datetime.now(timezone.utc)
    session.add(job)
    session.commit()
    session.refresh(job)
    logger.warning("job_failed", extra={"job_id": job.id, "error_code": error_code})
    return job


def process_document_job(
    session: Session,
    job: AnalysisJob,
    request: ExtractionRequest,
    extractor: DocumentExtractor,
) -> AnalysisJob:
    started = time.perf_counter()
    ocr_provider = job.ocr_provider
    llm_provider = job.llm_provider
    fallback_used = job.fallback_used
    session.rollback()
    try:
        extract_outcome = getattr(extractor, "extract_outcome", None)
        if callable(extract_outcome):
            outcome: ExtractionOutcome = extract_outcome(request)
            extracted = outcome.document
            ocr_provider = outcome.ocr_provider
            llm_provider = outcome.llm_provider
            fallback_used = outcome.fallback_used
        else:
            extracted = extractor.extract(request)
        result = analyze_extracted(extracted)
    except Exception as exc:
        processing_ms = max(0, round((time.perf_counter() - started) * 1000))
        logger.warning(
            "job_processing_exception",
            extra={"job_id": job.id, "exception_type": type(exc).__name__},
        )
        return fail_document_job(
            session,
            job,
            error_code="EXTRACTION_FAILED",
            message="문서에서 회계 정보를 추출하지 못했습니다",
            processing_ms=processing_ms,
        )

    session.refresh(job)
    if job.status != "processing":
        logger.warning(
            "stale_job_completion_ignored",
            extra={"job_id": job.id, "current_status": job.status},
        )
        return job
    job.ocr_provider = ocr_provider
    job.llm_provider = llm_provider
    job.fallback_used = fallback_used
    job.status = "completed"
    job.raw_text = extracted.raw_text
    job.result_json = result.model_dump_json()
    job.error_code = None
    job.error_message = None
    completion_processing_ms = max(0, round((time.perf_counter() - started) * 1000))
    job.processing_ms = completion_processing_ms
    job.completed_at = datetime.now(timezone.utc)
    session.add(job)
    try:
        session.commit()
    except Exception as exc:
        job_id = int(job.id)
        session.rollback()
        logger.error(
            "job_completion_persist_failed",
            extra={"job_id": job_id, "exception_type": type(exc).__name__},
        )
        persisted_job = session.get(AnalysisJob, job_id)
        if persisted_job is None:
            raise
        return fail_document_job(
            session,
            persisted_job,
            error_code="RESULT_PERSIST_FAILED",
            message="분석 결과를 안전하게 저장하지 못했습니다",
            processing_ms=completion_processing_ms,
        )
    session.refresh(job)
    logger.info(
        "job_completed",
        extra={
            "job_id": job.id,
            "ocr_provider": job.ocr_provider,
            "llm_provider": job.llm_provider,
            "fallback_used": job.fallback_used,
        },
    )
    return job


def create_job(
    session: Session,
    user_id: int,
    raw_text: str,
    source_type: str = "text",
    original_filename: str | None = None,
) -> AnalysisJob:
    return create_document_job(
        session,
        user_id,
        ExtractionRequest(raw_text=raw_text),
        ProviderDocumentExtractor(UnavailableOcrProvider(), MockLlmProvider()),
        source_type,
        original_filename,
    )


def create_document_job(
    session: Session,
    user_id: int,
    request: ExtractionRequest,
    extractor: DocumentExtractor,
    source_type: str = "text",
    original_filename: str | None = None,
) -> AnalysisJob:
    job = reserve_document_job(
        session,
        user_id,
        request,
        source_type=source_type,
        original_filename=original_filename,
    )
    return process_document_job(session, job, request, extractor)


def get_job_for_user(session: Session, job_id: int, user: User) -> AnalysisJob | None:
    statement = select(AnalysisJob).where(AnalysisJob.id == job_id)
    if user.is_approver:
        reviewable_jobs = select(VoucherRevision.job_id).join(
            ApprovalRequest,
            ApprovalRequest.revision_id == VoucherRevision.id,
        ).where(
            (ApprovalRequest.status == "pending")
            | (ApprovalRequest.reviewed_by_id == user.id)
        )
        statement = statement.where(
            or_(
                AnalysisJob.user_id == user.id,
                AnalysisJob.id.in_(reviewable_jobs),
            )
        )
    else:
        statement = statement.where(AnalysisJob.user_id == user.id)
    return session.exec(statement).first()


def get_job_for_owner(
    session: Session,
    job_id: int,
    user: User,
    *,
    for_update: bool = False,
) -> AnalysisJob | None:
    """Return an owner-scoped Job without inheriting admin or reviewer access."""
    if for_update:
        locked_user = session.exec(
            select(User)
            .where(User.id == user.id)
            .execution_options(populate_existing=True)
            .with_for_update()
        ).one_or_none()
        if locked_user is None or not locked_user.is_active:
            return None
        user = locked_user
    statement = select(AnalysisJob).where(
        AnalysisJob.id == job_id,
        AnalysisJob.user_id == user.id,
    )
    if for_update:
        statement = statement.execution_options(populate_existing=True).with_for_update()
    return session.exec(statement).first()


def list_jobs(session: Session, user_id: int, limit: int = 50) -> list[AnalysisJob]:
    statement = (
        select(AnalysisJob)
        .where(AnalysisJob.user_id == user_id)
        .order_by(col(AnalysisJob.created_at).desc(), col(AnalysisJob.id).desc())
        .limit(limit)
    )
    return list(session.exec(statement).all())


def count_jobs_today(
    session: Session,
    user_id: int,
    business_timezone: str = "Asia/Seoul",
) -> int:
    local_tz = ZoneInfo(business_timezone)
    local_now = datetime.now(local_tz)
    local_start = datetime(local_now.year, local_now.month, local_now.day, tzinfo=local_tz)
    start = local_start.astimezone(timezone.utc)
    statement = select(func.count()).select_from(UsageEvent).where(
        UsageEvent.user_id == user_id,
        UsageEvent.created_at >= start,
    )
    return int(session.exec(statement).one())


def recover_stale_jobs(
    session: Session,
    user_id: int | None,
    stale_minutes: int,
) -> int:
    """Fail abandoned processing jobs without retrying provider work."""
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=stale_minutes)
    statement = select(AnalysisJob).where(
        AnalysisJob.status == "processing",
        AnalysisJob.processing_started_at < cutoff,
    )
    if user_id is not None:
        statement = statement.where(AnalysisJob.user_id == user_id)
    jobs = list(session.exec(statement.with_for_update()).all())
    for job in jobs:
        job.status = "failed"
        job.error_code = "PROCESS_INTERRUPTED"
        job.error_message = "처리가 중단되어 안전하게 종료했습니다. 새 분석으로 다시 시도해 주세요"
        job.completed_at = datetime.now(timezone.utc)
        session.add(job)
    if jobs:
        session.commit()
        logger.warning("stale_jobs_recovered", extra={"count": len(jobs), "user_id": user_id})
    return len(jobs)


def _lock_active_actor(
    session: Session,
    actor_user_id: int | None,
    *,
    require_admin: bool,
) -> User | None:
    if actor_user_id is None:
        return None
    actor = session.exec(
        select(User)
        .where(User.id == actor_user_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    ).one_or_none()
    if actor is None or not actor.is_active or (require_admin and not actor.is_admin):
        session.rollback()
        message = "active admin actor is required" if require_admin else "active actor is required"
        raise ValueError(message)
    return actor


def _has_revision(session: Session, job_id: int) -> bool:
    return session.exec(
        select(VoucherRevision.id).where(VoucherRevision.job_id == job_id)
    ).first() is not None


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _delete_locked_job(
    session: Session,
    storage: StorageBackend,
    locked_job: AnalysisJob,
    actor_user_id: int | None,
    reason_code: DeletionReason,
) -> None:
    if reason_code not in _DELETION_REASONS:
        session.rollback()
        raise ValueError("invalid deletion reason")
    metadata_json = json.dumps(
        {"reason_code": reason_code},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    locked_job_id = int(locked_job.id)
    objects = []
    if locked_job.source_object_key:
        objects.append(("source", locked_job.source_object_key))
    excel_key = locked_job.excel_object_key or (
        f"users/{locked_job.user_id}/jobs/{locked_job.id}/voucher.xlsx"
    )
    objects.append(("excel", excel_key))

    if locked_job.status != "deleting":
        previous_status = locked_job.status
        locked_job.status = "deleting"
        locked_job.error_code = None
        locked_job.error_message = None
        locked_job.deletion_started_at = datetime.now(timezone.utc)
        session.add(locked_job)
        session.add(
            AuditEvent(
                actor_user_id=actor_user_id,
                action="job.deletion_started",
                subject_type="analysis_job",
                subject_id=locked_job_id,
                before_state=previous_status,
                after_state="deleting",
                metadata_json=metadata_json,
            )
        )
        session.commit()
    else:
        session.commit()

    failed_types: list[str] = []
    for object_type, key in objects:
        try:
            storage.delete(key)
        except Exception as exc:
            failed_types.append(object_type)
            logger.error(
                "storage_delete_failed",
                extra={
                    "job_id": locked_job_id,
                    "object_type": object_type,
                    "exception_type": type(exc).__name__,
                },
            )
    if failed_types:
        session.rollback()
        raise StorageDeleteError(",".join(failed_types))

    final_job = session.exec(
        select(AnalysisJob)
        .where(AnalysisJob.id == locked_job_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    ).one_or_none()
    if final_job is None:
        session.rollback()
        return
    if final_job.status != "deleting":
        session.rollback()
        raise JobDeleteFinalizeError
    session.delete(final_job)
    session.add(
        AuditEvent(
            actor_user_id=actor_user_id,
            action="job.deleted",
            subject_type="analysis_job",
            subject_id=locked_job_id,
            before_state="deleting",
            after_state="deleted",
            metadata_json=metadata_json,
        )
    )
    try:
        session.commit()
    except Exception as exc:
        session.rollback()
        logger.error(
            "job_delete_finalize_failed",
            extra={"job_id": locked_job_id, "exception_type": type(exc).__name__},
        )
        raise JobDeleteFinalizeError from exc
    logger.info("job_deleted", extra={"job_id": locked_job_id})


def delete_job(
    session: Session,
    storage: StorageBackend,
    job: AnalysisJob,
    actor_user_id: int | None,
    *,
    reason_code: DeletionReason = "manual_delete",
) -> None:
    _lock_active_actor(session, actor_user_id, require_admin=False)
    locked_job = session.exec(
        select(AnalysisJob)
        .where(AnalysisJob.id == job.id)
        .execution_options(populate_existing=True)
        .with_for_update()
    ).one_or_none()
    if locked_job is None:
        session.rollback()
        return
    if locked_job.status in {"pending", "processing"}:
        session.rollback()
        raise JobBusyError

    if _has_revision(session, int(locked_job.id)):
        session.rollback()
        raise WorkflowProtectedJobError

    _delete_locked_job(session, storage, locked_job, actor_user_id, reason_code)


def delete_job_if_retention_eligible(
    session: Session,
    storage: StorageBackend,
    job_id: int,
    actor_user_id: int,
    cutoff: datetime,
) -> RetentionDeleteOutcome:
    """Delete only when the complete retention predicate still holds under lock."""
    _lock_active_actor(session, actor_user_id, require_admin=True)
    locked_job = session.exec(
        select(AnalysisJob)
        .where(AnalysisJob.id == job_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    ).one_or_none()
    if locked_job is None:
        session.rollback()
        return "missing"
    terminal_at = locked_job.completed_at or locked_job.created_at
    if (
        locked_job.status not in {"completed", "failed"}
        or _as_utc(terminal_at) >= _as_utc(cutoff)
    ):
        session.rollback()
        return "ineligible"
    if _has_revision(session, int(locked_job.id)):
        session.rollback()
        return "protected"

    _delete_locked_job(
        session,
        storage,
        locked_job,
        actor_user_id,
        "retention_expired",
    )
    return "deleted"


def recover_stale_deletions(
    session: Session,
    storage: StorageBackend,
    stale_minutes: int,
) -> int:
    """Finish previously authorized, interrupted deletions idempotently."""
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=stale_minutes)
    job_ids = list(
        session.exec(
            select(AnalysisJob.id).where(
                AnalysisJob.status == "deleting",
                AnalysisJob.deletion_started_at < cutoff,
            )
        ).all()
    )
    completed = 0
    for job_id in job_ids:
        job = session.get(AnalysisJob, job_id)
        if job is None:
            continue
        try:
            delete_job(
                session,
                storage,
                job,
                actor_user_id=None,
                reason_code="stale_deletion_recovery",
            )
        except (StorageDeleteError, JobDeleteFinalizeError, WorkflowProtectedJobError):
            continue
        completed += 1
    if completed:
        logger.warning("stale_deletions_recovered", extra={"count": completed})
    return completed
