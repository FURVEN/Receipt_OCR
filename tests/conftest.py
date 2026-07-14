import json
import re
import socket
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app.auth import hash_password
from app.db import enable_sqlite_foreign_keys, get_session
from app.db_models import User
from app.main import app
from app.services.document_extractor import MockLlmProvider, ProviderDocumentExtractor, UnavailableOcrProvider
from app.storage import LocalStorage


CSRF_PATTERN = re.compile(r'name="csrf_token" value="([^"]+)"')


@pytest.fixture(autouse=True)
def block_external_network(monkeypatch):
    """Fail tests that accidentally reach the network; loopback remains available for DB CI."""
    original_connect = socket.socket.connect

    def guarded_connect(sock, address):
        host = address[0] if isinstance(address, tuple) else ""
        if host in {"127.0.0.1", "::1", "localhost"}:
            return original_connect(sock, address)
        raise AssertionError(f"external network access is forbidden in tests: {host}")

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)


class CsrfTestClient(TestClient):
    def csrf_token(self) -> str:
        response = super().get("/", follow_redirects=True)
        match = CSRF_PATTERN.search(response.text)
        if match is None:
            raise AssertionError("CSRF token was not rendered")
        return match.group(1)

    def post(self, url, *, data=None, auto_csrf: bool = True, **kwargs):
        if auto_csrf:
            form_data = dict(data or {})
            form_data.setdefault("csrf_token", self.csrf_token())
            if url.endswith("/delete"):
                form_data.setdefault("confirm_delete", "yes")
            if url.endswith("/toggle-active"):
                form_data.setdefault("confirm_toggle", "yes")
            if url.endswith("/toggle-approver"):
                form_data.setdefault("confirm_role", "yes")
            if url.endswith("/approval-request"):
                form_data.setdefault("confirm_review", "yes")
            if url.endswith("/dispatch"):
                form_data.setdefault("confirm_dispatch", "yes")
            if url.endswith("/decision"):
                form_data.setdefault("confirm_decision", "yes")
            if url.endswith("/maintenance/reconcile"):
                form_data.setdefault("confirm_reconcile", "yes")
            data = form_data
        return super().post(url, data=data, **kwargs)


@pytest.fixture(scope="session")
def samples() -> list[dict]:
    path = Path(__file__).parent.parent / "samples" / "sample_ocr_texts.json"
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


@pytest.fixture
def test_engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    event.listen(engine, "connect", enable_sqlite_foreign_keys)
    SQLModel.metadata.create_all(engine)
    yield engine
    SQLModel.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def session(test_engine) -> Generator[Session, None, None]:
    with Session(test_engine, expire_on_commit=False) as db_session:
        yield db_session


@pytest.fixture
def client(test_engine, tmp_path) -> Generator[TestClient, None, None]:
    def override_session():
        with Session(test_engine, expire_on_commit=False) as db_session:
            yield db_session

    app.dependency_overrides[get_session] = override_session
    original_storage = app.state.storage
    original_extractor = app.state.document_extractor
    original_integration = app.state.integration_adapter
    app.state.storage = LocalStorage(tmp_path / "storage")
    app.state.document_extractor = ProviderDocumentExtractor(UnavailableOcrProvider(), MockLlmProvider())
    with CsrfTestClient(app) as test_client:
        yield test_client
    app.state.storage = original_storage
    app.state.document_extractor = original_extractor
    app.state.integration_adapter = original_integration
    app.dependency_overrides.clear()


def create_user(
    test_engine,
    email: str,
    *,
    is_admin: bool = False,
    is_approver: bool = False,
    is_active: bool = True,
) -> User:
    with Session(test_engine, expire_on_commit=False) as db_session:
        user = User(
            email=email,
            password_hash=hash_password("password123"),
            is_admin=is_admin,
            is_approver=is_approver,
            is_active=is_active,
        )
        db_session.add(user)
        db_session.commit()
        db_session.refresh(user)
        return user


@pytest.fixture
def user_client(client, test_engine):
    create_user(test_engine, "user@example.com")
    response = client.post("/login", data={"email": "user@example.com", "password": "password123"})
    assert response.status_code == 200
    return client


@pytest.fixture
def other_client(test_engine, tmp_path):
    def override_session():
        with Session(test_engine, expire_on_commit=False) as db_session:
            yield db_session

    app.dependency_overrides[get_session] = override_session
    original_storage = app.state.storage
    original_extractor = app.state.document_extractor
    app.state.storage = LocalStorage(tmp_path / "storage")
    app.state.document_extractor = ProviderDocumentExtractor(UnavailableOcrProvider(), MockLlmProvider())
    create_user(test_engine, "other@example.com")
    test_client = CsrfTestClient(app)
    response = test_client.post("/login", data={"email": "other@example.com", "password": "password123"})
    assert response.status_code == 200
    yield test_client
    test_client.close()
    app.state.storage = original_storage
    app.state.document_extractor = original_extractor
    app.dependency_overrides.clear()


@pytest.fixture
def admin_client(client, test_engine):
    create_user(test_engine, "admin@example.com", is_admin=True)
    response = client.post("/login", data={"email": "admin@example.com", "password": "password123"})
    assert response.status_code == 200
    return client
