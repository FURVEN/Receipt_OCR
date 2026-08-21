import json
import re
from typing import Final


SAFE_AUDIT_METADATA_KEYS: Final[frozenset[str]] = frozenset(
    {
        "fallback_used",
        "provider",
        "reason_code",
        "result_code",
        "validation_status",
    }
)
MAX_AUDIT_METADATA_VALUE_CHARS: Final[int] = 64
SAFE_AUDIT_METADATA_CODE: Final[re.Pattern[str]] = re.compile(
    rf"[A-Za-z0-9_.-]{{1,{MAX_AUDIT_METADATA_VALUE_CHARS}}}\Z"
)


def _is_safe_metadata_value(value: object) -> bool:
    if isinstance(value, bool):
        return True
    return isinstance(value, str) and SAFE_AUDIT_METADATA_CODE.fullmatch(value) is not None


def parse_safe_audit_metadata(raw: str) -> tuple[dict[str, str | bool], bool]:
    """Return only display-safe metadata and whether unsupported data was discarded."""
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return {}, True
    if not isinstance(parsed, dict):
        return {}, True

    safe: dict[str, str | bool] = {}
    discarded = False
    for key, value in parsed.items():
        if key not in SAFE_AUDIT_METADATA_KEYS:
            discarded = True
            continue
        if not _is_safe_metadata_value(value):
            return {}, True
        safe[key] = value
    return safe, discarded
