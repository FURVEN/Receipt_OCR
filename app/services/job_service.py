from datetime import datetime, timezone

from sqlmodel import Session, col, func, select

from app.db_models import AnalysisJob, User
from app.services.analyzer import analyze_extracted
from app.services.document_extractor import (
    DocumentExtractor,
    ExtractionRequest,
    MockLlmProvider,
    ProviderDocumentExtractor,
    UnavailableOcrProvider,
)
from app.storage import StorageBackend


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
    if request.raw_text is not None and not request.raw_text.strip():
        raise ValueError("raw_text is empty")
    if request.raw_text is None and not request.file_data:
        raise ValueError("document input is empty")
    try:
        extracted = extractor.extract(request)
        result = analyze_extracted(extracted)
        job = AnalysisJob(
            user_id=user_id,
            status="completed",
            source_type=source_type,
            original_filename=original_filename,
            raw_text=extracted.raw_text,
            result_json=result.model_dump_json(),
        )
    except Exception:
        job = AnalysisJob(
            user_id=user_id,
            status="failed",
            source_type=source_type,
            original_filename=original_filename,
            raw_text=request.raw_text or "",
            result_json="",
            error_message="문서에서 회계 정보를 추출하지 못했습니다",
        )
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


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


def count_jobs_today(session: Session, user_id: int) -> int:
    now = datetime.now(timezone.utc)
    start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
    statement = select(func.count()).select_from(AnalysisJob).where(
        AnalysisJob.user_id == user_id,
        AnalysisJob.created_at >= start,
    )
    return int(session.exec(statement).one())


def delete_job(session: Session, storage: StorageBackend, job: AnalysisJob) -> None:
    keys = []
    if job.excel_object_key:
        keys.append(job.excel_object_key)
    if job.source_object_key:
        keys.append(job.source_object_key)
    for key in keys:
        try:
            storage.delete(key)
        except Exception:
            pass
    session.delete(job)
    session.commit()
