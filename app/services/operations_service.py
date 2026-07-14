import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlmodel import Session, col, func, select

from app.db_models import (
    AnalysisJob,
    ApprovalRequest,
    DispatchAttempt,
    UsageEvent,
    User,
)


SAFE_OPERATION_CODE = re.compile(r"[A-Za-z0-9_.-]{1,64}\Z")
RECENT_FAILURE_LIMIT = 20


@dataclass(frozen=True)
class MaintenanceCounts:
    stale_processing: int
    stale_deleting: int
    stale_dispatching: int

    @property
    def total(self) -> int:
        return self.stale_processing + self.stale_deleting + self.stale_dispatching


@dataclass(frozen=True)
class SafeFailureRow:
    job_id: int
    status: str
    error_code: str
    ocr_provider: str
    llm_provider: str
    fallback_used: bool
    processing_ms: int | None
    created_at: datetime


@dataclass(frozen=True)
class UserUsageCounts:
    stored_jobs: int = 0
    total_attempts: int = 0
    today_attempts: int = 0


@dataclass(frozen=True)
class OperationsSnapshot:
    generated_at: datetime
    window_days: int
    users_total: int
    users_active: int
    users_inactive: int
    active_admins: int
    active_approvers: int
    stored_jobs_total: int
    usage_total: int
    attempts_in_window: int
    current_jobs_created_in_window: int
    failures_in_window: int
    pending_approvals: int
    reconciliation_required: int
    status_counts: dict[str, int]
    maintenance: MaintenanceCounts
    recent_failures: list[SafeFailureRow]


def _count(session: Session, model, *conditions) -> int:
    statement = select(func.count()).select_from(model)
    if conditions:
        statement = statement.where(*conditions)
    return int(session.exec(statement).one())


def _safe_code(value: str | None) -> str:
    if value and SAFE_OPERATION_CODE.fullmatch(value):
        return value
    return "unknown"


def get_user_usage_counts(
    session: Session,
    business_timezone: str,
    *,
    now: datetime | None = None,
) -> dict[int, UserUsageCounts]:
    local_tz = ZoneInfo(business_timezone)
    current_time = now or datetime.now(timezone.utc)
    local_now = current_time.astimezone(local_tz)
    local_start = datetime(
        local_now.year,
        local_now.month,
        local_now.day,
        tzinfo=local_tz,
    )
    today_start = local_start.astimezone(timezone.utc)
    stored = {
        int(user_id): int(count)
        for user_id, count in session.exec(
            select(AnalysisJob.user_id, func.count()).group_by(AnalysisJob.user_id)
        ).all()
    }
    total = {
        int(user_id): int(count)
        for user_id, count in session.exec(
            select(UsageEvent.user_id, func.count()).group_by(UsageEvent.user_id)
        ).all()
    }
    today = {
        int(user_id): int(count)
        for user_id, count in session.exec(
            select(UsageEvent.user_id, func.count())
            .where(UsageEvent.created_at >= today_start)
            .group_by(UsageEvent.user_id)
        ).all()
    }
    return {
        user_id: UserUsageCounts(
            stored_jobs=stored.get(user_id, 0),
            total_attempts=total.get(user_id, 0),
            today_attempts=today.get(user_id, 0),
        )
        for user_id in stored.keys() | total.keys() | today.keys()
    }


def get_maintenance_counts(
    session: Session,
    stale_minutes: int,
    *,
    now: datetime | None = None,
) -> MaintenanceCounts:
    current_time = now or datetime.now(timezone.utc)
    cutoff = current_time - timedelta(minutes=stale_minutes)
    return MaintenanceCounts(
        stale_processing=_count(
            session,
            AnalysisJob,
            AnalysisJob.status == "processing",
            AnalysisJob.processing_started_at < cutoff,
        ),
        stale_deleting=_count(
            session,
            AnalysisJob,
            AnalysisJob.status == "deleting",
            AnalysisJob.deletion_started_at < cutoff,
        ),
        stale_dispatching=_count(
            session,
            DispatchAttempt,
            DispatchAttempt.status == "processing",
            DispatchAttempt.created_at < cutoff,
        ),
    )


def build_operations_snapshot(
    session: Session,
    *,
    window_days: int,
    stale_minutes: int,
    now: datetime | None = None,
) -> OperationsSnapshot:
    if not 1 <= window_days <= 90:
        raise ValueError("window_days is out of range")
    current_time = now or datetime.now(timezone.utc)
    window_start = current_time - timedelta(days=window_days)
    status_counts = {
        str(status): int(count)
        for status, count in session.exec(
            select(AnalysisJob.status, func.count())
            .group_by(AnalysisJob.status)
            .order_by(AnalysisJob.status)
        ).all()
    }
    recent_failures = [
        SafeFailureRow(
            job_id=int(job.id),
            status=_safe_code(job.status),
            error_code=_safe_code(job.error_code),
            ocr_provider=_safe_code(job.ocr_provider),
            llm_provider=_safe_code(job.llm_provider),
            fallback_used=bool(job.fallback_used),
            processing_ms=(
                min(max(job.processing_ms, 0), 86_400_000)
                if job.processing_ms is not None
                else None
            ),
            created_at=job.created_at,
        )
        for job in session.exec(
            select(AnalysisJob)
            .where(AnalysisJob.status == "failed")
            .order_by(col(AnalysisJob.created_at).desc(), col(AnalysisJob.id).desc())
            .limit(RECENT_FAILURE_LIMIT)
        ).all()
    ]
    users_total = _count(session, User)
    users_active = _count(session, User, User.is_active.is_(True))
    return OperationsSnapshot(
        generated_at=current_time,
        window_days=window_days,
        users_total=users_total,
        users_active=users_active,
        users_inactive=users_total - users_active,
        active_admins=_count(
            session,
            User,
            User.is_active.is_(True),
            User.is_admin.is_(True),
        ),
        active_approvers=_count(
            session,
            User,
            User.is_active.is_(True),
            User.is_approver.is_(True),
        ),
        stored_jobs_total=sum(status_counts.values()),
        usage_total=_count(session, UsageEvent),
        attempts_in_window=_count(
            session,
            UsageEvent,
            UsageEvent.created_at >= window_start,
        ),
        current_jobs_created_in_window=_count(
            session,
            AnalysisJob,
            AnalysisJob.created_at >= window_start,
        ),
        failures_in_window=_count(
            session,
            AnalysisJob,
            AnalysisJob.status == "failed",
            AnalysisJob.created_at >= window_start,
        ),
        pending_approvals=_count(
            session,
            ApprovalRequest,
            ApprovalRequest.status == "pending",
        ),
        reconciliation_required=_count(
            session,
            DispatchAttempt,
            DispatchAttempt.status == "reconciliation_required",
        ),
        status_counts=status_counts,
        maintenance=get_maintenance_counts(session, stale_minutes, now=current_time),
        recent_failures=recent_failures,
    )
