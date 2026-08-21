from datetime import timezone

import pytest
from sqlalchemy import event
from sqlmodel import Session, select

from app.db_models import AnalysisJob, UsageEvent, User
from app.services.document_extractor import ExtractionRequest
from app.services.job_service import reserve_document_job


def test_reservation_records_payload_free_usage_event(session):
    user = User(email="usage@example.com", password_hash="hash")
    session.add(user)
    session.commit()

    job = reserve_document_job(
        session,
        int(user.id),
        ExtractionRequest(raw_text="receipt evidence"),
        source_type="text",
    )

    usage = session.exec(select(UsageEvent)).one()
    assert usage.user_id == user.id
    assert usage.job_id == job.id
    assert usage.source_type == "text"
    assert usage.created_at.replace(tzinfo=timezone.utc) == job.processing_started_at
    assert not hasattr(usage, "raw_text")


def test_reservation_rolls_back_job_when_usage_event_insert_fails(session):
    user = User(email="usage-rollback@example.com", password_hash="hash")
    session.add(user)
    session.commit()

    def reject_usage_insert(mapper, connection, target) -> None:
        raise RuntimeError("simulated usage ledger failure")

    event.listen(UsageEvent, "before_insert", reject_usage_insert)
    try:
        with pytest.raises(RuntimeError, match="usage ledger failure"):
            reserve_document_job(
                session,
                int(user.id),
                ExtractionRequest(raw_text="rollback evidence"),
            )
        session.rollback()
    finally:
        event.remove(UsageEvent, "before_insert", reject_usage_insert)

    assert session.exec(select(AnalysisJob)).first() is None
    assert session.exec(select(UsageEvent)).first() is None


def test_usage_events_cannot_be_updated_or_deleted_by_orm(session):
    user = User(email="usage-immutable@example.com", password_hash="hash")
    session.add(user)
    session.commit()
    usage = UsageEvent(user_id=int(user.id), job_id=3001, source_type="pdf")
    session.add(usage)
    session.commit()

    usage.source_type = "text"
    session.add(usage)
    with pytest.raises(RuntimeError, match="append-only"):
        session.commit()
    session.rollback()

    usage = session.get(UsageEvent, usage.id)
    session.delete(usage)
    with pytest.raises(RuntimeError, match="append-only"):
        session.commit()
    session.rollback()
