import os
import sqlite3
import subprocess
import sys
from pathlib import Path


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
    assert revision == ("0004",)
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
    assert {"voucherrevision", "approvalrequest", "dispatchattempt", "auditevent"} <= tables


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
    assert user == ("existing@example.com", 0)
    assert revision == ("0004",)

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
    assert not {"voucherrevision", "approvalrequest", "dispatchattempt", "auditevent"} & tables
    assert "source_digest" not in columns
    assert "deletion_started_at" not in columns
    assert preserved_email == ("existing@example.com",)
