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
    assert revision == ("0003",)
    assert {"error_code", "fallback_used", "processing_ms", "completed_at"} <= columns
