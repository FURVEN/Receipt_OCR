from datetime import datetime, timezone

from sqlmodel import Session, col, func, select

from app.db_models import AnalysisJob, User
from app.services.analyzer import analyze
from app.storage import StorageBackend


def create_job(
    session: Session,
    user_id: int,
    raw_text: str,
    source_type: str = "text",
    original_filename: str | None = None,
) -> AnalysisJob:
    if not raw_text or not raw_text.strip():
        raise ValueError("raw_text is empty")
    try:
        result = analyze(raw_text)
        job = AnalysisJob(
            user_id=user_id,
            status="completed",
            source_type=source_type,
            original_filename=original_filename,
            raw_text=raw_text,
            result_json=result.model_dump_json(),
        )
    except ValueError:
        raise
    except Exception as exc:
        job = AnalysisJob(
            user_id=user_id,
            status="failed",
            source_type=source_type,
            original_filename=original_filename,
            raw_text=raw_text,
            result_json="",
            error_message=str(exc),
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
    if job.source_type == "file":
        keys.append(f"users/{job.user_id}/jobs/{job.id}/source.txt")
    for key in keys:
        try:
            storage.delete(key)
        except Exception:
            pass
    session.delete(job)
    session.commit()
