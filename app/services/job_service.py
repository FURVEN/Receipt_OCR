import logging
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from sqlmodel import Session, col, func, select

from app.db_models import AnalysisJob, User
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
        select(User).where(User.id == user_id).with_for_update()
    ).one_or_none()
    if user is None or not user.is_active:
        raise ValueError("user is unavailable")
    if daily_limit is not None and count_jobs_today(session, user_id, business_timezone) >= daily_limit:
        session.rollback()
        raise DailyLimitExceeded

    started_at = datetime.now(timezone.utc)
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
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    logger.info("job_reserved", extra={"job_id": job.id, "source_type": source_type})
    return job


def fail_document_job(
    session: Session,
    job: AnalysisJob,
    *,
    error_code: str,
    message: str,
) -> AnalysisJob:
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
    try:
        extract_outcome = getattr(extractor, "extract_outcome", None)
        if callable(extract_outcome):
            outcome: ExtractionOutcome = extract_outcome(request)
            extracted = outcome.document
            job.ocr_provider = outcome.ocr_provider
            job.llm_provider = outcome.llm_provider
            job.fallback_used = outcome.fallback_used
        else:
            extracted = extractor.extract(request)
        result = analyze_extracted(extracted)
        job.status = "completed"
        job.raw_text = extracted.raw_text
        job.result_json = result.model_dump_json()
        job.error_code = None
        job.error_message = None
        job.processing_ms = max(0, round((time.perf_counter() - started) * 1000))
        job.completed_at = datetime.now(timezone.utc)
        session.add(job)
        session.commit()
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
    except Exception as exc:
        job.processing_ms = max(0, round((time.perf_counter() - started) * 1000))
        logger.warning(
            "job_processing_exception",
            extra={"job_id": job.id, "exception_type": type(exc).__name__},
        )
        return fail_document_job(
            session,
            job,
            error_code="EXTRACTION_FAILED",
            message="문서에서 회계 정보를 추출하지 못했습니다",
        )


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
    if not user.is_admin:
        statement = statement.where(AnalysisJob.user_id == user.id)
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
    statement = select(func.count()).select_from(AnalysisJob).where(
        AnalysisJob.user_id == user_id,
        AnalysisJob.created_at >= start,
    )
    return int(session.exec(statement).one())


def delete_job(session: Session, storage: StorageBackend, job: AnalysisJob) -> None:
    objects = []
    if job.source_object_key:
        objects.append(("source", job.source_object_key))
    if job.excel_object_key:
        objects.append(("excel", job.excel_object_key))

    failed_types: list[str] = []
    for object_type, key in objects:
        try:
            storage.delete(key)
        except Exception as exc:
            failed_types.append(object_type)
            logger.error(
                "storage_delete_failed",
                extra={
                    "job_id": job.id,
                    "object_type": object_type,
                    "exception_type": type(exc).__name__,
                },
            )
    if failed_types:
        session.rollback()
        raise StorageDeleteError(",".join(failed_types))

    session.delete(job)
    session.commit()
    logger.info("job_deleted", extra={"job_id": job.id})
