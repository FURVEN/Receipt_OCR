from sqlmodel import Session, func, select

from app.db_models import AuditEvent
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
        session.commit()
        before = session.exec(select(func.count()).select_from(AuditEvent)).one()

    response = admin_client.get("/admin/audit")
    assert response.status_code == 200
    assert "PRIVATE-RECEIPT" not in response.text
    assert "users/1/jobs/42/source.pdf" not in response.text
    assert "LEAK-ME" not in response.text
    assert "<script>alert(1)</script>" not in response.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in response.text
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
