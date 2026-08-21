from types import SimpleNamespace

import boto3
import pytest

from app import db_engine as db_engine_module
from app import storage as storage_module
from app.config import Settings
from app.db_engine import create_database_engine
from app.storage import LocalStorage, S3Storage


def test_non_sqlite_engine_uses_bounded_pool_settings(monkeypatch):
    captured: dict[str, object] = {}
    sentinel = object()

    def fake_create_engine(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return sentinel

    monkeypatch.setattr(db_engine_module, "create_engine", fake_create_engine)
    settings = Settings(
        database_url="postgresql://db-user:db-pass@db.example/receipt",
        db_pool_size=4,
        db_max_overflow=2,
        db_pool_timeout_seconds=7,
        db_pool_recycle_seconds=240,
        db_connect_timeout_seconds=6,
    )

    assert create_database_engine(settings) is sentinel
    assert captured == {
        "url": "postgresql+psycopg://db-user:db-pass@db.example/receipt",
        "pool_pre_ping": True,
        "pool_size": 4,
        "max_overflow": 2,
        "pool_timeout": 7,
        "pool_recycle": 240,
        "connect_args": {"connect_timeout": 6},
    }


def test_sqlite_engine_omits_queue_pool_options(monkeypatch):
    captured: dict[str, object] = {}
    sentinel = object()

    def fake_create_engine(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return sentinel

    monkeypatch.setattr(db_engine_module, "create_engine", fake_create_engine)
    monkeypatch.setattr(db_engine_module.event, "listen", lambda *args: None)

    assert create_database_engine(Settings(database_url="sqlite://")) is sentinel
    assert captured == {
        "url": "sqlite://",
        "pool_pre_ping": True,
        "connect_args": {"check_same_thread": False},
    }


def test_s3_client_has_bounded_timeout_and_retry_config(monkeypatch):
    captured: dict[str, object] = {}

    def fake_client(service, **kwargs):
        captured["service"] = service
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(boto3, "client", fake_client)
    settings = Settings(
        storage_backend="s3",
        s3_endpoint_url="https://storage.example",
        s3_bucket="private-bucket",
        s3_access_key_id="access-key",
        s3_secret_access_key="secret-key",
        s3_connect_timeout_seconds=2.5,
        s3_read_timeout_seconds=8.5,
        s3_retry_max_attempts=2,
    )

    S3Storage(settings)

    config = captured["config"]
    assert captured["service"] == "s3"
    assert config.connect_timeout == pytest.approx(2.5)
    assert config.read_timeout == pytest.approx(8.5)
    assert config.retries == {"mode": "standard", "total_max_attempts": 2}


def test_s3_total_operation_budget_is_bounded():
    with pytest.raises(ValueError, match="S3 connect/read/retry budget"):
        Settings(
            s3_connect_timeout_seconds=10,
            s3_read_timeout_seconds=20,
            s3_retry_max_attempts=3,
        )


def test_s3_total_operation_budget_accepts_documented_boundary():
    settings = Settings(
        s3_connect_timeout_seconds=5,
        s3_read_timeout_seconds=10,
        s3_retry_max_attempts=3,
    )

    assert settings.s3_connect_timeout_seconds == pytest.approx(5)


def test_local_readiness_uses_unique_keys_and_always_cleans_up(tmp_path, monkeypatch):
    generated = iter(
        [
            SimpleNamespace(hex="a" * 32),
            SimpleNamespace(hex="c" * 32),
            SimpleNamespace(hex="b" * 32),
            SimpleNamespace(hex="d" * 32),
        ]
    )
    monkeypatch.setattr(storage_module, "uuid4", lambda: next(generated))
    storage = LocalStorage(tmp_path)
    saved_keys: list[str] = []
    original_save = storage.save

    def record_save(key: str, data: bytes) -> None:
        saved_keys.append(key)
        original_save(key, data)

    monkeypatch.setattr(storage, "save", record_save)

    storage.check_ready()
    storage.check_ready()

    assert saved_keys == [
        f".readiness/{'a' * 32}.probe",
        f".readiness/{'b' * 32}.probe",
    ]
    readiness = tmp_path / ".readiness"
    assert not list(readiness.glob("*.probe"))


def test_local_readiness_cleans_probe_after_load_failure(tmp_path, monkeypatch):
    storage = LocalStorage(tmp_path)

    def fail_load(key):
        raise OSError("sensitive storage detail")

    monkeypatch.setattr(storage, "load", fail_load)

    with pytest.raises(OSError, match="sensitive storage detail"):
        storage.check_ready()
    assert not list((tmp_path / ".readiness").glob("*.probe"))
