from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from uuid import uuid4

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, Engine, func, select, text

from app.config import Settings
from app.db_engine import create_database_engine
from app.db_models import AnalysisJob, DispatchAttempt, UsageEvent, User
from app.storage import StorageBackend, get_storage


PreflightStatus = Literal["pass", "warn", "fail"]
_IMMUTABLE_TABLES = ("voucherrevision", "auditevent", "usageevent")


@dataclass(frozen=True)
class PreflightCheck:
    component: str
    status: PreflightStatus
    code: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


def run_preflight(
    settings: Settings,
    alembic_config_path: str | Path,
    *,
    engine: Engine | None = None,
    storage: StorageBackend | None = None,
) -> list[PreflightCheck]:
    """Run bounded infrastructure checks without exposing configured values or exceptions."""
    checks = [PreflightCheck("configuration", "pass", "configuration_valid")]
    checks.append(_check_integration_mode(settings))

    try:
        configured_storage = storage if storage is not None else get_storage(settings)
    except Exception:
        checks.append(PreflightCheck("storage", "fail", "storage_initialization_failed"))
    else:
        checks.append(_check_storage(configured_storage))

    owns_engine = engine is None
    try:
        configured_engine = engine if engine is not None else create_database_engine(settings)
    except Exception:
        checks.append(PreflightCheck("database", "fail", "database_initialization_failed"))
        return checks

    try:
        try:
            with configured_engine.connect() as connection:
                connection.execute(text("SELECT 1")).scalar_one()
                checks.append(PreflightCheck("database", "pass", "database_reachable"))
                schema_check = _check_schema(connection, Path(alembic_config_path))
                checks.append(schema_check)
                if schema_check.status == "pass":
                    checks.append(_check_immutability(connection))
                    checks.append(_check_usage_ledger_coverage(connection))
                    checks.append(_check_role_separation(connection))
                    checks.extend(_check_stale_state(connection, settings.processing_stale_minutes))
        except Exception:
            checks.append(PreflightCheck("database", "fail", "database_check_failed"))
    finally:
        if owns_engine:
            try:
                configured_engine.dispose()
            except Exception:
                pass
    return checks


def has_failures(checks: list[PreflightCheck]) -> bool:
    return any(check.status == "fail" for check in checks)


def _check_integration_mode(settings: Settings) -> PreflightCheck:
    if settings.integration_provider == "disabled":
        return PreflightCheck("integration", "pass", "integration_disabled")
    if settings.integration_provider == "dry_run":
        return PreflightCheck("integration", "warn", "integration_dry_run")
    return PreflightCheck("integration", "fail", "integration_mode_unsafe")


def _check_storage(storage: StorageBackend) -> PreflightCheck:
    try:
        storage.check_ready()
    except Exception:
        return PreflightCheck("storage", "fail", "storage_readiness_failed")

    key = f".preflight/{uuid4().hex}.probe"
    payload = b"receipt-preflight"
    operation_failed = False
    content_mismatch = False
    cleanup_failed = False
    try:
        storage.save(key, payload)
        content_mismatch = storage.load(key) != payload
    except Exception:
        operation_failed = True
    finally:
        try:
            storage.delete(key)
        except Exception:
            cleanup_failed = True

    if cleanup_failed:
        return PreflightCheck("storage", "fail", "storage_cleanup_failed")
    if operation_failed:
        return PreflightCheck("storage", "fail", "storage_probe_failed")
    if content_mismatch:
        return PreflightCheck("storage", "fail", "storage_content_mismatch")
    return PreflightCheck("storage", "pass", "storage_read_write_delete_ok")


def _check_schema(connection: Connection, config_path: Path) -> PreflightCheck:
    try:
        alembic_config = Config(str(config_path))
        script_location = alembic_config.get_main_option("script_location")
        if script_location and not Path(script_location).is_absolute():
            alembic_config.set_main_option(
                "script_location",
                str((config_path.parent / script_location).resolve()),
            )
        expected_heads = set(ScriptDirectory.from_config(alembic_config).get_heads())
        current_heads = set(MigrationContext.configure(connection).get_current_heads())
    except Exception:
        return PreflightCheck("schema", "fail", "schema_check_failed")
    if not expected_heads or current_heads != expected_heads:
        return PreflightCheck("schema", "fail", "schema_not_at_head")
    return PreflightCheck("schema", "pass", "schema_at_head")


def _check_immutability(connection: Connection) -> PreflightCheck:
    try:
        required = {
            (table, f"prevent_{table}_{operation}")
            for table in _IMMUTABLE_TABLES
            for operation in ("update", "delete")
        }
        if connection.dialect.name == "sqlite":
            rows = connection.execute(
                text("SELECT tbl_name, name FROM sqlite_master WHERE type = 'trigger'")
            ).all()
        elif connection.dialect.name == "postgresql":
            rows = connection.execute(
                text(
                    "SELECT c.relname, t.tgname, t.tgenabled, p.proname "
                    "FROM pg_trigger AS t "
                    "JOIN pg_class AS c ON c.oid = t.tgrelid "
                    "JOIN pg_proc AS p ON p.oid = t.tgfoid "
                    "WHERE NOT t.tgisinternal AND t.tgenabled IN ('O', 'A')"
                )
            ).all()
        else:
            return PreflightCheck("immutability", "fail", "database_dialect_unsupported")
        if connection.dialect.name == "postgresql":
            present = {
                (str(row[0]), str(row[1]))
                for row in rows
                if str(row[3]) == "prevent_append_only_mutation"
            }
        else:
            present = {(str(row[0]), str(row[1])) for row in rows}
    except Exception:
        return PreflightCheck("immutability", "fail", "immutability_check_failed")
    if not required <= present:
        return PreflightCheck("immutability", "fail", "immutability_trigger_missing")
    return PreflightCheck("immutability", "pass", "immutability_triggers_present")


def _check_usage_ledger_coverage(connection: Connection) -> PreflightCheck:
    """Fail closed when a legacy or rolled-back app omitted quota events."""
    job_table = AnalysisJob.__table__
    usage_table = UsageEvent.__table__
    try:
        missing = int(
            connection.execute(
                select(func.count())
                .select_from(job_table.outerjoin(
                    usage_table,
                    usage_table.c.job_id == job_table.c.id,
                ))
                .where(usage_table.c.id.is_(None))
            ).scalar_one()
        )
    except Exception:
        return PreflightCheck("usage_ledger", "fail", "usage_ledger_check_failed")
    if missing:
        return PreflightCheck("usage_ledger", "fail", "usage_ledger_incomplete")
    return PreflightCheck("usage_ledger", "pass", "usage_ledger_complete")


def _check_role_separation(connection: Connection) -> PreflightCheck:
    user_table = User.__table__
    try:
        active_admins = int(
            connection.execute(
                select(func.count())
                .select_from(user_table)
                .where(user_table.c.is_active.is_(True), user_table.c.is_admin.is_(True))
            ).scalar_one()
        )
        active_approvers = int(
            connection.execute(
                select(func.count())
                .select_from(user_table)
                .where(user_table.c.is_active.is_(True), user_table.c.is_approver.is_(True))
            ).scalar_one()
        )
        active_dual_roles = int(
            connection.execute(
                select(func.count())
                .select_from(user_table)
                .where(
                    user_table.c.is_active.is_(True),
                    user_table.c.is_admin.is_(True),
                    user_table.c.is_approver.is_(True),
                )
            ).scalar_one()
        )
    except Exception:
        return PreflightCheck("role_separation", "fail", "role_separation_check_failed")

    if active_admins == 0 and active_approvers == 0:
        return PreflightCheck("role_separation", "warn", "active_roles_missing")
    if active_admins == 0:
        return PreflightCheck("role_separation", "warn", "active_admin_missing")
    if active_approvers == 0:
        return PreflightCheck("role_separation", "warn", "active_approver_missing")
    if active_dual_roles > 0:
        return PreflightCheck("role_separation", "warn", "active_roles_not_separated")
    return PreflightCheck("role_separation", "pass", "active_roles_separated")


def _check_stale_state(
    connection: Connection,
    stale_minutes: int,
) -> list[PreflightCheck]:
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=stale_minutes)
    job_table = AnalysisJob.__table__
    dispatch_table = DispatchAttempt.__table__
    try:
        stale_jobs = _count(
            connection,
            job_table,
            job_table.c.status == "processing",
            job_table.c.processing_started_at < cutoff,
        )
        stale_deletions = _count(
            connection,
            job_table,
            job_table.c.status == "deleting",
            job_table.c.deletion_started_at < cutoff,
        )
        stale_dispatches = _count(
            connection,
            dispatch_table,
            dispatch_table.c.status == "processing",
            dispatch_table.c.created_at < cutoff,
        )
        reconciliation_required = _count(
            connection,
            dispatch_table,
            dispatch_table.c.status == "reconciliation_required",
        )
    except Exception:
        return [PreflightCheck("stale_state", "fail", "stale_state_check_failed")]

    return [
        PreflightCheck(
            "stale_jobs",
            "warn" if stale_jobs else "pass",
            "stale_jobs_detected" if stale_jobs else "stale_jobs_clear",
        ),
        PreflightCheck(
            "stale_deletions",
            "warn" if stale_deletions else "pass",
            "stale_deletions_detected" if stale_deletions else "stale_deletions_clear",
        ),
        PreflightCheck(
            "stale_dispatches",
            "warn" if stale_dispatches else "pass",
            "stale_dispatches_detected" if stale_dispatches else "stale_dispatches_clear",
        ),
        PreflightCheck(
            "reconciliation",
            "warn" if reconciliation_required else "pass",
            (
                "reconciliation_required_detected"
                if reconciliation_required
                else "reconciliation_clear"
            ),
        ),
    ]


def _count(connection: Connection, table, *conditions) -> int:
    statement = select(func.count()).select_from(table)
    if conditions:
        statement = statement.where(*conditions)
    return int(connection.execute(statement).scalar_one())
