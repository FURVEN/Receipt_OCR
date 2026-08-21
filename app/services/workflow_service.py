import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

from sqlmodel import Session, col, func, select

from app.db_models import (
    AnalysisJob,
    ApprovalRequest,
    AuditEvent,
    DispatchAttempt,
    User,
    VoucherRevision,
)
from app.models import ApprovalSnapshot, VoucherAnalysisResult
from app.services.audit_policy import SAFE_AUDIT_METADATA_KEYS
from app.services.integration import ErpPostingAdapter, PostingEnvelope
from app.storage import StorageBackend


logger = logging.getLogger(__name__)
Decision = Literal["approved", "rejected"]
APPROVAL_PAGE_SIZE = 50
MAX_APPROVAL_CURSOR = 9_223_372_036_854_775_807


class WorkflowError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ApprovalPage:
    rows: list[ApprovalRequest]
    next_cursor: int | None


@dataclass(frozen=True)
class ApprovalReviewRecord:
    approval: ApprovalRequest
    revision: VoucherRevision
    job: AnalysisJob
    requester: User
    dispatch: DispatchAttempt | None


def decode_approval_cursor(value: str | None) -> int | None:
    if value is None or value == "":
        return None
    if not value.isascii() or not value.isdigit():
        raise ValueError("invalid approval cursor")
    cursor = int(value)
    if cursor < 1 or cursor > MAX_APPROVAL_CURSOR:
        raise ValueError("invalid approval cursor")
    return cursor


def _lock_actor(session: Session, actor: User, *, approver_required: bool) -> User:
    locked = session.exec(
        select(User)
        .where(User.id == actor.id)
        .execution_options(populate_existing=True)
        .with_for_update()
    ).one_or_none()
    if locked is None or not locked.is_active:
        raise WorkflowError("USER_INACTIVE", "활성 사용자 권한이 필요합니다")
    if approver_required and not locked.is_approver:
        raise WorkflowError("APPROVER_REQUIRED", "승인자 권한이 필요합니다")
    return locked


def _canonical_snapshot(snapshot: ApprovalSnapshot) -> str:
    return json.dumps(
        snapshot.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _content_hash(payload_json: str) -> str:
    return hashlib.sha256(payload_json.encode("utf-8")).hexdigest()


def _source_evidence(
    job: AnalysisJob,
    storage: StorageBackend | None,
) -> tuple[str, str]:
    if job.source_object_key:
        if not job.source_digest:
            raise WorkflowError(
                "SOURCE_DIGEST_MISSING",
                "기존 원본의 무결성 기준이 없어 재분석이 필요합니다",
            )
        if storage is None:
            raise WorkflowError("SOURCE_UNAVAILABLE", "원본 증빙을 검증할 수 없습니다")
        try:
            digest = hashlib.sha256(storage.load(job.source_object_key)).hexdigest()
        except Exception as exc:
            raise WorkflowError("SOURCE_UNAVAILABLE", "원본 증빙을 불러오지 못했습니다") from exc
        kind = "original_binary"
    else:
        digest = _content_hash(job.raw_text)
        kind = "submitted_text" if job.source_digest else "processed_text"
    if job.source_digest and digest != job.source_digest:
        raise WorkflowError("SOURCE_INTEGRITY_FAILED", "원본 증빙의 무결성 검증에 실패했습니다")
    return digest, kind


def _load_job_result(job: AnalysisJob) -> VoucherAnalysisResult:
    try:
        return VoucherAnalysisResult.model_validate_json(job.result_json)
    except (TypeError, ValueError) as exc:
        raise WorkflowError(
            "JOB_RESULT_INVALID",
            "저장된 분석 결과를 검증하지 못했습니다. 새 분석이 필요합니다",
        ) from exc


def _normalize_review_comment(comment: str) -> str:
    normalized = comment.strip()
    if any(
        (ord(character) < 32 and character not in "\r\n\t") or ord(character) == 127
        for character in normalized
    ):
        raise WorkflowError("COMMENT_INVALID", "검토 의견에 허용되지 않는 제어문자가 있습니다")
    if len(normalized) > 500:
        raise WorkflowError("COMMENT_TOO_LONG", "검토 의견은 500자 이하여야 합니다")
    return normalized


def _build_snapshot(
    job: AnalysisJob,
    result: VoucherAnalysisResult,
    destination_provider: str,
    storage: StorageBackend | None,
) -> ApprovalSnapshot:
    source_digest, source_digest_kind = _source_evidence(job, storage)
    return ApprovalSnapshot(
        voucher=result.voucher,
        validation=result.validation,
        missing_fields=result.extracted.missing_fields,
        fallback_used=job.fallback_used,
        ocr_provider=job.ocr_provider,
        llm_provider=job.llm_provider,
        source_digest=source_digest,
        source_digest_kind=source_digest_kind,
        destination_provider=destination_provider,
    )


def load_revision_snapshot(revision: VoucherRevision) -> ApprovalSnapshot:
    try:
        snapshot = ApprovalSnapshot.model_validate_json(revision.payload_json)
    except ValueError as exc:
        raise WorkflowError("REVISION_CORRUPTED", "고정 전표 버전을 검증하지 못했습니다") from exc
    if _content_hash(_canonical_snapshot(snapshot)) != revision.content_hash:
        raise WorkflowError("REVISION_CORRUPTED", "고정 전표 버전의 무결성 검증에 실패했습니다")
    return snapshot


def _record_audit(
    session: Session,
    *,
    actor_user_id: int | None,
    action: str,
    subject_type: str,
    subject_id: int,
    revision_hash: str | None = None,
    before_state: str | None = None,
    after_state: str | None = None,
    metadata: dict[str, str | bool] | None = None,
) -> None:
    metadata = metadata or {}
    unexpected = set(metadata) - SAFE_AUDIT_METADATA_KEYS
    if unexpected:
        raise ValueError("unsafe audit metadata key")
    for value in metadata.values():
        if isinstance(value, str) and (len(value) > 64 or any(ord(char) < 32 for char in value)):
            raise ValueError("unsafe audit metadata value")
    session.add(
        AuditEvent(
            actor_user_id=actor_user_id,
            action=action,
            subject_type=subject_type,
            subject_id=subject_id,
            revision_hash=revision_hash,
            before_state=before_state,
            after_state=after_state,
            metadata_json=json.dumps(
                metadata,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
    )


def request_approval(
    session: Session,
    job: AnalysisJob,
    requester: User,
    destination_provider: str = "dry_run",
    storage: StorageBackend | None = None,
) -> ApprovalRequest:
    requester = _lock_actor(session, requester, approver_required=False)
    locked_job = session.exec(
        select(AnalysisJob)
        .where(AnalysisJob.id == job.id)
        .execution_options(populate_existing=True)
        .with_for_update()
    ).one_or_none()
    if locked_job is None or locked_job.user_id != requester.id:
        raise WorkflowError("JOB_NOT_FOUND", "승인 요청할 분석을 찾을 수 없습니다")
    job = locked_job
    if job.status != "completed" or not job.result_json:
        raise WorkflowError("JOB_NOT_READY", "완료된 분석만 승인 요청할 수 있습니다")
    result = _load_job_result(job)
    snapshot = _build_snapshot(job, result, destination_provider, storage)
    payload_json = _canonical_snapshot(snapshot)
    content_hash = _content_hash(payload_json)
    revision = session.exec(
        select(VoucherRevision).where(
            VoucherRevision.job_id == job.id,
            VoucherRevision.content_hash == content_hash,
        )
    ).one_or_none()
    if revision is None:
        latest_number = session.exec(
            select(func.max(VoucherRevision.revision_number)).where(
                VoucherRevision.job_id == job.id
            )
        ).one()
        revision = VoucherRevision(
            job_id=int(job.id),
            revision_number=int(latest_number or 0) + 1,
            payload_json=payload_json,
            content_hash=content_hash,
            created_by_id=int(requester.id),
        )
        session.add(revision)
        session.flush()

    approval = session.exec(
        select(ApprovalRequest).where(ApprovalRequest.revision_id == revision.id)
    ).one_or_none()
    if approval is not None:
        return approval

    approval = ApprovalRequest(
        revision_id=int(revision.id),
        requested_by_id=int(requester.id),
    )
    session.add(approval)
    session.flush()
    _record_audit(
        session,
        actor_user_id=int(requester.id),
        action="approval.requested",
        subject_type="approval_request",
        subject_id=int(approval.id),
        revision_hash=content_hash,
        before_state=None,
        after_state="pending",
        metadata={
            "fallback_used": job.fallback_used,
            "validation_status": result.validation.status,
        },
    )
    session.commit()
    session.refresh(approval)
    logger.info("approval_requested", extra={"approval_id": approval.id, "job_id": job.id})
    return approval


def decide_approval(
    session: Session,
    approval_id: int,
    approver: User,
    decision: Decision,
    comment: str = "",
    storage: StorageBackend | None = None,
) -> ApprovalRequest:
    approver = _lock_actor(session, approver, approver_required=True)
    if decision not in {"approved", "rejected"}:
        raise WorkflowError("DECISION_INVALID", "지원하지 않는 승인 결정입니다")
    approval = session.exec(
        select(ApprovalRequest)
        .where(ApprovalRequest.id == approval_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    ).one_or_none()
    if approval is None:
        raise WorkflowError("APPROVAL_NOT_FOUND", "승인 요청을 찾을 수 없습니다")
    if approval.status != "pending" and approval.reviewed_by_id != approver.id:
        raise WorkflowError("APPROVAL_NOT_FOUND", "승인 요청을 찾을 수 없습니다")
    if approval.status != "pending":
        raise WorkflowError("APPROVAL_ALREADY_DECIDED", "이미 처리된 승인 요청입니다")
    if approval.requested_by_id == approver.id:
        raise WorkflowError("SELF_APPROVAL_FORBIDDEN", "요청자는 자신의 전표를 승인할 수 없습니다")
    comment = _normalize_review_comment(comment)
    if decision == "rejected" and not comment:
        raise WorkflowError("REJECTION_REASON_REQUIRED", "반려 사유를 입력해 주세요")

    revision = session.get(VoucherRevision, approval.revision_id)
    if revision is None:
        raise WorkflowError("REVISION_NOT_FOUND", "전표 스냅샷을 찾을 수 없습니다")
    snapshot = load_revision_snapshot(revision)
    job = session.exec(
        select(AnalysisJob)
        .where(AnalysisJob.id == revision.job_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    ).one_or_none()
    if job is None or job.status != "completed" or not job.result_json:
        raise WorkflowError("JOB_NOT_READY", "완료된 분석을 찾을 수 없습니다")
    result = _load_job_result(job)
    current_snapshot = _build_snapshot(
        job,
        result,
        snapshot.destination_provider,
        storage,
    )
    if _content_hash(_canonical_snapshot(current_snapshot)) != revision.content_hash:
        raise WorkflowError("REVISION_CHANGED", "승인 요청 이후 검토 근거가 변경되었습니다")
    approval.status = decision
    approval.reviewed_by_id = int(approver.id)
    approval.review_comment = comment or None
    approval.decided_at = datetime.now(timezone.utc)
    session.add(approval)
    _record_audit(
        session,
        actor_user_id=int(approver.id),
        action=f"approval.{decision}",
        subject_type="approval_request",
        subject_id=int(approval.id),
        revision_hash=revision.content_hash,
        before_state="pending",
        after_state=decision,
        metadata={"reason_code": "manual_review"},
    )
    session.commit()
    session.refresh(approval)
    logger.info(
        "approval_decided",
        extra={"approval_id": approval.id, "decision": decision},
    )
    return approval


def dispatch_approved_revision(
    session: Session,
    approval_id: int,
    actor: User,
    adapter: ErpPostingAdapter,
    storage: StorageBackend | None = None,
) -> DispatchAttempt:
    actor = _lock_actor(session, actor, approver_required=True)
    approval = session.exec(
        select(ApprovalRequest)
        .where(ApprovalRequest.id == approval_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    ).one_or_none()
    if approval is None:
        raise WorkflowError("APPROVAL_NOT_FOUND", "승인 요청을 찾을 수 없습니다")
    if approval.reviewed_by_id is not None and approval.reviewed_by_id != actor.id:
        raise WorkflowError("APPROVAL_NOT_FOUND", "승인 요청을 찾을 수 없습니다")
    if approval.status != "approved":
        raise WorkflowError("APPROVAL_REQUIRED", "승인된 전표만 전송할 수 있습니다")
    revision = session.get(VoucherRevision, approval.revision_id)
    if revision is None:
        raise WorkflowError("REVISION_NOT_FOUND", "전표 스냅샷을 찾을 수 없습니다")
    snapshot = load_revision_snapshot(revision)
    job = session.get(AnalysisJob, revision.job_id)
    if job is None or job.status != "completed":
        raise WorkflowError("JOB_NOT_READY", "완료된 분석을 찾을 수 없습니다")
    result = _load_job_result(job)
    current_snapshot = _build_snapshot(
        job,
        result,
        snapshot.destination_provider,
        storage,
    )
    if _content_hash(_canonical_snapshot(current_snapshot)) != revision.content_hash:
        raise WorkflowError("REVISION_CHANGED", "승인 이후 검토 근거가 변경되었습니다")
    if snapshot.destination_provider != adapter.name:
        raise WorkflowError(
            "DESTINATION_CHANGED",
            "승인된 모의 검증 목적지와 현재 처리 방식이 다릅니다. 다시 승인 요청해 주세요",
        )
    if snapshot.fallback_used or snapshot.validation.status != "valid" or snapshot.missing_fields:
        raise WorkflowError(
            "MANUAL_REVIEW_BLOCK",
            "규칙 기반 대체·금액 불일치·누락 필드가 있는 전표는 모의 검증할 수 없습니다",
        )
    if adapter.name == "disabled":
        raise WorkflowError("INTEGRATION_DISABLED", "외부 전송이 비활성화되어 있습니다")

    idempotency_key = hashlib.sha256(
        f"{adapter.name}:{revision.id}:{revision.content_hash}".encode("utf-8")
    ).hexdigest()
    existing = session.exec(
        select(DispatchAttempt).where(
            DispatchAttempt.idempotency_key == idempotency_key
        )
    ).one_or_none()
    if existing is not None:
        return existing

    envelope = PostingEnvelope(
        revision_id=int(revision.id),
        content_hash=revision.content_hash,
        voucher=snapshot.voucher,
    )
    report = adapter.validate(envelope)
    if not report.valid:
        raise WorkflowError("ADAPTER_VALIDATION_FAILED", "; ".join(report.messages))
    attempt = DispatchAttempt(
        revision_id=int(revision.id),
        approval_request_id=int(approval.id),
        provider=adapter.name,
        idempotency_key=idempotency_key,
        requested_by_id=int(actor.id),
    )
    session.add(attempt)
    session.flush()
    _record_audit(
        session,
        actor_user_id=int(actor.id),
        action="dispatch.requested",
        subject_type="dispatch_attempt",
        subject_id=int(attempt.id),
        revision_hash=revision.content_hash,
        before_state=None,
        after_state="processing",
        metadata={"provider": adapter.name},
    )
    attempt_id = int(attempt.id)
    session.commit()

    try:
        submit_result = adapter.submit(envelope, idempotency_key)
    except Exception as exc:
        session.expire_all()
        attempt = session.exec(
            select(DispatchAttempt)
            .where(DispatchAttempt.id == attempt_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        ).one()
        if attempt.status != "processing":
            _record_audit(
                session,
                actor_user_id=int(actor.id),
                action="dispatch.late_failure_observed",
                subject_type="dispatch_attempt",
                subject_id=attempt_id,
                revision_hash=revision.content_hash,
                before_state=attempt.status,
                after_state=attempt.status,
                metadata={"provider": adapter.name, "reason_code": type(exc).__name__},
            )
            session.commit()
            logger.warning(
                "dispatch_late_failure_ignored",
                extra={"dispatch_id": attempt.id, "current_status": attempt.status},
            )
            return attempt
        attempt.status = "reconciliation_required"
        attempt.error_code = "DISPATCH_OUTCOME_UNKNOWN"
        attempt.completed_at = datetime.now(timezone.utc)
        _record_audit(
            session,
            actor_user_id=int(actor.id),
            action="dispatch.reconciliation_required",
            subject_type="dispatch_attempt",
            subject_id=int(attempt.id),
            revision_hash=revision.content_hash,
            before_state="processing",
            after_state="reconciliation_required",
            metadata={"provider": adapter.name, "reason_code": type(exc).__name__},
        )
    else:
        session.expire_all()
        attempt = session.exec(
            select(DispatchAttempt)
            .where(DispatchAttempt.id == attempt_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        ).one()
        if attempt.status != "processing":
            _record_audit(
                session,
                actor_user_id=int(actor.id),
                action="dispatch.late_success_observed",
                subject_type="dispatch_attempt",
                subject_id=attempt_id,
                revision_hash=revision.content_hash,
                before_state=attempt.status,
                after_state=attempt.status,
                metadata={"provider": adapter.name, "result_code": submit_result.result_code},
            )
            session.commit()
            logger.warning(
                "dispatch_late_success_ignored",
                extra={"dispatch_id": attempt.id, "current_status": attempt.status},
            )
            return attempt
        attempt.status = submit_result.status
        attempt.external_reference = submit_result.external_reference
        attempt.completed_at = datetime.now(timezone.utc)
        _record_audit(
            session,
            actor_user_id=int(actor.id),
            action="dispatch.completed",
            subject_type="dispatch_attempt",
            subject_id=int(attempt.id),
            revision_hash=revision.content_hash,
            before_state="processing",
            after_state=attempt.status,
            metadata={
                "provider": adapter.name,
                "result_code": submit_result.result_code,
            },
        )
    session.add(attempt)
    session.commit()
    session.refresh(attempt)
    logger.info(
        "dispatch_finished",
        extra={"dispatch_id": attempt.id, "provider": adapter.name, "status": attempt.status},
    )
    return attempt


def reconcile_stale_dispatches(
    session: Session,
    actor: User | None,
    stale_minutes: int,
) -> int:
    """Move interrupted dispatches to manual reconciliation without retrying."""
    if actor is not None and (
        not actor.is_active or (not actor.is_approver and not actor.is_admin)
    ):
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=stale_minutes)
    statement = (
        select(DispatchAttempt)
        .join(
            ApprovalRequest,
            ApprovalRequest.id == DispatchAttempt.approval_request_id,
        )
        .where(
            DispatchAttempt.status == "processing",
            DispatchAttempt.created_at < cutoff,
        )
    )
    if actor is not None and not actor.is_admin:
        statement = statement.where(ApprovalRequest.reviewed_by_id == actor.id)
    attempts = list(
        session.exec(
            statement.with_for_update()
        ).all()
    )
    for attempt in attempts:
        attempt.status = "reconciliation_required"
        attempt.error_code = "PROCESS_INTERRUPTED"
        attempt.completed_at = datetime.now(timezone.utc)
        session.add(attempt)
        revision = session.get(VoucherRevision, attempt.revision_id)
        _record_audit(
            session,
            actor_user_id=int(actor.id) if actor is not None else None,
            action="dispatch.reconciliation_required",
            subject_type="dispatch_attempt",
            subject_id=int(attempt.id),
            revision_hash=revision.content_hash if revision else None,
            before_state="processing",
            after_state="reconciliation_required",
            metadata={"provider": attempt.provider, "reason_code": "stale_processing"},
        )
    if attempts:
        session.commit()
        logger.warning(
            "stale_dispatches_reconciled",
            extra={"count": len(attempts), "actor_id": actor.id if actor else None},
        )
    return len(attempts)


def get_job_workflow(
    session: Session,
    job_id: int,
) -> tuple[VoucherRevision | None, ApprovalRequest | None, DispatchAttempt | None]:
    revision = session.exec(
        select(VoucherRevision)
        .where(VoucherRevision.job_id == job_id)
        .order_by(col(VoucherRevision.revision_number).desc())
    ).first()
    if revision is None:
        return None, None, None
    approval = session.exec(
        select(ApprovalRequest).where(ApprovalRequest.revision_id == revision.id)
    ).one_or_none()
    dispatch = None
    if approval is not None:
        dispatch = session.exec(
            select(DispatchAttempt)
            .where(DispatchAttempt.approval_request_id == approval.id)
            .order_by(col(DispatchAttempt.created_at).desc())
        ).first()
    return revision, approval, dispatch


def list_pending_approvals(
    session: Session,
    approver: User,
    *,
    before_id: int | None = None,
    limit: int = APPROVAL_PAGE_SIZE,
) -> ApprovalPage:
    if not approver.is_active or not approver.is_approver:
        return ApprovalPage(rows=[], next_cursor=None)
    bounded_limit = min(max(limit, 1), APPROVAL_PAGE_SIZE)
    statement = select(ApprovalRequest).where(
        (ApprovalRequest.status == "pending")
        | (ApprovalRequest.reviewed_by_id == approver.id)
    )
    if before_id is not None:
        statement = statement.where(ApprovalRequest.id < before_id)
    approvals = list(
        session.exec(
            statement.order_by(col(ApprovalRequest.id).desc()).limit(bounded_limit + 1)
        ).all()
    )
    has_next = len(approvals) > bounded_limit
    rows = approvals[:bounded_limit]
    next_cursor = int(rows[-1].id) if has_next and rows else None
    return ApprovalPage(rows=rows, next_cursor=next_cursor)


def load_approval_review_records(
    session: Session,
    approvals: list[ApprovalRequest],
) -> list[ApprovalReviewRecord]:
    """Load one bounded approval page without per-row database round trips."""
    approval_ids = [int(approval.id) for approval in approvals if approval.id is not None]
    if not approval_ids:
        return []

    joined = session.exec(
        select(ApprovalRequest, VoucherRevision, AnalysisJob, User)
        .join(VoucherRevision, VoucherRevision.id == ApprovalRequest.revision_id)
        .join(AnalysisJob, AnalysisJob.id == VoucherRevision.job_id)
        .join(User, User.id == ApprovalRequest.requested_by_id)
        .where(col(ApprovalRequest.id).in_(approval_ids))
    ).all()
    dispatches = session.exec(
        select(DispatchAttempt)
        .where(col(DispatchAttempt.approval_request_id).in_(approval_ids))
        .order_by(
            col(DispatchAttempt.approval_request_id),
            col(DispatchAttempt.created_at).desc(),
            col(DispatchAttempt.id).desc(),
        )
    ).all()
    latest_dispatch: dict[int, DispatchAttempt] = {}
    for dispatch in dispatches:
        latest_dispatch.setdefault(int(dispatch.approval_request_id), dispatch)

    by_approval_id = {
        int(approval.id): ApprovalReviewRecord(
            approval=approval,
            revision=revision,
            job=job,
            requester=requester,
            dispatch=latest_dispatch.get(int(approval.id)),
        )
        for approval, revision, job, requester in joined
    }
    return [
        by_approval_id[approval_id]
        for approval_id in approval_ids
        if approval_id in by_approval_id
    ]
