from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session, func, select

from app.db_models import (
    AnalysisJob,
    ApprovalRequest,
    AuditEvent,
    DispatchAttempt,
    User,
    VoucherRevision,
)
from app.main import app, settings
from app.services.integration import DryRunPostingAdapter, PostingEnvelope, SubmitResult
from app.services.workflow_service import WorkflowError, request_approval
from app.models import ApprovalSnapshot, VoucherAnalysisResult, VoucherDraft, VoucherLine
from tests.conftest import create_user


def _login(client, email: str) -> None:
    response = client.post(
        "/login",
        data={"email": email, "password": "password123"},
    )
    assert response.status_code == 200


def test_approval_and_dry_run_dispatch_are_audited_and_idempotent(
    client, test_engine, samples, monkeypatch
):
    create_user(test_engine, "requester@example.com")
    create_user(test_engine, "approver@example.com", is_approver=True)
    monkeypatch.setattr(settings, "integration_provider", "dry_run")
    app.state.integration_adapter = DryRunPostingAdapter()

    _login(client, "requester@example.com")
    created = client.post(
        "/jobs",
        data={"raw_text": samples[0]["raw_text"]},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])
    requested = client.post(f"/jobs/{job_id}/approval-request")
    assert requested.status_code == 200
    assert "승인 대기" in requested.text

    client.post("/logout")
    _login(client, "approver@example.com")
    queue = client.get("/approvals")
    assert queue.status_code == 200
    assert "스타벅스 강남점" in queue.text
    assert "OCR 직접 입력" in queue.text
    assert "OCR none" not in queue.text

    with Session(test_engine) as session:
        approval_id = session.exec(select(ApprovalRequest.id)).one()
        revision = session.exec(select(VoucherRevision)).one()
        assert len(revision.content_hash) == 64
        snapshot = ApprovalSnapshot.model_validate_json(revision.payload_json)
        assert snapshot.source_digest
        assert snapshot.destination_provider == "dry_run"
        assert snapshot.validation.status == "valid"

    decided = client.post(
        f"/approvals/{approval_id}/decision",
        data={"decision": "approved", "comment": "원본 대조 완료"},
    )
    assert decided.status_code == 200
    assert "앱 내부 모의 검증" in decided.text
    assert "외부 시스템 미전송" in decided.text

    first = client.post(f"/approvals/{approval_id}/dispatch")
    second = client.post(f"/approvals/{approval_id}/dispatch")
    assert first.status_code == 200
    assert second.status_code == 200

    with Session(test_engine) as session:
        attempts = list(session.exec(select(DispatchAttempt)).all())
        assert len(attempts) == 1
        assert attempts[0].status == "dry_run"
        assert attempts[0].external_reference.startswith("DRY-")
        actions = {event.action for event in session.exec(select(AuditEvent)).all()}
        assert {
            "approval.requested",
            "approval.approved",
            "dispatch.requested",
            "dispatch.completed",
        } <= actions
        assert all(
            samples[0]["raw_text"] not in event.metadata_json
            for event in session.exec(select(AuditEvent)).all()
        )


def test_requester_cannot_approve_own_voucher(client, test_engine, samples):
    create_user(test_engine, "dual-role@example.com", is_approver=True)
    _login(client, "dual-role@example.com")
    created = client.post(
        "/jobs",
        data={"raw_text": samples[0]["raw_text"]},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])
    client.post(f"/jobs/{job_id}/approval-request")
    with Session(test_engine) as session:
        approval_id = session.exec(select(ApprovalRequest.id)).one()

    response = client.post(
        f"/approvals/{approval_id}/decision",
        data={"decision": "approved"},
    )
    assert response.status_code == 400
    assert "자신의 전표를 승인할 수 없습니다" in response.text
    with Session(test_engine) as session:
        assert session.get(ApprovalRequest, approval_id).status == "pending"


def test_regular_user_cannot_open_approval_queue(client, test_engine):
    create_user(test_engine, "regular@example.com")
    _login(client, "regular@example.com")
    response = client.get("/approvals")
    assert response.status_code == 403


def test_approver_can_only_open_jobs_in_the_approval_queue(client, test_engine, samples):
    create_user(test_engine, "requester@example.com")
    create_user(test_engine, "approver@example.com", is_approver=True)
    _login(client, "requester@example.com")
    created = client.post(
        "/jobs",
        data={"raw_text": samples[0]["raw_text"]},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])
    client.post("/logout")
    _login(client, "approver@example.com")
    assert client.get(f"/jobs/{job_id}").status_code == 404

    client.post("/logout")
    _login(client, "requester@example.com")
    client.post(f"/jobs/{job_id}/approval-request")
    client.post("/logout")
    _login(client, "approver@example.com")
    assert client.get(f"/jobs/{job_id}").status_code == 200
    assert client.get(f"/jobs/{job_id}/excel").status_code == 404


def test_fallback_result_is_blocked_from_dispatch(
    client, test_engine, samples, monkeypatch
):
    create_user(test_engine, "requester@example.com")
    create_user(test_engine, "approver@example.com", is_approver=True)
    monkeypatch.setattr(settings, "integration_provider", "dry_run")
    app.state.integration_adapter = DryRunPostingAdapter()
    _login(client, "requester@example.com")
    created = client.post(
        "/jobs",
        data={"raw_text": samples[0]["raw_text"]},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])
    with Session(test_engine) as session:
        job = session.get(AnalysisJob, job_id)
        job.fallback_used = True
        session.add(job)
        session.commit()
    client.post(f"/jobs/{job_id}/approval-request")
    with Session(test_engine) as session:
        approval_id = session.exec(select(ApprovalRequest.id)).one()

    client.post("/logout")
    _login(client, "approver@example.com")
    client.post(
        f"/approvals/{approval_id}/decision",
        data={"decision": "approved"},
    )
    response = client.post(f"/approvals/{approval_id}/dispatch")
    assert response.status_code == 400
    assert "규칙 기반 대체" in response.text
    with Session(test_engine) as session:
        assert session.exec(select(func.count()).select_from(DispatchAttempt)).one() == 0


def test_dry_run_adapter_rejects_unbalanced_voucher():
    voucher = VoucherDraft(
        voucher_date="2026-07-14",
        vendor_name="테스트",
        description="테스트",
        debit_account="소모품비",
        credit_account="미지급금",
        supply_amount=1000,
        vat_amount=0,
        total_amount=1000,
        evidence_type="영수증",
        validation_status="valid",
        memo="",
        lines=[
            VoucherLine(
                line_type="debit",
                account_title="소모품비",
                amount=1000,
                description="테스트",
            ),
            VoucherLine(
                line_type="credit",
                account_title="미지급금",
                amount=900,
                description="테스트",
            ),
        ],
    )
    envelope = PostingEnvelope(revision_id=1, content_hash="a" * 64, voucher=voucher)
    report = DryRunPostingAdapter().validate(envelope)
    assert report.valid is False


def test_audit_events_cannot_be_updated(test_engine):
    with Session(test_engine) as session:
        event = AuditEvent(
            action="test.created",
            subject_type="test",
            subject_id=1,
        )
        session.add(event)
        session.commit()
        event.action = "test.tampered"
        session.add(event)
        with pytest.raises(RuntimeError, match="append-only"):
            session.commit()
        session.rollback()


def test_corrupted_revision_is_blocked_before_approval_decision(
    client, test_engine, samples
):
    create_user(test_engine, "requester-corrupt@example.com")
    create_user(test_engine, "approver-corrupt@example.com", is_approver=True)
    _login(client, "requester-corrupt@example.com")
    created = client.post(
        "/jobs",
        data={"raw_text": samples[0]["raw_text"]},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])
    client.post(f"/jobs/{job_id}/approval-request")
    with Session(test_engine) as session:
        approval_id = session.exec(select(ApprovalRequest.id)).one()
        revision_id = session.exec(select(VoucherRevision.id)).one()
        session.execute(
            text("UPDATE voucherrevision SET payload_json = :payload WHERE id = :id"),
            {"payload": '{"tampered":true}', "id": revision_id},
        )
        session.commit()

    client.post("/logout")
    _login(client, "approver-corrupt@example.com")
    response = client.post(
        f"/approvals/{approval_id}/decision",
        data={"decision": "approved"},
    )
    assert response.status_code == 400
    assert "고정 전표 버전" in response.text
    with Session(test_engine) as session:
        assert session.get(ApprovalRequest, approval_id).status == "pending"


def test_approval_queue_renders_immutable_snapshot_not_changed_job_result(
    client, test_engine, samples
):
    create_user(test_engine, "snapshot-requester@example.com")
    create_user(test_engine, "snapshot-approver@example.com", is_approver=True)
    _login(client, "snapshot-requester@example.com")
    created = client.post(
        "/jobs",
        data={"raw_text": samples[0]["raw_text"]},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])
    client.post(f"/jobs/{job_id}/approval-request")
    with Session(test_engine) as session:
        job = session.get(AnalysisJob, job_id)
        approval_id = session.exec(select(ApprovalRequest.id)).one()
        changed = VoucherAnalysisResult.model_validate_json(job.result_json)
        changed.voucher.vendor_name = "변경된 현재 결과"
        job.result_json = changed.model_dump_json()
        session.add(job)
        session.commit()

    client.post("/logout")
    _login(client, "snapshot-approver@example.com")
    queue = client.get("/approvals")
    assert "스타벅스 강남점" in queue.text
    assert "변경된 현재 결과" not in queue.text
    decision = client.post(
        f"/approvals/{approval_id}/decision",
        data={"decision": "approved"},
    )
    assert decision.status_code == 400
    assert "검토 근거가 변경" in decision.text
    with Session(test_engine) as session:
        assert session.get(ApprovalRequest, approval_id).status == "pending"


def test_only_deciding_reviewer_keeps_access_after_approval(
    client, test_engine, samples
):
    create_user(test_engine, "scope-requester@example.com")
    create_user(test_engine, "scope-reviewer@example.com", is_approver=True)
    create_user(test_engine, "scope-other-reviewer@example.com", is_approver=True)
    _login(client, "scope-requester@example.com")
    created = client.post(
        "/jobs",
        data={"raw_text": samples[0]["raw_text"]},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])
    client.post(f"/jobs/{job_id}/approval-request")
    with Session(test_engine) as session:
        approval_id = session.exec(select(ApprovalRequest.id)).one()

    client.post("/logout")
    _login(client, "scope-reviewer@example.com")
    client.post(
        f"/approvals/{approval_id}/decision",
        data={"decision": "approved"},
    )
    assert client.get(f"/jobs/{job_id}").status_code == 200
    client.post("/logout")
    _login(client, "scope-other-reviewer@example.com")
    assert client.get(f"/jobs/{job_id}").status_code == 404


def test_approval_get_does_not_reconcile_stale_dispatch(
    client, test_engine, samples, monkeypatch
):
    create_user(test_engine, "stale-requester@example.com")
    create_user(test_engine, "stale-reviewer@example.com", is_approver=True)
    monkeypatch.setattr(settings, "integration_provider", "dry_run")
    _login(client, "stale-requester@example.com")
    created = client.post(
        "/jobs",
        data={"raw_text": samples[0]["raw_text"]},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])
    client.post(f"/jobs/{job_id}/approval-request")
    with Session(test_engine) as session:
        approval = session.exec(select(ApprovalRequest)).one()
        revision = session.exec(select(VoucherRevision)).one()
        approval_id = int(approval.id)
        revision_id = int(revision.id)

    client.post("/logout")
    _login(client, "stale-reviewer@example.com")
    client.post(
        f"/approvals/{approval_id}/decision",
        data={"decision": "approved"},
    )
    with Session(test_engine) as session:
        reviewer_id = session.exec(
            select(User.id).where(User.email == "stale-reviewer@example.com")
        ).one()
        attempt = DispatchAttempt(
            revision_id=revision_id,
            approval_request_id=approval_id,
            provider="dry_run",
            idempotency_key="f" * 64,
            requested_by_id=int(reviewer_id),
            created_at=datetime.now(timezone.utc) - timedelta(minutes=30),
        )
        session.add(attempt)
        session.commit()
        attempt_id = int(attempt.id)

    page = client.get("/approvals")
    assert page.status_code == 200
    with Session(test_engine) as session:
        attempt = session.get(DispatchAttempt, attempt_id)
        assert attempt.status == "processing"
        assert attempt.error_code is None
        assert session.exec(
            select(AuditEvent).where(
                AuditEvent.action == "dispatch.reconciliation_required",
                AuditEvent.subject_id == attempt_id,
            )
        ).first() is None


def test_workflow_state_changes_require_csrf(client, test_engine, samples, monkeypatch):
    create_user(test_engine, "csrf-requester@example.com")
    create_user(test_engine, "csrf-reviewer@example.com", is_approver=True)
    monkeypatch.setattr(settings, "integration_provider", "dry_run")
    app.state.integration_adapter = DryRunPostingAdapter()
    _login(client, "csrf-requester@example.com")
    created = client.post(
        "/jobs",
        data={"raw_text": samples[0]["raw_text"]},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])

    missing_request_token = client.post(
        f"/jobs/{job_id}/approval-request",
        data={"confirm_review": "yes"},
        auto_csrf=False,
    )
    assert missing_request_token.status_code == 403
    with Session(test_engine) as session:
        assert session.exec(select(func.count()).select_from(VoucherRevision)).one() == 0

    client.post(f"/jobs/{job_id}/approval-request")
    with Session(test_engine) as session:
        approval_id = session.exec(select(ApprovalRequest.id)).one()

    client.post("/logout")
    _login(client, "csrf-reviewer@example.com")
    missing_decision_token = client.post(
        f"/approvals/{approval_id}/decision",
        data={"decision": "approved", "confirm_decision": "yes"},
        auto_csrf=False,
    )
    assert missing_decision_token.status_code == 403
    with Session(test_engine) as session:
        assert session.get(ApprovalRequest, approval_id).status == "pending"

    client.post(
        f"/approvals/{approval_id}/decision",
        data={"decision": "approved"},
    )
    missing_dispatch_token = client.post(
        f"/approvals/{approval_id}/dispatch",
        data={"confirm_dispatch": "yes"},
        auto_csrf=False,
    )
    assert missing_dispatch_token.status_code == 403
    with Session(test_engine) as session:
        assert session.exec(select(func.count()).select_from(DispatchAttempt)).one() == 0


def test_approval_lock_refreshes_stale_job_state(client, test_engine, samples):
    requester = create_user(test_engine, "stale-identity@example.com")
    _login(client, "stale-identity@example.com")
    created = client.post(
        "/jobs",
        data={"raw_text": samples[0]["raw_text"]},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])

    with Session(test_engine, expire_on_commit=False) as stale_session:
        stale_job = stale_session.get(AnalysisJob, job_id)
        stale_requester = stale_session.get(User, requester.id)
        stale_session.commit()
        with Session(test_engine) as concurrent_session:
            current = concurrent_session.get(AnalysisJob, job_id)
            current.status = "deleting"
            current.deletion_started_at = datetime.now(timezone.utc)
            concurrent_session.add(current)
            concurrent_session.commit()

        with pytest.raises(WorkflowError) as exc_info:
            request_approval(stale_session, stale_job, stale_requester)
        assert exc_info.value.code == "JOB_NOT_READY"
        stale_session.rollback()

    with Session(test_engine) as session:
        assert session.exec(select(func.count()).select_from(VoucherRevision)).one() == 0


def test_late_dispatch_success_cannot_overwrite_reconciliation(
    client,
    test_engine,
    samples,
    monkeypatch,
):
    create_user(test_engine, "late-requester@example.com")
    create_user(test_engine, "late-reviewer@example.com", is_approver=True)
    monkeypatch.setattr(settings, "integration_provider", "dry_run")
    _login(client, "late-requester@example.com")
    created = client.post(
        "/jobs",
        data={"raw_text": samples[0]["raw_text"]},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])
    client.post(f"/jobs/{job_id}/approval-request")
    with Session(test_engine) as session:
        approval_id = session.exec(select(ApprovalRequest.id)).one()

    client.post("/logout")
    _login(client, "late-reviewer@example.com")
    client.post(
        f"/approvals/{approval_id}/decision",
        data={"decision": "approved"},
    )

    class ReconciledDuringSubmitAdapter(DryRunPostingAdapter):
        def submit(self, envelope, idempotency_key):
            with Session(test_engine) as concurrent:
                attempt = concurrent.exec(select(DispatchAttempt)).one()
                attempt.status = "reconciliation_required"
                attempt.error_code = "PROCESS_INTERRUPTED"
                concurrent.add(attempt)
                concurrent.commit()
            return SubmitResult(
                status="dry_run",
                external_reference="DRY-LATE",
                result_code="DRY_RUN_ACCEPTED",
            )

    app.state.integration_adapter = ReconciledDuringSubmitAdapter()
    response = client.post(f"/approvals/{approval_id}/dispatch")
    assert response.status_code == 200
    with Session(test_engine) as session:
        attempt = session.exec(select(DispatchAttempt)).one()
        assert attempt.status == "reconciliation_required"
        actions = [event.action for event in session.exec(select(AuditEvent)).all()]
        assert "dispatch.late_success_observed" in actions
        assert "dispatch.completed" not in actions


def test_source_tampering_after_approval_blocks_dispatch(
    client,
    test_engine,
    samples,
    monkeypatch,
):
    create_user(test_engine, "source-requester@example.com")
    create_user(test_engine, "source-reviewer@example.com", is_approver=True)
    monkeypatch.setattr(settings, "integration_provider", "dry_run")
    app.state.integration_adapter = DryRunPostingAdapter()
    _login(client, "source-requester@example.com")
    created = client.post(
        "/jobs",
        files={"file": ("receipt.txt", samples[0]["raw_text"].encode("utf-8"), "text/plain")},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])
    client.post(f"/jobs/{job_id}/approval-request")
    with Session(test_engine) as session:
        approval_id = session.exec(select(ApprovalRequest.id)).one()
        source_key = session.get(AnalysisJob, job_id).source_object_key

    client.post("/logout")
    _login(client, "source-reviewer@example.com")
    client.post(
        f"/approvals/{approval_id}/decision",
        data={"decision": "approved"},
    )
    app.state.storage.save(source_key, b"tampered after approval")
    response = client.post(f"/approvals/{approval_id}/dispatch")
    assert response.status_code == 400
    assert "원본 증빙의 무결성" in response.text
    with Session(test_engine) as session:
        assert session.exec(select(func.count()).select_from(DispatchAttempt)).one() == 0
