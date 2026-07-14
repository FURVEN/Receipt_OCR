from datetime import datetime, timedelta, timezone

from sqlmodel import Session, func, select

from app.db_models import (
    AnalysisJob,
    ApprovalRequest,
    AuditEvent,
    DispatchAttempt,
    UsageEvent,
    User,
    VoucherRevision,
)
from app.services.operations_service import (
    build_operations_snapshot,
    get_user_usage_counts,
)
from tests.conftest import create_user


NOW = datetime(2026, 7, 15, 0, 0, tzinfo=timezone.utc)


def test_operations_snapshot_uses_bounded_safe_aggregates(test_engine):
    admin = create_user(test_engine, "ops-admin@example.com", is_admin=True)
    approver = create_user(test_engine, "ops-approver@example.com", is_approver=True)
    create_user(test_engine, "ops-inactive@example.com", is_active=False)
    with Session(test_engine, expire_on_commit=False) as session:
        completed = AnalysisJob(
            user_id=int(admin.id),
            status="completed",
            raw_text="PRIVATE-COMPLETED",
            result_json="{}",
            created_at=NOW - timedelta(days=2),
        )
        failed = AnalysisJob(
            user_id=int(admin.id),
            status="failed",
            raw_text="PRIVATE-FAILED",
            result_json="{}",
            error_code="EXTRACTION_FAILED",
            ocr_provider="mock",
            llm_provider="mock",
            processing_ms=321,
            created_at=NOW - timedelta(days=1),
        )
        unsafe_failed = AnalysisJob(
            user_id=int(admin.id),
            status="failed",
            raw_text="PRIVATE-UNSAFE",
            result_json="{}",
            error_code="<script>PRIVATE</script>",
            ocr_provider="bad/provider",
            llm_provider="mock",
            processing_ms=-1,
            created_at=NOW - timedelta(hours=1),
        )
        stale = AnalysisJob(
            user_id=int(admin.id),
            status="processing",
            raw_text="PRIVATE-STALE",
            result_json="",
            processing_started_at=NOW - timedelta(minutes=30),
            created_at=NOW - timedelta(minutes=30),
        )
        session.add(completed)
        session.add(failed)
        session.add(unsafe_failed)
        session.add(stale)
        session.commit()
        for job in (completed, failed, unsafe_failed, stale):
            session.add(
                UsageEvent(
                    user_id=int(admin.id),
                    job_id=int(job.id),
                    source_type=job.source_type,
                    created_at=job.created_at,
                )
            )
        revision = VoucherRevision(
            job_id=int(completed.id),
            revision_number=1,
            payload_json="{}",
            content_hash="c" * 64,
            created_by_id=int(admin.id),
        )
        session.add(revision)
        session.commit()
        approval = ApprovalRequest(
            revision_id=int(revision.id),
            requested_by_id=int(admin.id),
            status="pending",
        )
        session.add(approval)
        session.commit()
        session.add(
            DispatchAttempt(
                revision_id=int(revision.id),
                approval_request_id=int(approval.id),
                provider="dry_run",
                idempotency_key="d" * 64,
                status="processing",
                requested_by_id=int(approver.id),
                created_at=NOW - timedelta(minutes=30),
            )
        )
        session.commit()

        snapshot = build_operations_snapshot(
            session,
            window_days=7,
            stale_minutes=15,
            now=NOW,
        )

    assert snapshot.users_total == 3
    assert snapshot.users_active == 2
    assert snapshot.users_inactive == 1
    assert snapshot.active_admins == 1
    assert snapshot.active_approvers == 1
    assert snapshot.stored_jobs_total == 4
    assert snapshot.usage_total == 4
    assert snapshot.attempts_in_window == 4
    assert snapshot.current_jobs_created_in_window == 4
    assert snapshot.failures_in_window == 2
    assert snapshot.pending_approvals == 1
    assert snapshot.maintenance.stale_processing == 1
    assert snapshot.maintenance.stale_dispatching == 1
    assert snapshot.maintenance.total == 2
    assert snapshot.recent_failures[0].error_code == "unknown"
    assert snapshot.recent_failures[0].status == "failed"
    assert snapshot.recent_failures[0].ocr_provider == "unknown"
    assert snapshot.recent_failures[0].processing_ms == 0
    assert all(not hasattr(row, "raw_text") for row in snapshot.recent_failures)


def test_user_usage_counts_distinguish_attempts_from_stored_jobs(test_engine):
    user = create_user(test_engine, "ops-usage@example.com")
    with Session(test_engine, expire_on_commit=False) as session:
        job = AnalysisJob(user_id=int(user.id), raw_text="stored", result_json="{}")
        session.add(job)
        session.commit()
        session.add(
            UsageEvent(
                user_id=int(user.id),
                job_id=int(job.id),
                source_type="text",
                created_at=NOW,
            )
        )
        session.add(
            UsageEvent(
                user_id=int(user.id),
                job_id=9_999,
                source_type="pdf",
                created_at=NOW,
            )
        )
        session.commit()
        counts = get_user_usage_counts(
            session,
            "Asia/Seoul",
            now=NOW,
        )[int(user.id)]

    assert counts.stored_jobs == 1
    assert counts.total_attempts == 2
    assert counts.today_attempts == 2


def test_operations_page_is_admin_only_read_only_and_hides_payloads(
    admin_client,
    test_engine,
):
    owner = create_user(test_engine, "ops-safe@example.com")
    marker = "PRIVATE-OPS-PAYLOAD"
    with Session(test_engine, expire_on_commit=False) as session:
        job = AnalysisJob(
            user_id=int(owner.id),
            status="failed",
            raw_text=marker,
            result_json='{"secret":"PRIVATE-RESULT"}',
            error_code="SAFE_FAILURE",
            original_filename="PRIVATE-FILENAME.pdf",
        )
        session.add(job)
        session.commit()
        before_jobs = session.exec(select(func.count()).select_from(AnalysisJob)).one()
        before_audits = session.exec(select(func.count()).select_from(AuditEvent)).one()

    response = admin_client.get("/admin/operations")
    assert response.status_code == 200
    assert "서비스 운영 현황" in response.text
    assert "실사용 금지" in response.text
    assert "DB가 Postgres가 아니므로" in response.text
    assert marker not in response.text
    assert "PRIVATE-RESULT" not in response.text
    assert "PRIVATE-FILENAME" not in response.text
    assert "SAFE_FAILURE" in response.text
    assert "현재 보관 중 최근 7일 생성" in response.text
    assert "실패 <code>failed</code>" in response.text
    with Session(test_engine) as session:
        assert session.exec(select(func.count()).select_from(AnalysisJob)).one() == before_jobs
        assert session.exec(select(func.count()).select_from(AuditEvent)).one() == before_audits


def test_regular_user_cannot_view_operations(user_client):
    assert user_client.get("/admin/operations").status_code == 403
