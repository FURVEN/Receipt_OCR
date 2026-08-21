import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlmodel import Session

from app.config import Settings
from app.db_engine import create_database_engine
from app.db_models import AnalysisJob, UsageEvent, User
from app.services.preflight import PreflightCheck, has_failures, run_preflight
from app.storage import LocalStorage, StorageBackend


PROJECT_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def migrated_database(tmp_path):
    database_path = tmp_path / "preflight.db"
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{database_path.as_posix()}"
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    settings = Settings(database_url=f"sqlite:///{database_path.as_posix()}")
    engine = create_database_engine(settings)
    yield settings, engine, database_path
    engine.dispose()


def _by_component(checks: list[PreflightCheck]) -> dict[str, PreflightCheck]:
    return {check.component: check for check in checks}


def test_preflight_passes_critical_checks_and_only_returns_safe_fields(
    migrated_database,
    tmp_path,
):
    settings, engine, _ = migrated_database
    storage_root = tmp_path / "storage"
    checks = run_preflight(
        settings,
        PROJECT_ROOT / "alembic.ini",
        engine=engine,
        storage=LocalStorage(storage_root),
    )
    components = _by_component(checks)

    assert not has_failures(checks)
    assert components["database"].code == "database_reachable"
    assert components["schema"].code == "schema_at_head"
    assert components["immutability"].code == "immutability_triggers_present"
    assert components["usage_ledger"].code == "usage_ledger_complete"
    assert components["role_separation"].code == "active_roles_missing"
    assert all(set(check.to_dict()) == {"component", "status", "code"} for check in checks)
    assert not list((storage_root / ".preflight").glob("*.probe"))


def test_preflight_detects_missing_immutable_trigger(migrated_database, tmp_path):
    settings, engine, _ = migrated_database
    with engine.begin() as connection:
        connection.execute(text("DROP TRIGGER prevent_auditevent_delete"))

    checks = run_preflight(
        settings,
        PROJECT_ROOT / "alembic.ini",
        engine=engine,
        storage=LocalStorage(tmp_path / "storage"),
    )

    assert _by_component(checks)["immutability"] == PreflightCheck(
        "immutability",
        "fail",
        "immutability_trigger_missing",
    )
    assert has_failures(checks)


def test_preflight_rejects_head_stamped_database_missing_usage_ledger(
    migrated_database,
    tmp_path,
):
    settings, engine, _ = migrated_database
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE usageevent"))

    checks = run_preflight(
        settings,
        PROJECT_ROOT / "alembic.ini",
        engine=engine,
        storage=LocalStorage(tmp_path / "storage"),
    )

    assert _by_component(checks)["schema"].code == "schema_at_head"
    assert _by_component(checks)["immutability"] == PreflightCheck(
        "immutability",
        "fail",
        "immutability_trigger_missing",
    )
    assert has_failures(checks)


def test_preflight_rejects_job_missing_usage_event(migrated_database, tmp_path):
    settings, engine, _ = migrated_database
    with Session(engine, expire_on_commit=False) as session:
        user = User(email="missing-ledger@example.com", password_hash="hash")
        session.add(user)
        session.commit()
        session.add(
            AnalysisJob(
                user_id=int(user.id),
                status="completed",
                raw_text="private evidence",
                result_json="{}",
            )
        )
        session.commit()

    checks = run_preflight(
        settings,
        PROJECT_ROOT / "alembic.ini",
        engine=engine,
        storage=LocalStorage(tmp_path / "storage"),
    )

    assert _by_component(checks)["usage_ledger"] == PreflightCheck(
        "usage_ledger",
        "fail",
        "usage_ledger_incomplete",
    )
    assert has_failures(checks)


def test_preflight_warns_for_stale_job_and_accepts_separated_roles(
    migrated_database,
    tmp_path,
):
    settings, engine, _ = migrated_database
    with Session(engine, expire_on_commit=False) as session:
        admin = User(email="admin-preflight@example.com", password_hash="hash", is_admin=True)
        approver = User(
            email="approver-preflight@example.com",
            password_hash="hash",
            is_approver=True,
        )
        session.add(admin)
        session.add(approver)
        session.commit()
        job = AnalysisJob(
            user_id=int(admin.id),
            status="processing",
            raw_text="private evidence",
            processing_started_at=datetime.now(timezone.utc) - timedelta(minutes=30),
        )
        session.add(job)
        session.flush()
        session.add(
            UsageEvent(
                user_id=int(admin.id),
                job_id=int(job.id),
                source_type="text",
            )
        )
        session.commit()

    checks = run_preflight(
        settings,
        PROJECT_ROOT / "alembic.ini",
        engine=engine,
        storage=LocalStorage(tmp_path / "storage"),
    )
    components = _by_component(checks)

    assert components["role_separation"].code == "active_roles_separated"
    assert components["stale_jobs"].code == "stale_jobs_detected"
    serialized = json.dumps([check.to_dict() for check in checks])
    assert "private evidence" not in serialized
    assert "admin-preflight" not in serialized


def test_preflight_warns_when_any_active_admin_is_also_an_approver(
    migrated_database,
    tmp_path,
):
    settings, engine, _ = migrated_database
    with Session(engine) as session:
        session.add_all(
            [
                User(
                    email="dual-role-a@example.com",
                    password_hash="hash",
                    is_admin=True,
                    is_approver=True,
                ),
                User(
                    email="dual-role-b@example.com",
                    password_hash="hash",
                    is_admin=True,
                    is_approver=True,
                ),
            ]
        )
        session.commit()

    checks = run_preflight(
        settings,
        PROJECT_ROOT / "alembic.ini",
        engine=engine,
        storage=LocalStorage(tmp_path / "storage"),
    )

    assert _by_component(checks)["role_separation"] == PreflightCheck(
        "role_separation",
        "warn",
        "active_roles_not_separated",
    )


class CleanupFailingStorage(StorageBackend):
    def save(self, key: str, data: bytes) -> None:
        pass

    def load(self, key: str) -> bytes:
        return b"receipt-preflight"

    def delete(self, key: str) -> None:
        raise OSError("secret-object-key")


class ReadinessFailingStorage(CleanupFailingStorage):
    def check_ready(self) -> None:
        raise OSError("private-bucket-name")


def test_preflight_sanitizes_storage_cleanup_failure(migrated_database):
    settings, engine, _ = migrated_database
    checks = run_preflight(
        settings,
        PROJECT_ROOT / "alembic.ini",
        engine=engine,
        storage=CleanupFailingStorage(),
    )
    serialized = json.dumps([check.to_dict() for check in checks])

    assert _by_component(checks)["storage"].code == "storage_cleanup_failed"
    assert "secret-object-key" not in serialized


def test_preflight_requires_storage_readiness_and_hides_exception(migrated_database):
    settings, engine, _ = migrated_database
    checks = run_preflight(
        settings,
        PROJECT_ROOT / "alembic.ini",
        engine=engine,
        storage=ReadinessFailingStorage(),
    )
    serialized = json.dumps([check.to_dict() for check in checks])

    assert _by_component(checks)["storage"] == PreflightCheck(
        "storage",
        "fail",
        "storage_readiness_failed",
    )
    assert "private-bucket-name" not in serialized


def test_preflight_cli_emits_json_only_and_hides_invalid_configuration(tmp_path):
    secret = "do-not-print-this-secret"
    env = os.environ.copy()
    env.update(
        APP_ENV="test",
        DATABASE_URL=f"postgresql://private:{secret}@db.example/receipt",
        DB_POOL_SIZE="9999",
        S3_SECRET_ACCESS_KEY=secret,
    )

    result = subprocess.run(
        [sys.executable, "scripts/preflight.py", "--json"],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )

    assert result.returncode == 1
    assert result.stderr == ""
    assert json.loads(result.stdout) == [
        {
            "component": "configuration",
            "status": "fail",
            "code": "configuration_invalid",
        }
    ]
    assert secret not in result.stdout
    assert "db.example" not in result.stdout


def test_preflight_cli_hides_database_initialization_exception(tmp_path):
    secret = "driver-error-must-stay-private"
    env = os.environ.copy()
    env.update(
        APP_ENV="test",
        DATABASE_URL=f"postgresql+missingdriver://private:{secret}@db.example/receipt",
        STORAGE_BACKEND="local",
        STORAGE_LOCAL_DIR=str(tmp_path / "safe-storage"),
    )

    result = subprocess.run(
        [sys.executable, "scripts/preflight.py"],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    payload = json.loads(result.stdout)

    assert result.returncode == 1
    assert result.stderr == ""
    assert {
        "component": "database",
        "status": "fail",
        "code": "database_initialization_failed",
    } in payload
    assert secret not in result.stdout
    assert "missingdriver" not in result.stdout


def test_preflight_cli_succeeds_with_migrated_local_dependencies(
    migrated_database,
    tmp_path,
):
    _, _, database_path = migrated_database
    env = os.environ.copy()
    env.update(
        APP_ENV="test",
        DATABASE_URL=f"sqlite:///{database_path.as_posix()}",
        STORAGE_BACKEND="local",
        STORAGE_LOCAL_DIR=str(tmp_path / "cli-storage"),
        INTEGRATION_PROVIDER="disabled",
    )

    result = subprocess.run(
        [sys.executable, "scripts/preflight.py"],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    payload = json.loads(result.stdout)

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert all(set(item) == {"component", "status", "code"} for item in payload)
    assert not any(item["status"] == "fail" for item in payload)
