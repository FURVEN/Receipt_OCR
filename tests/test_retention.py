from datetime import datetime, timedelta, timezone

from sqlmodel import Session, func, select

from app.db_models import AnalysisJob, AuditEvent, User, VoucherRevision
from app.main import settings
from app.services.job_service import delete_job_if_retention_eligible
from app.services.retention_service import (
    RETENTION_CONFIRMATION_PHRASE,
    RetentionPurgeDisabled,
    build_retention_preview,
    purge_expired_unapproved_jobs,
)
from app.storage import StorageBackend
from tests.conftest import create_user


NOW = datetime(2026, 7, 15, 0, 0, tzinfo=timezone.utc)


def _add_job(
    session: Session,
    user_id: int,
    *,
    status: str = "completed",
    terminal_at: datetime,
    source_key: str | None = None,
    raw_text: str = "private receipt evidence",
) -> AnalysisJob:
    job = AnalysisJob(
        user_id=user_id,
        status=status,
        source_type="text",
        raw_text=raw_text,
        result_json="{}",
        source_object_key=source_key,
        completed_at=terminal_at if status in {"completed", "failed"} else None,
        created_at=terminal_at,
        deletion_started_at=terminal_at if status == "deleting" else None,
        processing_started_at=terminal_at if status == "processing" else None,
    )
    session.add(job)
    session.commit()
    return job


def test_retention_preview_uses_one_bounded_protected_predicate(test_engine):
    owner = create_user(test_engine, "retention-preview@example.com")
    cutoff = NOW - timedelta(days=90)
    with Session(test_engine, expire_on_commit=False) as session:
        oldest = _add_job(
            session,
            int(owner.id),
            status="failed",
            terminal_at=NOW - timedelta(days=120),
        )
        old = _add_job(
            session,
            int(owner.id),
            terminal_at=NOW - timedelta(days=100),
        )
        _add_job(session, int(owner.id), terminal_at=NOW - timedelta(days=20))
        _add_job(
            session,
            int(owner.id),
            status="processing",
            terminal_at=NOW - timedelta(days=120),
        )
        _add_job(
            session,
            int(owner.id),
            status="deleting",
            terminal_at=NOW - timedelta(days=120),
        )
        _add_job(session, int(owner.id), terminal_at=cutoff)
        protected = _add_job(
            session,
            int(owner.id),
            terminal_at=NOW - timedelta(days=110),
        )
        session.add(
            VoucherRevision(
                job_id=int(protected.id),
                revision_number=1,
                payload_json="{}",
                content_hash="a" * 64,
                created_by_id=int(owner.id),
            )
        )
        session.commit()

        preview = build_retention_preview(
            session,
            retention_days=90,
            now=NOW,
            row_limit=1_000,
        )

    assert preview.cutoff == cutoff
    assert preview.eligible_count == 2
    assert [row.job_id for row in preview.rows] == [oldest.id, old.id]
    assert [row.age_days for row in preview.rows] == [120, 100]
    assert all(not hasattr(row, "raw_text") for row in preview.rows)


def test_retention_page_is_admin_only_read_only_and_payload_safe(
    admin_client,
    test_engine,
):
    owner = create_user(test_engine, "retention-safe@example.com")
    marker = "PRIVATE-RETENTION-RECEIPT"
    with Session(test_engine, expire_on_commit=False) as session:
        job = _add_job(
            session,
            int(owner.id),
            terminal_at=datetime.now(timezone.utc) - timedelta(days=120),
            source_key="users/77/jobs/88/private-source.pdf",
            raw_text=marker,
        )
        before_audits = session.exec(select(func.count()).select_from(AuditEvent)).one()
        job_id = int(job.id)

    response = admin_client.get("/admin/retention")
    assert response.status_code == 200
    assert marker not in response.text
    assert "private-source.pdf" not in response.text
    assert f"#{job_id}" in response.text
    assert "읽기 전용" in response.text
    with Session(test_engine) as session:
        assert session.get(AnalysisJob, job_id).status == "completed"
        after_audits = session.exec(select(func.count()).select_from(AuditEvent)).one()
    assert after_audits == before_audits


def test_regular_user_cannot_view_retention_page(user_client):
    assert user_client.get("/admin/retention").status_code == 403


def test_retention_purge_requires_flag_csrf_and_exact_phrase(
    admin_client,
    test_engine,
    monkeypatch,
):
    owner = create_user(test_engine, "retention-guards@example.com")
    with Session(test_engine, expire_on_commit=False) as session:
        job = _add_job(
            session,
            int(owner.id),
            terminal_at=datetime.now(timezone.utc) - timedelta(days=120),
        )
        job_id = int(job.id)

    disabled = admin_client.post(
        "/admin/retention/purge",
        data={"confirmation": RETENTION_CONFIRMATION_PHRASE},
    )
    assert disabled.status_code == 409

    monkeypatch.setattr(settings, "retention_purge_enabled", True)
    wrong_phrase = admin_client.post(
        "/admin/retention/purge",
        data={"confirmation": "PURGE EVERYTHING"},
    )
    assert wrong_phrase.status_code == 400
    missing_csrf = admin_client.post(
        "/admin/retention/purge",
        data={"confirmation": RETENTION_CONFIRMATION_PHRASE},
        auto_csrf=False,
    )
    assert missing_csrf.status_code == 403
    with Session(test_engine) as session:
        assert session.get(AnalysisJob, job_id) is not None
        assert session.exec(select(func.count()).select_from(AuditEvent)).one() == 0


def test_admin_can_apply_enabled_retention_policy(
    admin_client,
    test_engine,
    monkeypatch,
):
    owner = create_user(test_engine, "retention-apply@example.com")
    with Session(test_engine, expire_on_commit=False) as session:
        admin_id = session.exec(
            select(User.id).where(User.email == "admin@example.com")
        ).one()
        job = _add_job(
            session,
            int(owner.id),
            terminal_at=datetime.now(timezone.utc) - timedelta(days=120),
        )
        job_id = int(job.id)

    monkeypatch.setattr(settings, "retention_purge_enabled", True)
    response = admin_client.post(
        "/admin/retention/purge",
        data={"confirmation": RETENTION_CONFIRMATION_PHRASE},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/retention"
    with Session(test_engine) as session:
        assert session.get(AnalysisJob, job_id) is None
        deleted = session.exec(
            select(AuditEvent).where(
                AuditEvent.action == "job.deleted",
                AuditEvent.subject_id == job_id,
            )
        ).one()
        assert deleted.actor_user_id == admin_id
        assert deleted.metadata_json == '{"reason_code":"retention_expired"}'


def test_retention_rechecks_revision_after_preview_under_job_lock(test_engine):
    admin = create_user(test_engine, "retention-race-admin@example.com", is_admin=True)
    owner = create_user(test_engine, "retention-race-owner@example.com")
    with Session(test_engine, expire_on_commit=False) as session:
        job = _add_job(
            session,
            int(owner.id),
            terminal_at=NOW - timedelta(days=120),
        )
        preview = build_retention_preview(session, retention_days=90, now=NOW)
        assert [row.job_id for row in preview.rows] == [job.id]
        session.add(
            VoucherRevision(
                job_id=int(job.id),
                revision_number=1,
                payload_json="{}",
                content_hash="b" * 64,
                created_by_id=int(owner.id),
            )
        )
        session.commit()

        outcome = delete_job_if_retention_eligible(
            session,
            SelectiveFailureStorage("never"),
            int(job.id),
            int(admin.id),
            NOW - timedelta(days=90),
        )
        assert outcome == "protected"
        assert session.get(AnalysisJob, job.id) is not None


class SelectiveFailureStorage(StorageBackend):
    def __init__(self, failure_key: str):
        self.failure_key = failure_key
        self.deleted: list[str] = []

    def save(self, key: str, data: bytes) -> None:
        pass

    def load(self, key: str) -> bytes:
        return b""

    def delete(self, key: str) -> None:
        if key == self.failure_key:
            raise OSError("PRIVATE-STORAGE-ERROR")
        self.deleted.append(key)


def test_retention_batch_continues_after_storage_failure_and_audits_actor(
    test_engine,
    caplog,
):
    admin = create_user(test_engine, "retention-batch-admin@example.com", is_admin=True)
    owner = create_user(test_engine, "retention-batch-owner@example.com")
    with Session(test_engine, expire_on_commit=False) as session:
        first = _add_job(
            session,
            int(owner.id),
            terminal_at=NOW - timedelta(days=130),
            source_key="retention/first.txt",
        )
        failed = _add_job(
            session,
            int(owner.id),
            terminal_at=NOW - timedelta(days=120),
            source_key="retention/fail.txt",
        )
        last = _add_job(
            session,
            int(owner.id),
            terminal_at=NOW - timedelta(days=110),
            source_key="retention/last.txt",
        )
        storage = SelectiveFailureStorage("retention/fail.txt")

        result = purge_expired_unapproved_jobs(
            session,
            storage,
            int(admin.id),
            retention_days=90,
            batch_size=50,
            enabled=True,
            now=NOW,
        )

        assert result.selected == 3
        assert result.attempted == 3
        assert result.deleted == 2
        assert result.storage_failed == 1
        assert session.get(AnalysisJob, first.id) is None
        assert session.get(AnalysisJob, last.id) is None
        assert session.get(AnalysisJob, failed.id).status == "deleting"
        deletion_events = list(
            session.exec(
                select(AuditEvent).where(AuditEvent.action == "job.deletion_started")
            ).all()
        )
        assert len(deletion_events) == 3
        assert all(event.actor_user_id == admin.id for event in deletion_events)
        assert all(event.metadata_json == '{"reason_code":"retention_expired"}' for event in deletion_events)
    assert "PRIVATE-STORAGE-ERROR" not in caplog.text


def test_retention_service_disabled_before_query_or_mutation(session):
    try:
        purge_expired_unapproved_jobs(
            session,
            SelectiveFailureStorage("never"),
            999,
            retention_days=90,
            batch_size=50,
            enabled=False,
            now=NOW,
        )
    except RetentionPurgeDisabled:
        pass
    else:
        raise AssertionError("disabled retention must reject apply")
