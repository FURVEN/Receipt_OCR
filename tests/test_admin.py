from datetime import datetime, timedelta, timezone

from sqlmodel import Session, select

from app.db_models import (
    AnalysisJob,
    ApprovalRequest,
    AuditEvent,
    DispatchAttempt,
    User,
    VoucherRevision,
)
from app.main import app


def test_regular_user_cannot_access_admin(user_client):
    assert user_client.get("/admin").status_code == 403


def test_admin_can_toggle_user(admin_client, test_engine):
    from tests.conftest import create_user

    user = create_user(test_engine, "toggle@example.com")
    response = admin_client.post(f"/admin/users/{user.id}/toggle-active", follow_redirects=False)
    assert response.status_code == 303
    with Session(test_engine) as session:
        assert session.get(User, user.id).is_active is False
        event = session.exec(
            select(AuditEvent).where(AuditEvent.action == "user.inactive")
        ).one()
        assert event.subject_id == user.id


def test_admin_cannot_deactivate_self(admin_client, test_engine):
    with Session(test_engine) as session:
        admin = session.exec(select(User).where(User.email == "admin@example.com")).one()
        admin_id = admin.id
    response = admin_client.post(f"/admin/users/{admin_id}/toggle-active")
    assert response.status_code == 400


def test_deactivated_existing_session_is_invalidated(user_client, test_engine):
    with Session(test_engine) as session:
        user = session.exec(select(User).where(User.email == "user@example.com")).one()
        user.is_active = False
        session.add(user)
        session.commit()
    response = user_client.get("/dashboard", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"].startswith("/login")


def test_admin_can_grant_and_revoke_separate_approver_role(admin_client, test_engine):
    from tests.conftest import create_user

    user = create_user(test_engine, "approver-role@example.com")
    granted = admin_client.post(
        f"/admin/users/{user.id}/toggle-approver",
        follow_redirects=False,
    )
    assert granted.status_code == 303
    revoked = admin_client.post(
        f"/admin/users/{user.id}/toggle-approver",
        follow_redirects=False,
    )
    assert revoked.status_code == 303
    with Session(test_engine) as session:
        assert session.get(User, user.id).is_approver is False
        actions = [
            event.action
            for event in session.exec(
                select(AuditEvent).where(AuditEvent.subject_id == user.id)
            ).all()
        ]
        assert "user.approver_granted" in actions
        assert "user.approver_revoked" in actions


def test_admin_cannot_grant_self_approver_role(admin_client, test_engine):
    with Session(test_engine) as session:
        admin_id = session.exec(
            select(User.id).where(User.email == "admin@example.com")
        ).one()
    response = admin_client.post(f"/admin/users/{admin_id}/toggle-approver")
    assert response.status_code == 400


def test_admin_maintenance_recovers_inactive_reviewers_stale_dispatch(
    admin_client,
    test_engine,
):
    from tests.conftest import create_user

    requester = create_user(test_engine, "maintenance-requester@example.com")
    reviewer = create_user(
        test_engine,
        "maintenance-reviewer@example.com",
        is_approver=True,
        is_active=False,
    )
    with Session(test_engine, expire_on_commit=False) as session:
        admin_id = session.exec(
            select(User.id).where(User.email == "admin@example.com")
        ).one()
        job = AnalysisJob(
            user_id=int(requester.id),
            status="completed",
            raw_text="evidence",
            result_json="{}",
        )
        session.add(job)
        session.commit()
        revision = VoucherRevision(
            job_id=int(job.id),
            payload_json="{}",
            content_hash="a" * 64,
            created_by_id=int(requester.id),
        )
        session.add(revision)
        session.commit()
        approval = ApprovalRequest(
            revision_id=int(revision.id),
            requested_by_id=int(requester.id),
            status="approved",
            reviewed_by_id=int(reviewer.id),
        )
        session.add(approval)
        session.commit()
        attempt = DispatchAttempt(
            revision_id=int(revision.id),
            approval_request_id=int(approval.id),
            provider="dry_run",
            idempotency_key="b" * 64,
            requested_by_id=int(reviewer.id),
            created_at=datetime.now(timezone.utc) - timedelta(minutes=30),
        )
        session.add(attempt)
        stale_job = AnalysisJob(
            user_id=int(requester.id),
            status="processing",
            raw_text="stale processing evidence",
            processing_started_at=datetime.now(timezone.utc) - timedelta(minutes=30),
        )
        session.add(stale_job)
        fresh_job = AnalysisJob(
            user_id=int(requester.id),
            status="processing",
            raw_text="fresh processing evidence",
            processing_started_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        )
        session.add(fresh_job)
        deleting_job = AnalysisJob(
            user_id=int(requester.id),
            status="deleting",
            raw_text="authorized stale deletion",
            deletion_started_at=datetime.now(timezone.utc) - timedelta(minutes=30),
        )
        session.add(deleting_job)
        session.commit()
        attempt_id = int(attempt.id)
        stale_job_id = int(stale_job.id)
        fresh_job_id = int(fresh_job.id)
        deleting_job_id = int(deleting_job.id)
        deleting_source_key = (
            f"users/{requester.id}/jobs/{deleting_job_id}/source.txt"
        )
        deleting_job.source_object_key = deleting_source_key
        session.add(deleting_job)
        session.commit()
    app.state.storage.save(deleting_source_key, b"authorized stale deletion")
    deleting_source_path = app.state.storage.root / deleting_source_key
    assert deleting_source_path.exists()

    missing_csrf = admin_client.post(
        "/admin/maintenance/reconcile",
        data={"confirm_reconcile": "yes"},
        auto_csrf=False,
    )
    assert missing_csrf.status_code == 403
    with Session(test_engine) as session:
        assert session.get(AnalysisJob, stale_job_id).status == "processing"
        assert session.get(AnalysisJob, fresh_job_id).status == "processing"
        assert session.get(AnalysisJob, deleting_job_id).status == "deleting"
        assert session.get(DispatchAttempt, attempt_id).status == "processing"
        assert deleting_source_path.exists()

    response = admin_client.post("/admin/maintenance/reconcile", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/operations"
    with Session(test_engine) as session:
        recovered_job = session.get(AnalysisJob, stale_job_id)
        assert recovered_job.status == "failed"
        assert recovered_job.error_code == "PROCESS_INTERRUPTED"
        assert session.get(AnalysisJob, fresh_job_id).status == "processing"
        assert session.get(AnalysisJob, deleting_job_id) is None
        assert not deleting_source_path.exists()
        recovered = session.get(DispatchAttempt, attempt_id)
        assert recovered.status == "reconciliation_required"
        assert recovered.error_code == "PROCESS_INTERRUPTED"
        audit = session.exec(
            select(AuditEvent).where(
                AuditEvent.action == "dispatch.reconciliation_required",
                AuditEvent.subject_id == attempt_id,
            )
        ).one()
        assert audit.actor_user_id == admin_id
