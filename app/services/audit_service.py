from dataclasses import dataclass
from datetime import datetime

from sqlmodel import Session, col, select

from app.db_models import AuditEvent, User
from app.services.audit_policy import parse_safe_audit_metadata


AUDIT_PAGE_SIZE = 50
MAX_AUDIT_CURSOR = 9_223_372_036_854_775_807
REVISION_HASH_PREFIX_LENGTH = 12


@dataclass(frozen=True)
class AuditViewRow:
    id: int
    created_at: datetime
    action: str
    actor_label: str
    subject_type: str
    subject_id: int
    before_state: str | None
    after_state: str | None
    revision_hash_prefix: str | None
    metadata: dict[str, str | bool]
    metadata_discarded: bool


@dataclass(frozen=True)
class AuditPage:
    rows: list[AuditViewRow]
    next_cursor: int | None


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
                action=event.action,
                actor_label=actor_label,
                subject_type=event.subject_type,
                subject_id=event.subject_id,
                before_state=event.before_state,
                after_state=event.after_state,
                revision_hash_prefix=(
                    event.revision_hash[:REVISION_HASH_PREFIX_LENGTH]
                    if event.revision_hash
                    else None
                ),
                metadata=metadata,
                metadata_discarded=metadata_discarded,
            )
        )
    next_cursor = rows[-1].id if has_next and rows else None
    return AuditPage(rows=rows, next_cursor=next_cursor)
