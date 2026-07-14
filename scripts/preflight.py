import json
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import Settings
from app.services.preflight import PreflightCheck, has_failures, run_preflight


def _emit(checks: list[PreflightCheck]) -> None:
    print(json.dumps([check.to_dict() for check in checks], separators=(",", ":")))


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    if arguments not in ([], ["--json"]):
        _emit([PreflightCheck("arguments", "fail", "arguments_invalid")])
        return 2

    try:
        settings = Settings()
    except Exception:
        _emit([PreflightCheck("configuration", "fail", "configuration_invalid")])
        return 1

    checks = run_preflight(settings, PROJECT_ROOT / "alembic.ini")
    _emit(checks)
    return 1 if has_failures(checks) else 0


if __name__ == "__main__":
    raise SystemExit(main())
