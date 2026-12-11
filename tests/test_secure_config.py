import pytest
from pydantic import ValidationError
from app.config import Settings


def test_requires_explicit_secrets(monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("INVITE_CODE", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_rejects_short_or_redacted_secrets():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, secret_key="short")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, invite_code="short")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, invite_code="REDACTED_LEGACY_INVITE_CODE")
