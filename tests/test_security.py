import pytest
from pydantic import ValidationError

from app.config import Settings
from app.main import settings


def test_post_without_csrf_is_rejected(client):
    response = client.post(
        "/login",
        data={"email": "user@example.com", "password": "password123"},
        auto_csrf=False,
    )
    assert response.status_code == 403


def test_post_with_invalid_csrf_is_rejected(client):
    response = client.post(
        "/login",
        data={
            "email": "user@example.com",
            "password": "password123",
            "csrf_token": "invalid-token",
        },
        auto_csrf=False,
    )
    assert response.status_code == 403


def test_security_headers_are_set(client):
    response = client.get("/login")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["cache-control"] == "no-store"


def test_request_content_length_limit_rejects_before_form_parsing(client, monkeypatch):
    monkeypatch.setattr(settings, "max_request_bytes", 100)
    response = client.post(
        "/login",
        data={"email": "user@example.com", "password": "password123"},
        headers={"content-length": "101"},
        auto_csrf=False,
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "REQUEST_TOO_LARGE"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_ready_reports_database_and_provider_state(client):
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "database": "ok",
        "schema": "outdated",
        "storage": "ok",
        "ocr_provider": "mock",
        "llm_provider": "mock",
        "integration_provider": "disabled",
    }


def test_production_readiness_rejects_unmigrated_schema(client, monkeypatch):
    monkeypatch.setattr(settings, "app_env", "prod")
    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json()["schema"] == "outdated"


def test_production_rejects_default_security_settings():
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings(app_env="prod")


def test_production_accepts_hardened_core_settings():
    settings = Settings(
        app_env="prod",
        secret_key="s" * 32,
        invite_code="private-beta-code",
        allowed_hosts="beta.example.com",
        database_url="postgresql://user:pass@db.example/app",
        storage_backend="s3",
        s3_endpoint_url="https://storage.example",
        s3_bucket="receipt-private",
        s3_access_key_id="access",
        s3_secret_access_key="secret",
    )
    assert settings.app_env == "prod"


def test_production_rejects_insecure_provider_url():
    with pytest.raises(ValidationError, match="HTTPS"):
        Settings(
            app_env="prod",
            secret_key="s" * 32,
            invite_code="private-beta-code",
            allowed_hosts="beta.example.com",
            database_url="postgresql://user:pass@db.example/app",
            storage_backend="s3",
            s3_endpoint_url="https://storage.example",
            s3_bucket="receipt-private",
            s3_access_key_id="access",
            s3_secret_access_key="secret",
            ocr_provider="clova",
            clova_ocr_invoke_url="http://ocr.example/infer",
            clova_ocr_secret="ocr-secret",
        )


@pytest.mark.parametrize(
    "url, expected",
    [
        ("https://user:secret@ocr.example/infer", "URL credentials"),
        ("https://127.0.0.1/infer", "private or reserved"),
        ("https://localhost/infer", "local hostname"),
    ],
)
def test_production_rejects_unsafe_provider_targets(url, expected):
    with pytest.raises(ValidationError, match=expected):
        Settings(
            app_env="prod",
            secret_key="s" * 32,
            invite_code="private-beta-code",
            allowed_hosts="beta.example.com",
            database_url="postgresql://user:pass@db.example/app",
            storage_backend="s3",
            s3_endpoint_url="https://storage.example",
            s3_bucket="receipt-private",
            s3_access_key_id="access",
            s3_secret_access_key="secret",
            ocr_provider="clova",
            clova_ocr_invoke_url=url,
            clova_ocr_secret="ocr-secret",
            clova_ocr_allowed_hosts="ocr.example,127.0.0.1,localhost",
        )


def test_production_requires_provider_host_allowlist():
    with pytest.raises(ValidationError, match="CLOVA_OCR_ALLOWED_HOSTS"):
        Settings(
            app_env="prod",
            secret_key="s" * 32,
            invite_code="private-beta-code",
            allowed_hosts="beta.example.com",
            database_url="postgresql://user:pass@db.example/app",
            storage_backend="s3",
            s3_endpoint_url="https://storage.example",
            s3_bucket="receipt-private",
            s3_access_key_id="access",
            s3_secret_access_key="secret",
            ocr_provider="clova",
            clova_ocr_invoke_url="https://ocr.example/infer",
            clova_ocr_secret="ocr-secret",
        )
