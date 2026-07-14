import sys

from sqlmodel import Session, select

from app.db_models import AuditEvent, User
from scripts import create_admin
from tests.conftest import create_user


def test_create_admin_audits_existing_approver_role_change(
    test_engine,
    monkeypatch,
):
    user = create_user(
        test_engine,
        "promoted@example.com",
        is_approver=True,
    )
    monkeypatch.setattr(create_admin, "engine", test_engine)
    monkeypatch.setattr(create_admin, "getpass", lambda prompt: "new-password-123")
    monkeypatch.setattr(sys, "argv", ["create_admin.py", "promoted@example.com"])

    assert create_admin.main() == 0

    with Session(test_engine) as session:
        promoted = session.get(User, user.id)
        assert promoted.is_admin is True
        assert promoted.is_approver is False
        assert promoted.is_active is True
        events = list(
            session.exec(
                select(AuditEvent)
                .where(AuditEvent.subject_type == "user", AuditEvent.subject_id == user.id)
                .order_by(AuditEvent.id)
            ).all()
        )
        assert [event.action for event in events] == [
            "user.approver_revoked",
            "user.admin_provisioned",
        ]
        assert all(event.actor_user_id is None for event in events)
        assert events[-1].before_state == "approver"
        assert events[-1].after_state == "admin"
