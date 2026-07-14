import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlmodel import Session

from app.config import get_settings
from app.db import engine
from app.services.job_service import recover_stale_deletions, recover_stale_jobs
from app.services.workflow_service import reconcile_stale_dispatches
from app.storage import get_storage


def main() -> int:
    settings = get_settings()
    storage = get_storage(settings)
    with Session(engine, expire_on_commit=False) as session:
        jobs = recover_stale_jobs(session, None, settings.processing_stale_minutes)
        dispatches = reconcile_stale_dispatches(
            session,
            None,
            settings.processing_stale_minutes,
        )
        deletions = recover_stale_deletions(
            session,
            storage,
            settings.processing_stale_minutes,
        )
    print(
        f"Reconciliation complete: jobs={jobs}, dispatches={dispatches}, deletions={deletions}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
