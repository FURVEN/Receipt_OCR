import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event, Lock

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError
from sqlmodel import Session, create_engine, select

from app.db_models import (
    AnalysisJob,
    ApprovalRequest,
    AuditEvent,
    DispatchAttempt,
    UsageEvent,
    User,
    VoucherRevision,
)
from app.services.integration import DryRunPostingAdapter, SubmitResult
from app.services.document_extractor import ExtractionRequest
from app.services.job_service import (
    DailyLimitExceeded,
    create_job,
    delete_job_if_retention_eligible,
    reserve_document_job,
)
from app.services.workflow_service import (
    WorkflowError,
    decide_approval,
    dispatch_approved_revision,
    request_approval,
)
from app.storage import StorageBackend


POSTGRES_URL = os.getenv("TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="Postgres CI URL is not configured")
VALID_RECEIPT_TEXT = """[영수증]
스타벅스 강남점
거래일자: 2026-07-01
품목: 커피, 샌드위치
공급가액: 18,182
부가세: 1,818
합계금액: 20,000
결제수단: 법인카드"""


@pytest.fixture(scope="module")
def postgres_engine():
    project_root = Path(__file__).resolve().parent.parent
    env = os.environ.copy()
    env["DATABASE_URL"] = str(POSTGRES_URL)
    for command, target in (
        ("upgrade", "head"),
        ("downgrade", "0003"),
        ("upgrade", "0004"),
    ):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", command, target],
            cwd=project_root,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=45,
            check=False,
        )
        assert result.returncode == 0, result.stderr

    migration_engine = create_engine(str(POSTGRES_URL), pool_pre_ping=True)
    with Session(migration_engine, expire_on_commit=False) as session:
        user = User(email="postgres-migration-backfill@example.com", password_hash="hash")
        session.add(user)
        session.commit()
        session.add(
            AnalysisJob(
                user_id=int(user.id),
                status="completed",
                source_type="file",
                raw_text="legacy evidence",
                result_json="{}",
            )
        )
        session.commit()
    migration_engine.dispose()

    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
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


def test_postgres_migration_backfills_usage_and_reviewer_index(postgres_engine):
    with Session(postgres_engine) as session:
        user = session.exec(
            select(User).where(User.email == "postgres-migration-backfill@example.com")
        ).one()
        job = session.exec(
            select(AnalysisJob).where(AnalysisJob.user_id == user.id)
        ).one()
        usage = session.exec(
            select(UsageEvent).where(UsageEvent.job_id == job.id)
        ).one()

    assert usage.user_id == user.id
    assert usage.source_type == "file"
    indexes = {item["name"] for item in inspect(postgres_engine).get_indexes("approvalrequest")}
    assert "ix_approvalrequest_reviewed_by_id" in indexes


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


def test_postgres_concurrent_daily_limit_reservations_converge_once(postgres_engine):
    with Session(postgres_engine, expire_on_commit=False) as setup:
        user = User(email="postgres-quota-race@example.com", password_hash="hash")
        setup.add(user)
        setup.commit()
        user_id = int(user.id)

    start = Event()

    def reserve(number: int) -> str:
        with Session(postgres_engine) as session:
            assert start.wait(timeout=5)
            try:
                reserve_document_job(
                    session,
                    user_id,
                    ExtractionRequest(raw_text=f"receipt evidence {number}"),
                    daily_limit=1,
                )
            except DailyLimitExceeded:
                return "limited"
            return "reserved"

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(reserve, number) for number in (1, 2)]
        start.set()
        outcomes = [future.result(timeout=10) for future in futures]

    assert sorted(outcomes) == ["limited", "reserved"]
    with Session(postgres_engine) as verify:
        assert len(list(verify.exec(select(AnalysisJob).where(AnalysisJob.user_id == user_id)))) == 1
        assert len(list(verify.exec(select(UsageEvent).where(UsageEvent.user_id == user_id)))) == 1


def test_postgres_concurrent_approval_decisions_converge_once(postgres_engine):
    with Session(postgres_engine, expire_on_commit=False) as setup:
        requester = User(email="postgres-decision-requester@example.com", password_hash="hash")
        first_approver = User(
            email="postgres-decision-approver-a@example.com",
            password_hash="hash",
            is_approver=True,
        )
        second_approver = User(
            email="postgres-decision-approver-b@example.com",
            password_hash="hash",
            is_approver=True,
        )
        setup.add_all([requester, first_approver, second_approver])
        setup.commit()
        job = create_job(setup, int(requester.id), VALID_RECEIPT_TEXT)
        approval = request_approval(setup, job, requester)
        approval_id = int(approval.id)
        approver_ids = [int(first_approver.id), int(second_approver.id)]

    start = Event()

    def decide(approver_id: int) -> str:
        with Session(postgres_engine) as session:
            actor = session.get(User, approver_id)
            assert start.wait(timeout=5)
            try:
                result = decide_approval(
                    session,
                    approval_id,
                    actor,
                    "approved",
                    "concurrent review",
                )
            except WorkflowError as exc:
                session.rollback()
                return exc.code
            return result.status

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(decide, approver_id) for approver_id in approver_ids]
        start.set()
        outcomes = [future.result(timeout=10) for future in futures]

    assert sorted(outcomes) == ["APPROVAL_NOT_FOUND", "approved"]
    with Session(postgres_engine) as verify:
        approval = verify.get(ApprovalRequest, approval_id)
        assert approval.status == "approved"
        assert approval.reviewed_by_id in approver_ids
        assert verify.exec(
            select(AuditEvent).where(
                AuditEvent.action == "approval.approved",
                AuditEvent.subject_id == approval_id,
            )
        ).one()


class BlockingCountingAdapter(DryRunPostingAdapter):
    def __init__(self) -> None:
        self.entered_submit = Event()
        self.continue_submit = Event()
        self._counter_lock = Lock()
        self.submit_calls = 0

    def submit(self, envelope, idempotency_key) -> SubmitResult:
        with self._counter_lock:
            self.submit_calls += 1
        self.entered_submit.set()
        if not self.continue_submit.wait(timeout=5):
            raise TimeoutError("test dispatch release timed out")
        return SubmitResult(
            status="dry_run",
            external_reference="DRY-CONCURRENT",
            result_code="DRY_RUN_ACCEPTED",
        )


def test_postgres_concurrent_dispatch_submits_once(postgres_engine):
    with Session(postgres_engine, expire_on_commit=False) as setup:
        requester = User(email="postgres-dispatch-requester@example.com", password_hash="hash")
        approver = User(
            email="postgres-dispatch-approver@example.com",
            password_hash="hash",
            is_approver=True,
        )
        setup.add_all([requester, approver])
        setup.commit()
        job = create_job(setup, int(requester.id), VALID_RECEIPT_TEXT)
        approval = request_approval(setup, job, requester)
        approval = decide_approval(
            setup,
            int(approval.id),
            approver,
            "approved",
            "concurrency ready",
        )
        approval_id = int(approval.id)
        approver_id = int(approver.id)

    adapter = BlockingCountingAdapter()

    def dispatch() -> str:
        with Session(postgres_engine) as session:
            actor = session.get(User, approver_id)
            return dispatch_approved_revision(
                session,
                approval_id,
                actor,
                adapter,
            ).status

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(dispatch)
        try:
            assert adapter.entered_submit.wait(timeout=5)
            second = executor.submit(dispatch)
            second_status = second.result(timeout=5)
        finally:
            adapter.continue_submit.set()
        first_status = first.result(timeout=5)

    assert {first_status, second_status} == {"dry_run", "processing"}
    assert adapter.submit_calls == 1
    with Session(postgres_engine) as verify:
        attempts = list(
            verify.exec(
                select(DispatchAttempt).where(
                    DispatchAttempt.approval_request_id == approval_id
                )
            ).all()
        )
        assert len(attempts) == 1
        assert attempts[0].status == "dry_run"
        actions = [
            event.action
            for event in verify.exec(
                select(AuditEvent)
                .where(
                    AuditEvent.subject_type == "dispatch_attempt",
                    AuditEvent.subject_id == attempts[0].id,
                )
                .order_by(AuditEvent.id)
            ).all()
        ]
        assert actions == ["dispatch.requested", "dispatch.completed"]


class NoopStorage(StorageBackend):
    def save(self, key: str, data: bytes) -> None:
        pass

    def load(self, key: str) -> bytes:
        return b""

    def delete(self, key: str) -> None:
        pass


class BlockingDeleteStorage(NoopStorage):
    def __init__(self) -> None:
        self.tombstone_committed = Event()
        self.continue_delete = Event()

    def delete(self, key: str) -> None:
        self.tombstone_committed.set()
        if not self.continue_delete.wait(timeout=5):
            raise TimeoutError("test storage release timed out")


def test_postgres_approval_commit_before_retention_lock_preserves_job(postgres_engine):
    cutoff = datetime.now(timezone.utc) - timedelta(days=90)
    with Session(postgres_engine, expire_on_commit=False) as setup:
        admin = User(
            email="postgres-retention-admin-a@example.com",
            password_hash="hash",
            is_admin=True,
        )
        requester = User(
            email="postgres-retention-requester-a@example.com",
            password_hash="hash",
        )
        setup.add(admin)
        setup.add(requester)
        setup.commit()
        job = AnalysisJob(
            user_id=int(requester.id),
            status="completed",
            raw_text="approved evidence",
            result_json="{}",
            created_at=cutoff - timedelta(days=10),
            completed_at=cutoff - timedelta(days=10),
        )
        setup.add(job)
        setup.commit()
        admin_id = int(admin.id)
        requester_id = int(requester.id)
        job_id = int(job.id)

    def run_retention() -> str:
        with Session(postgres_engine) as purge_session:
            return delete_job_if_retention_eligible(
                purge_session,
                NoopStorage(),
                job_id,
                admin_id,
                cutoff,
            )

    with Session(postgres_engine, expire_on_commit=False) as approval_session:
        approval_session.exec(
            select(User).where(User.id == requester_id).with_for_update()
        ).one()
        approval_session.exec(
            select(AnalysisJob).where(AnalysisJob.id == job_id).with_for_update()
        ).one()
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(run_retention)
            time.sleep(0.2)
            retention_waited_for_lock = not future.done()
            approval_session.add(
                VoucherRevision(
                    job_id=job_id,
                    revision_number=1,
                    payload_json="{}",
                    content_hash="e" * 64,
                    created_by_id=requester_id,
                )
            )
            approval_session.commit()
            retention_result = future.result(timeout=5)
            assert retention_waited_for_lock, "retention must wait for the approval Job lock"
            assert retention_result == "protected"

    with Session(postgres_engine) as verify:
        assert verify.get(AnalysisJob, job_id) is not None
        assert verify.exec(
            select(VoucherRevision).where(VoucherRevision.job_id == job_id)
        ).one()


def test_postgres_retention_tombstone_before_approval_blocks_revision(postgres_engine):
    cutoff = datetime.now(timezone.utc) - timedelta(days=90)
    with Session(postgres_engine, expire_on_commit=False) as setup:
        admin = User(
            email="postgres-retention-admin-b@example.com",
            password_hash="hash",
            is_admin=True,
        )
        requester = User(
            email="postgres-retention-requester-b@example.com",
            password_hash="hash",
        )
        setup.add(admin)
        setup.add(requester)
        setup.commit()
        job = AnalysisJob(
            user_id=int(requester.id),
            status="completed",
            raw_text="retention evidence",
            result_json="{}",
            created_at=cutoff - timedelta(days=10),
            completed_at=cutoff - timedelta(days=10),
        )
        setup.add(job)
        setup.commit()
        admin_id = int(admin.id)
        requester_id = int(requester.id)
        job_id = int(job.id)

    storage = BlockingDeleteStorage()

    def run_retention() -> str:
        with Session(postgres_engine) as purge_session:
            return delete_job_if_retention_eligible(
                purge_session,
                storage,
                job_id,
                admin_id,
                cutoff,
            )

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(run_retention)
        try:
            assert storage.tombstone_committed.wait(timeout=5)
            with Session(postgres_engine, expire_on_commit=False) as approval_session:
                requester = approval_session.get(User, requester_id)
                job = approval_session.get(AnalysisJob, job_id)
                with pytest.raises(WorkflowError, match="완료된 분석") as exc_info:
                    request_approval(approval_session, job, requester)
                assert exc_info.value.code == "JOB_NOT_READY"
                approval_session.rollback()
        finally:
            storage.continue_delete.set()
        assert future.result(timeout=5) == "deleted"

    with Session(postgres_engine) as verify:
        assert verify.get(AnalysisJob, job_id) is None
        assert verify.exec(
            select(VoucherRevision).where(VoucherRevision.job_id == job_id)
        ).first() is None
