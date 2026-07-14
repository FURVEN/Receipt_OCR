from sqlmodel import Session, func, select

from app.db_models import AuditEvent
from app.services.audit_policy import parse_safe_audit_metadata
from app.services.audit_service import list_audit_events


def _add_events(test_engine, count: int) -> None:
    with Session(test_engine) as session:
        for index in range(1, count + 1):
            session.add(
                AuditEvent(
                    action=f"test.event_{index}",
                    subject_type="test_subject",
                    subject_id=index,
                    metadata_json='{"provider":"dry_run"}',
                )
            )
        session.commit()


def test_regular_user_cannot_view_audit_log(user_client):
    assert user_client.get("/admin/audit").status_code == 403


def test_audit_cursor_is_bounded_and_stable(test_engine):
    _add_events(test_engine, 60)
    with Session(test_engine) as session:
        first = list_audit_events(session, before_id=None, limit=1_000)
        assert len(first.rows) == 50
        assert [row.id for row in first.rows] == list(range(60, 10, -1))
        assert first.next_cursor == 11

        session.add(
            AuditEvent(
                action="test.newer",
                subject_type="test_subject",
                subject_id=61,
            )
        )
        session.commit()
        second = list_audit_events(session, before_id=first.next_cursor)
        assert [row.id for row in second.rows] == list(range(10, 0, -1))
        assert second.next_cursor is None


def test_admin_audit_hides_unsafe_payloads_and_does_not_mutate(
    admin_client,
    test_engine,
):
    with Session(test_engine) as session:
        session.add(
            AuditEvent(
                action="test.safe_display",
                subject_type="analysis_job",
                subject_id=42,
                revision_hash="a" * 64,
                metadata_json=(
                    '{"provider":"<script>alert(1)</script>",'
                    '"raw_text":"PRIVATE-RECEIPT",'
                    '"storage_key":"users/1/jobs/42/source.pdf"}'
                ),
            )
        )
        session.add(
            AuditEvent(
                action="test.corrupted",
                subject_type="analysis_job",
                subject_id=43,
                metadata_json='{"provider":"LEAK-ME"',
            )
        )
        session.add(
            AuditEvent(
                action="<script>UNSAFE-ACTION</script>",
                subject_type="PRIVATE-SUBJECT/../../",
                subject_id=44,
                before_state="PRIVATE-BEFORE\n",
                after_state="PRIVATE-AFTER<script>",
            )
        )
        session.commit()
        before = session.exec(select(func.count()).select_from(AuditEvent)).one()

    response = admin_client.get("/admin/audit")
    assert response.status_code == 200
    assert "PRIVATE-RECEIPT" not in response.text
    assert "users/1/jobs/42/source.pdf" not in response.text
    assert "LEAK-ME" not in response.text
    assert "UNSAFE-ACTION" not in response.text
    assert "PRIVATE-SUBJECT" not in response.text
    assert "PRIVATE-BEFORE" not in response.text
    assert "PRIVATE-AFTER" not in response.text
    assert "unsupported" in response.text
    assert "<script>alert(1)</script>" not in response.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" not in response.text
    assert "aaaaaaaaaaaa…" in response.text
    assert "a" * 64 not in response.text
    assert 'href="/jobs/42"' not in response.text
    assert "손상되었거나 지원하지 않는 값 숨김" in response.text

    with Session(test_engine) as session:
        after = session.exec(select(func.count()).select_from(AuditEvent)).one()
    assert after == before


def test_admin_audit_paginates_with_id_cursor(admin_client, test_engine):
    _add_events(test_engine, 51)
    first = admin_client.get("/admin/audit")
    assert first.status_code == 200
    assert "/admin/audit?cursor=2" in first.text
    second = admin_client.get("/admin/audit?cursor=2")
    assert second.status_code == 200
    assert "test.event_1" in second.text
    assert "test.event_2" not in second.text


def test_admin_audit_rejects_invalid_cursor(admin_client):
    for cursor in ("0", "-1", "not-a-number", "9223372036854775808"):
        assert admin_client.get(f"/admin/audit?cursor={cursor}").status_code == 400


def test_audit_metadata_only_exposes_bounded_codes_and_booleans():
    safe, discarded = parse_safe_audit_metadata(
        '{"provider":"dry_run","result_code":"DRY_RUN.ACCEPTED-1","fallback_used":false}'
    )
    assert safe == {
        "provider": "dry_run",
        "result_code": "DRY_RUN.ACCEPTED-1",
        "fallback_used": False,
    }
    assert discarded is False

    unsafe, discarded = parse_safe_audit_metadata(
        '{"provider":"dry run","reason_code":"<private>"}'
    )
    assert unsafe == {}
    assert discarded is True


def test_audit_view_labels_every_current_producer_action_and_state(test_engine):
    events = [
        ("approval.requested", None, "pending", "승인 요청"),
        ("approval.approved", "pending", "approved", "승인"),
        ("approval.rejected", "pending", "rejected", "반려"),
        ("dispatch.requested", None, "processing", "모의 전송 요청"),
        ("dispatch.completed", "processing", "dry_run", "모의 전송 완료"),
        (
            "dispatch.reconciliation_required",
            "processing",
            "reconciliation_required",
            "전송 결과 대조 필요",
        ),
        (
            "dispatch.late_failure_observed",
            "dry_run",
            "dry_run",
            "뒤늦은 전송 실패 관찰",
        ),
        (
            "dispatch.late_success_observed",
            "reconciliation_required",
            "reconciliation_required",
            "뒤늦은 전송 성공 관찰",
        ),
        ("job.deletion_started", "completed", "deleting", "분석 삭제 시작"),
        ("job.deleted", "deleting", "deleted", "분석 삭제 완료"),
        ("user.active", "inactive", "active", "계정 활성화"),
        ("user.inactive", "active", "inactive", "계정 비활성화"),
        ("user.admin_provisioned", "approver", "admin", "관리자 계정 준비"),
        ("user.approver_granted", "user", "approver", "승인자 권한 부여"),
        ("user.approver_revoked", "approver", "user", "승인자 권한 회수"),
    ]
    with Session(test_engine) as session:
        for index, (action, before, after, _) in enumerate(events, start=1):
            session.add(
                AuditEvent(
                    action=action,
                    subject_type="analysis_job" if not action.startswith("user.") else "user",
                    subject_id=index,
                    before_state=before,
                    after_state=after,
                )
            )
        session.commit()
        rows = list_audit_events(session, before_id=None).rows

    rows_by_action = {row.action: row for row in rows}
    for action, _, _, expected_label in events:
        row = rows_by_action[action]
        assert row.action_label == expected_label
        assert row.before_state_label != "기타"
        assert row.after_state_label != "기타"
