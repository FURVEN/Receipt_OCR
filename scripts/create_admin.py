import sys
from getpass import getpass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlmodel import Session, select

from app.auth import hash_password
from app.db import engine
from app.db_models import User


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
            existing.is_admin = True
            existing.is_approver = False
            existing.is_active = True
            existing.password_hash = hash_password(password)
            session.add(existing)
        else:
            session.add(
                User(
                    email=email,
                    password_hash=hash_password(password),
                    is_admin=True,
                )
            )
        session.commit()
    print(f"Admin ready: {email}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
