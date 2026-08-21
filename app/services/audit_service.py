import re
from dataclasses import dataclass
from datetime import datetime

from sqlmodel import Session, col, select

from app.db_models import AuditEvent, User
from app.services.audit_policy import parse_safe_audit_metadata


AUDIT_PAGE_SIZE = 50
MAX_AUDIT_CURSOR = 9_223_372_036_854_775_807
REVISION_HASH_PREFIX_LENGTH = 12
SAFE_AUDIT_CODE = re.compile(r"[a-z0-9_.-]{1,64}\Z")
SAFE_REVISION_HASH = re.compile(r"[a-f0-9]{64}\Z")
ACTION_LABELS = {
    "approval.requested": "승인 요청",
    "approval.approved": "승인",
    "approval.rejected": "반려",
    "dispatch.requested": "모의 전송 요청",
    "dispatch.completed": "모의 전송 완료",
    "dispatch.late_failure_observed": "뒤늦은 전송 실패 관찰",
    "dispatch.late_success_observed": "뒤늦은 전송 성공 관찰",
    "dispatch.reconciliation_required": "전송 결과 대조 필요",
    "job.deletion_started": "분석 삭제 시작",
    "job.deleted": "분석 삭제 완료",
    "user.active": "계정 활성화",
    "user.admin_provisioned": "관리자 계정 준비",
    "user.inactive": "계정 비활성화",
    "user.approver_granted": "승인자 권한 부여",
    "user.approver_revoked": "승인자 권한 회수",
}
SUBJECT_LABELS = {
    "analysis_job": "분석",
    "approval_request": "승인 요청",
    "dispatch_attempt": "모의 전송",
    "user": "사용자",
}
STATE_LABELS = {
    "active": "활성",
    "admin": "관리자",
    "admin_approver": "관리자·승인자 겸직",
    "approved": "승인",
    "approver": "승인자",
    "completed": "완료",
    "deleted": "삭제됨",
    "deleting": "삭제 중",
    "dry_run": "모의 전송 완료",
    "failed": "실패",
    "inactive": "비활성",
    "pending": "대기",
    "processing": "처리 중",
    "reconciliation_required": "수동 대조 필요",
    "rejected": "반려",
    "user": "일반 사용자",
}


@dataclass(frozen=True)
class AuditViewRow:
    id: int
    created_at: datetime
    action: str
    action_label: str
    actor_label: str
    subject_type: str
    subject_label: str
    subject_id: int
    before_state: str | None
    before_state_label: str
    after_state: str | None
    after_state_label: str
    revision_hash_prefix: str | None
    metadata: dict[str, str | bool]
    metadata_discarded: bool


@dataclass(frozen=True)
class AuditPage:
    rows: list[AuditViewRow]
    next_cursor: int | None


def _safe_code(value: str | None) -> str | None:
    if value is None:
        return None
    return value if SAFE_AUDIT_CODE.fullmatch(value) else "unsupported"


def decode_audit_cursor(value: str | None) -> int | None:
    if value is None or value == "":
        return None
    if not value.isascii() or not value.isdigit():
        raise ValueError("invalid audit cursor")
    cursor = int(value)
    if cursor < 1 or cursor > MAX_AUDIT_CURSOR:
        raise ValueError("invalid audit cursor")
    return cursor


def list_audit_events(
    session: Session,
    *,
    before_id: int | None,
    limit: int = AUDIT_PAGE_SIZE,
) -> AuditPage:
    bounded_limit = min(max(limit, 1), AUDIT_PAGE_SIZE)
    statement = select(AuditEvent, User.email).outerjoin(
        User,
        User.id == AuditEvent.actor_user_id,
    )
    if before_id is not None:
        statement = statement.where(AuditEvent.id < before_id)
    records = list(
        session.exec(
            statement.order_by(col(AuditEvent.id).desc()).limit(bounded_limit + 1)
        ).all()
    )
    has_next = len(records) > bounded_limit
    records = records[:bounded_limit]

    rows: list[AuditViewRow] = []
    for event, actor_email in records:
        metadata, metadata_discarded = parse_safe_audit_metadata(event.metadata_json)
        action = _safe_code(event.action) or "unsupported"
        subject_type = _safe_code(event.subject_type) or "unsupported"
        before_state = _safe_code(event.before_state)
        after_state = _safe_code(event.after_state)
        if actor_email:
            actor_label = actor_email
        elif event.actor_user_id is None:
            actor_label = "시스템"
        else:
            actor_label = "삭제된 사용자"
        rows.append(
            AuditViewRow(
                id=int(event.id),
                created_at=event.created_at,
                action=action,
                action_label=ACTION_LABELS.get(action, "기타 감사 이벤트"),
                actor_label=actor_label,
                subject_type=subject_type,
                subject_label=SUBJECT_LABELS.get(subject_type, "기타 대상"),
                subject_id=event.subject_id,
                before_state=before_state,
                before_state_label=STATE_LABELS.get(before_state or "", "—" if before_state is None else "기타"),
                after_state=after_state,
                after_state_label=STATE_LABELS.get(after_state or "", "—" if after_state is None else "기타"),
                revision_hash_prefix=(
                    event.revision_hash[:REVISION_HASH_PREFIX_LENGTH]
                    if event.revision_hash and SAFE_REVISION_HASH.fullmatch(event.revision_hash)
                    else None
                ),
                metadata=metadata,
                metadata_discarded=metadata_discarded,
            )
        )
    next_cursor = rows[-1].id if has_next and rows else None
    return AuditPage(rows=rows, next_cursor=next_cursor)
