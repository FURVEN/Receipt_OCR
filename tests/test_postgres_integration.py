import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError
from sqlmodel import Session, create_engine, select

from app.db_models import AnalysisJob, AuditEvent, UsageEvent, User, VoucherRevision


POSTGRES_URL = os.getenv("TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="Postgres CI URL is not configured")


@pytest.fixture(scope="module")
def postgres_engine():
    project_root = Path(__file__).resolve().parent.parent
    env = os.environ.copy()
    env["DATABASE_URL"] = str(POSTGRES_URL)
    for target in ("head", "0003", "head"):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade" if target == "head" else "downgrade", target],
            cwd=project_root,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=45,
            check=False,
        )
        assert result.returncode == 0, result.stderr
    engine = create_engine(str(POSTGRES_URL), pool_pre_ping=True)
    yield engine
    engine.dispose()


def test_postgres_enforces_foreign_keys_and_append_only_triggers(postgres_engine):
    with Session(postgres_engine, expire_on_commit=False) as session:
        user = User(email="postgres-audit@example.com", password_hash="hash")
        session.add(user)
        session.commit()
        job = AnalysisJob(user_id=int(user.id), raw_text="evidence", result_json="{}")
        session.add(job)
        session.commit()
        revision = VoucherRevision(
            job_id=int(job.id),
            revision_number=1,
            payload_json="{}",
            content_hash="a" * 64,
            created_by_id=int(user.id),
        )
        audit = AuditEvent(action="test.created", subject_type="test", subject_id=1)
        usage = UsageEvent(
            user_id=int(user.id),
            job_id=int(job.id),
            source_type="text",
        )
        session.add(revision)
        session.add(audit)
        session.add(usage)
        session.commit()

        with pytest.raises(DBAPIError):
            session.execute(
                text("UPDATE voucherrevision SET payload_json = :payload WHERE id = :id"),
                {"payload": '{"tampered":true}', "id": revision.id},
            )
            session.commit()
        session.rollback()

        with pytest.raises(DBAPIError):
            session.execute(text("DELETE FROM auditevent WHERE id = :id"), {"id": audit.id})
            session.commit()
        session.rollback()

        with pytest.raises(DBAPIError):
            session.execute(
                text("UPDATE usageevent SET source_type = :source_type WHERE id = :id"),
                {"source_type": "pdf", "id": usage.id},
            )
            session.commit()
        session.rollback()

        with pytest.raises(DBAPIError):
            session.execute(text("DELETE FROM usageevent WHERE id = :id"), {"id": usage.id})
            session.commit()
        session.rollback()

        duplicate = UsageEvent(
            user_id=int(user.id),
            job_id=int(job.id),
            source_type="text",
        )
        session.add(duplicate)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

        session.delete(job)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

        unprotected_job = AnalysisJob(
            user_id=int(user.id),
            raw_text="deletable evidence",
            result_json="{}",
        )
        session.add(unprotected_job)
        session.commit()
        retained_usage = UsageEvent(
            user_id=int(user.id),
            job_id=int(unprotected_job.id),
            source_type="text",
        )
        session.add(retained_usage)
        session.commit()
        retained_usage_id = int(retained_usage.id)

        session.delete(unprotected_job)
        session.commit()
        assert session.get(UsageEvent, retained_usage_id) is not None


def test_postgres_for_update_lock_is_effective(postgres_engine):
    with Session(postgres_engine, expire_on_commit=False) as setup:
        user = User(email="postgres-lock@example.com", password_hash="hash")
        setup.add(user)
        setup.commit()
        user_id = int(user.id)

    with Session(postgres_engine) as holder, Session(postgres_engine) as contender:
        holder.exec(select(User).where(User.id == user_id).with_for_update()).one()
        with pytest.raises(OperationalError):
            contender.exec(
                select(User).where(User.id == user_id).with_for_update(nowait=True)
            ).one()
        contender.rollback()
