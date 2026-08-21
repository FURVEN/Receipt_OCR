from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import event, text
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
from app.services.workflow_service import (
    WorkflowError,
    decode_approval_cursor,
    decide_approval,
    list_pending_approvals,
    request_approval,
)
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


def test_approval_queue_uses_bounded_stable_id_cursor(client, test_engine):
    requester = create_user(test_engine, "cursor-requester@example.com")
    approver = create_user(test_engine, "cursor-approver@example.com", is_approver=True)
    with Session(test_engine, expire_on_commit=False) as session:
        job = AnalysisJob(
            user_id=int(requester.id),
            status="completed",
            raw_text="cursor evidence",
            result_json="{}",
        )
        session.add(job)
        session.commit()
        for number in range(1, 52):
            revision = VoucherRevision(
                job_id=int(job.id),
                revision_number=number,
                payload_json="{}",
                content_hash=f"{number:064x}",
                created_by_id=int(requester.id),
            )
            session.add(revision)
            session.flush()
            session.add(
                ApprovalRequest(
                    revision_id=int(revision.id),
                    requested_by_id=int(requester.id),
                )
            )
        session.commit()

        first = list_pending_approvals(session, approver, limit=1_000)
        assert len(first.rows) == 50
        assert [row.id for row in first.rows] == list(range(51, 1, -1))
        assert first.next_cursor == 2
        second = list_pending_approvals(session, approver, before_id=first.next_cursor)
        assert [row.id for row in second.rows] == [1]
        assert second.next_cursor is None

    assert decode_approval_cursor("2") == 2
    _login(client, "cursor-approver@example.com")
    statements: list[str] = []

    def count_statement(connection, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(test_engine, "before_cursor_execute", count_statement)
    try:
        queue = client.get("/approvals")
    finally:
        event.remove(test_engine, "before_cursor_execute", count_statement)
    assert queue.status_code == 200
    assert len(statements) <= 5
    for cursor in ("0", "-1", "bad", "9223372036854775808"):
        assert client.get(f"/approvals?cursor={cursor}").status_code == 400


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
    assert client.post(
        f"/approvals/{approval_id}/decision",
        data={"decision": "approved"},
    ).status_code == 404
    assert client.post(f"/approvals/{approval_id}/dispatch").status_code == 404
    with Session(test_engine) as session:
        approval = session.get(ApprovalRequest, approval_id)
        assert approval.status == "approved"
        assert session.exec(select(func.count()).select_from(DispatchAttempt)).one() == 0
        assert session.exec(
            select(func.count())
            .select_from(AuditEvent)
            .where(AuditEvent.action == "approval.approved")
        ).one() == 1


def test_rejection_validation_and_terminal_state_are_audited(
    client,
    test_engine,
    samples,
):
    create_user(test_engine, "reject-requester@example.com")
    approver = create_user(test_engine, "reject-approver@example.com", is_approver=True)
    _login(client, "reject-requester@example.com")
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
    _login(client, "reject-approver@example.com")
    missing_reason = client.post(
        f"/approvals/{approval_id}/decision",
        data={"decision": "rejected", "comment": ""},
    )
    assert missing_reason.status_code == 400
    too_long = client.post(
        f"/approvals/{approval_id}/decision",
        data={"decision": "rejected", "comment": "가" * 501},
    )
    assert too_long.status_code == 400

    with Session(test_engine, expire_on_commit=False) as session:
        pending = session.get(ApprovalRequest, approval_id)
        locked_approver = session.get(User, approver.id)
        with pytest.raises(WorkflowError) as control_error:
            decide_approval(
                session,
                approval_id,
                locked_approver,
                "rejected",
                "제어\x00문자",
                app.state.storage,
            )
        assert control_error.value.code == "COMMENT_INVALID"
        session.rollback()

    rejected = client.post(
        f"/approvals/{approval_id}/decision",
        data={"decision": "rejected", "comment": "증빙 금액 재확인 필요"},
        follow_redirects=False,
    )
    assert rejected.status_code == 303
    repeated = client.post(
        f"/approvals/{approval_id}/decision",
        data={"decision": "approved"},
    )
    assert repeated.status_code == 400
    with Session(test_engine) as session:
        approval = session.get(ApprovalRequest, approval_id)
        assert approval.status == "rejected"
        assert approval.reviewed_by_id == approver.id
        assert approval.review_comment == "증빙 금액 재확인 필요"
        assert approval.decided_at is not None
        events = list(
            session.exec(
                select(AuditEvent).where(
                    AuditEvent.action.in_(["approval.rejected", "approval.approved"])
                )
            ).all()
        )
        assert [event.action for event in events] == ["approval.rejected"]


def test_service_rejects_invalid_decision_without_state_change(
    client,
    test_engine,
    samples,
):
    requester = create_user(test_engine, "invalid-decision-requester@example.com")
    approver = create_user(test_engine, "invalid-decision-approver@example.com", is_approver=True)
    _login(client, "invalid-decision-requester@example.com")
    created = client.post(
        "/jobs",
        data={"raw_text": samples[0]["raw_text"]},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])
    client.post(f"/jobs/{job_id}/approval-request")
    with Session(test_engine, expire_on_commit=False) as session:
        approval = session.exec(select(ApprovalRequest)).one()
        actor = session.get(User, approver.id)
        with pytest.raises(WorkflowError) as exc_info:
            decide_approval(
                session,
                int(approval.id),
                actor,
                "invalid",  # type: ignore[arg-type]
                "",
                app.state.storage,
            )
        assert exc_info.value.code == "DECISION_INVALID"
        session.rollback()
    with Session(test_engine) as session:
        assert session.exec(select(ApprovalRequest.status)).one() == "pending"
        assert session.exec(
            select(func.count())
            .select_from(AuditEvent)
            .where(AuditEvent.action.in_(["approval.approved", "approval.rejected"]))
        ).one() == 0


def test_adapter_unknown_outcome_is_not_resubmitted(
    client,
    test_engine,
    samples,
    monkeypatch,
):
    create_user(test_engine, "unknown-requester@example.com")
    create_user(test_engine, "unknown-approver@example.com", is_approver=True)
    monkeypatch.setattr(settings, "integration_provider", "dry_run")

    class UnknownOutcomeAdapter(DryRunPostingAdapter):
        def __init__(self):
            self.submit_calls = 0

        def submit(self, envelope, idempotency_key):
            self.submit_calls += 1
            raise RuntimeError("private transport detail")

    adapter = UnknownOutcomeAdapter()
    app.state.integration_adapter = adapter
    _login(client, "unknown-requester@example.com")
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
    _login(client, "unknown-approver@example.com")
    client.post(f"/approvals/{approval_id}/decision", data={"decision": "approved"})

    first = client.post(f"/approvals/{approval_id}/dispatch")
    second = client.post(f"/approvals/{approval_id}/dispatch")
    assert first.status_code == 200
    assert second.status_code == 200
    assert "private transport detail" not in first.text
    assert adapter.submit_calls == 1
    with Session(test_engine) as session:
        attempt = session.exec(select(DispatchAttempt)).one()
        assert attempt.status == "reconciliation_required"
        assert attempt.error_code == "DISPATCH_OUTCOME_UNKNOWN"
        actions = [
            event.action
            for event in session.exec(
                select(AuditEvent).where(
                    AuditEvent.subject_type == "dispatch_attempt",
                    AuditEvent.subject_id == attempt.id,
                )
            ).all()
        ]
        assert actions == ["dispatch.requested", "dispatch.reconciliation_required"]


def test_invalid_stored_result_is_safely_blocked_at_each_workflow_gate(
    client,
    test_engine,
    samples,
    monkeypatch,
):
    create_user(test_engine, "invalid-result-requester@example.com")
    create_user(test_engine, "invalid-result-approver@example.com", is_approver=True)
    monkeypatch.setattr(settings, "integration_provider", "dry_run")
    app.state.integration_adapter = DryRunPostingAdapter()
    _login(client, "invalid-result-requester@example.com")
    created = client.post(
        "/jobs",
        data={"raw_text": samples[0]["raw_text"]},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])
    with Session(test_engine) as session:
        job = session.get(AnalysisJob, job_id)
        valid_result = job.result_json
        job.result_json = "{invalid"
        session.add(job)
        session.commit()
    blocked_request = client.post(f"/jobs/{job_id}/approval-request")
    assert blocked_request.status_code == 400
    assert blocked_request.json()["detail"] == "JOB_RESULT_INVALID"
    with Session(test_engine) as session:
        assert session.exec(select(func.count()).select_from(VoucherRevision)).one() == 0
        job = session.get(AnalysisJob, job_id)
        job.result_json = valid_result
        session.add(job)
        session.commit()

    client.post(f"/jobs/{job_id}/approval-request")
    with Session(test_engine) as session:
        approval_id = session.exec(select(ApprovalRequest.id)).one()
        job = session.get(AnalysisJob, job_id)
        job.result_json = "{invalid"
        session.add(job)
        session.commit()
    client.post("/logout")
    _login(client, "invalid-result-approver@example.com")
    blocked_decision = client.post(
        f"/approvals/{approval_id}/decision",
        data={"decision": "approved"},
    )
    assert blocked_decision.status_code == 400
    assert "저장된 분석 결과" in blocked_decision.text
    with Session(test_engine) as session:
        approval = session.get(ApprovalRequest, approval_id)
        assert approval.status == "pending"
        job = session.get(AnalysisJob, job_id)
        job.result_json = valid_result
        session.add(job)
        session.commit()

    client.post(f"/approvals/{approval_id}/decision", data={"decision": "approved"})
    with Session(test_engine) as session:
        job = session.get(AnalysisJob, job_id)
        job.result_json = "{invalid"
        session.add(job)
        session.commit()
    blocked_dispatch = client.post(f"/approvals/{approval_id}/dispatch")
    assert blocked_dispatch.status_code == 400
    assert "저장된 분석 결과" in blocked_dispatch.text
    with Session(test_engine) as session:
        assert session.exec(select(func.count()).select_from(DispatchAttempt)).one() == 0


def test_legacy_binary_without_digest_is_blocked_from_download_and_approval(
    client,
    test_engine,
    samples,
):
    owner = create_user(test_engine, "legacy-binary@example.com")
    _login(client, "legacy-binary@example.com")
    created = client.post(
        "/jobs",
        data={"raw_text": samples[0]["raw_text"]},
        follow_redirects=False,
    )
    job_id = int(created.headers["location"].rsplit("/", 1)[-1])
    key = f"users/{owner.id}/jobs/{job_id}/source.pdf"
    app.state.storage.save(key, b"%PDF-legacy")
    with Session(test_engine) as session:
        job = session.get(AnalysisJob, job_id)
        job.source_object_key = key
        job.source_digest = None
        session.add(job)
        session.commit()

    source = client.get(f"/jobs/{job_id}/source")
    assert source.status_code == 409
    approval = client.post(f"/jobs/{job_id}/approval-request")
    assert approval.status_code == 400
    assert approval.json()["detail"] == "SOURCE_DIGEST_MISSING"
    with Session(test_engine) as session:
        assert session.exec(select(func.count()).select_from(VoucherRevision)).one() == 0


def test_provider_provenance_change_after_approval_blocks_dispatch(
    client,
    test_engine,
    samples,
    monkeypatch,
):
    create_user(test_engine, "provenance-requester@example.com")
    create_user(test_engine, "provenance-approver@example.com", is_approver=True)
    monkeypatch.setattr(settings, "integration_provider", "dry_run")
    app.state.integration_adapter = DryRunPostingAdapter()
    _login(client, "provenance-requester@example.com")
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
    _login(client, "provenance-approver@example.com")
    client.post(f"/approvals/{approval_id}/decision", data={"decision": "approved"})
    with Session(test_engine) as session:
        job = session.get(AnalysisJob, job_id)
        job.llm_provider = "tampered-provider"
        session.add(job)
        session.commit()

    response = client.post(f"/approvals/{approval_id}/dispatch")
    assert response.status_code == 400
    assert "검토 근거가 변경" in response.text
    with Session(test_engine) as session:
        assert session.exec(select(func.count()).select_from(DispatchAttempt)).one() == 0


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
