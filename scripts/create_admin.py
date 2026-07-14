import sys
from getpass import getpass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlmodel import Session, select

from app.auth import hash_password
from app.db import engine
from app.db_models import AuditEvent, User


def _role_state(user: User) -> str:
    if user.is_admin and user.is_approver:
        return "admin_approver"
    if user.is_admin:
        return "admin"
    if user.is_approver:
        return "approver"
    return "user"


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python scripts/create_admin.py <email>")
        return 2
    email = sys.argv[1].strip().lower()
    password = getpass("Admin password: ")
    if len(password) < 8 or len(password.encode("utf-8")) > 72:
        print("Password must be 8 or more characters and at most 72 UTF-8 bytes.")
        return 2
    with Session(engine) as session:
        existing = session.exec(select(User).where(User.email == email)).first()
        if existing:
            before_role = _role_state(existing)
            approver_revoked = existing.is_approver
            existing.is_admin = True
            existing.is_approver = False
            existing.is_active = True
            existing.password_hash = hash_password(password)
            session.add(existing)
            session.flush()
            if approver_revoked:
                session.add(
                    AuditEvent(
                        action="user.approver_revoked",
                        subject_type="user",
                        subject_id=int(existing.id),
                        before_state=before_role,
                        after_state="admin",
                    )
                )
            session.add(
                AuditEvent(
                    action="user.admin_provisioned",
                    subject_type="user",
                    subject_id=int(existing.id),
                    before_state=before_role,
                    after_state="admin",
                )
            )
        else:
            admin = User(
                email=email,
                password_hash=hash_password(password),
                is_admin=True,
            )
            session.add(admin)
            session.flush()
            session.add(
                AuditEvent(
                    action="user.admin_provisioned",
                    subject_type="user",
                    subject_id=int(admin.id),
                    before_state=None,
                    after_state="admin",
                )
            )
        session.commit()
    print(f"Admin ready: {email}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
