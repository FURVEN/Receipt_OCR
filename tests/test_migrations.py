import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest


def test_alembic_upgrades_fresh_database_to_head(tmp_path):
    database_path = tmp_path / "migration.db"
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{database_path.as_posix()}"
    project_root = Path(__file__).resolve().parent.parent

    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr

    with sqlite3.connect(database_path) as connection:
        revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info('analysisjob')").fetchall()
        }
    assert revision == ("0006",)
    assert {
        "error_code",
        "fallback_used",
        "processing_ms",
        "completed_at",
        "source_digest",
        "deletion_started_at",
    } <= columns
    with sqlite3.connect(database_path) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
    assert {
        "voucherrevision",
        "approvalrequest",
        "dispatchattempt",
        "auditevent",
        "usageevent",
    } <= tables


def test_alembic_upgrades_existing_0003_database_without_losing_users(tmp_path):
    database_path = tmp_path / "upgrade.db"
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{database_path.as_posix()}"
    project_root = Path(__file__).resolve().parent.parent

    first = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "0003"],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert first.returncode == 0, first.stderr
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "INSERT INTO user (email, password_hash, is_admin, is_active, created_at) VALUES (?, ?, ?, ?, ?)",
            ("existing@example.com", "hash", 0, 1, "2026-07-14 00:00:00"),
        )
        connection.commit()

    second = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert second.returncode == 0, second.stderr
    with sqlite3.connect(database_path) as connection:
        user = connection.execute(
            "SELECT email, is_approver FROM user WHERE email = ?",
            ("existing@example.com",),
        ).fetchone()
        revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        approval_indexes = {
            row[1]
            for row in connection.execute("PRAGMA index_list('approvalrequest')").fetchall()
        }
    assert user == ("existing@example.com", 0)
    assert revision == ("0006",)
    assert "ix_approvalrequest_reviewed_by_id" in approval_indexes

    third = subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", "0003"],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert third.returncode == 0, third.stderr
    with sqlite3.connect(database_path) as connection:
        downgraded_revision = connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchone()
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info('analysisjob')").fetchall()
        }
        preserved_email = connection.execute(
            "SELECT email FROM user WHERE email = ?",
            ("existing@example.com",),
        ).fetchone()
    assert downgraded_revision == ("0003",)
    assert not {
        "voucherrevision",
        "approvalrequest",
        "dispatchattempt",
        "auditevent",
        "usageevent",
    } & tables
    assert "source_digest" not in columns
    assert "deletion_started_at" not in columns
    assert preserved_email == ("existing@example.com",)


def test_usage_event_migration_backfills_and_protects_ledger(tmp_path):
    database_path = tmp_path / "usage-migration.db"
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{database_path.as_posix()}"
    project_root = Path(__file__).resolve().parent.parent

    first = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "0004"],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert first.returncode == 0, first.stderr
    with sqlite3.connect(database_path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        user_id = connection.execute(
            """INSERT INTO user
            (email, password_hash, is_admin, is_active, created_at, is_approver)
            VALUES (?, ?, ?, ?, ?, ?)""",
            ("usage-migration@example.com", "hash", 0, 1, "2026-07-14 00:00:00", 0),
        ).lastrowid
        connection.executemany(
            """INSERT INTO analysisjob
            (user_id, status, source_type, raw_text, result_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)""",
            [
                (user_id, "completed", "text", "one", "{}", "2026-07-13 23:00:00"),
                (user_id, "failed", "image", "two", "{}", "2026-07-14 01:00:00"),
            ],
        )
        connection.commit()

    second = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert second.returncode == 0, second.stderr
    with sqlite3.connect(database_path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        events = connection.execute(
            "SELECT user_id, job_id, source_type, created_at FROM usageevent ORDER BY job_id"
        ).fetchall()
        job_table_sql = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'analysisjob'"
        ).fetchone()[0]
        foreign_tables = {
            row[2] for row in connection.execute("PRAGMA foreign_key_list('usageevent')")
        }
        trigger_names = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'usageevent'"
            )
        }

        assert revision == ("0006",)
        assert events == [
            (user_id, 1, "text", "2026-07-13 23:00:00"),
            (user_id, 2, "image", "2026-07-14 01:00:00"),
        ]
        assert "AUTOINCREMENT" in job_table_sql.upper()
        assert foreign_tables == {"user"}
        assert trigger_names == {"prevent_usageevent_update", "prevent_usageevent_delete"}

        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute("UPDATE usageevent SET source_type = 'pdf' WHERE job_id = 1")
        connection.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute("DELETE FROM usageevent WHERE job_id = 1")
        connection.rollback()
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """INSERT INTO usageevent (user_id, job_id, source_type, created_at)
                VALUES (?, ?, ?, ?)""",
                (user_id, 1, "text", "2026-07-14 02:00:00"),
            )
        connection.rollback()

        connection.execute("DELETE FROM analysisjob WHERE id = 2")
        replacement_id = connection.execute(
            """INSERT INTO analysisjob
            (user_id, status, source_type, raw_text, result_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)""",
            (user_id, "completed", "pdf", "three", "{}", "2026-07-14 03:00:00"),
        ).lastrowid
        connection.commit()
        assert replacement_id == 3
        assert connection.execute(
            "SELECT source_type FROM usageevent WHERE job_id = 2"
        ).fetchone() == ("image",)

    third = subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", "0004"],
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert third.returncode == 0, third.stderr
    with sqlite3.connect(database_path) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        job_table_sql = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'analysisjob'"
        ).fetchone()[0]
        job_ids = [row[0] for row in connection.execute("SELECT id FROM analysisjob ORDER BY id")]
    assert "usageevent" not in tables
    assert "AUTOINCREMENT" not in job_table_sql.upper()
    assert job_ids == [1, 3]
